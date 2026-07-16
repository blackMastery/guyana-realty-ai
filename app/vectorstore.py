"""Chroma vector index for semantic listing search.

SQLite remains the source of truth; this module indexes listing text for
match_listing and hydrates results back from the DB.
"""
from __future__ import annotations

import json
import re
from copy import copy
from dataclasses import dataclass, field

from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings

from .config import CHROMA_PERSIST_DIR, EMBEDDING_MODEL, GYD_PER_USD, OPENAI_API_KEY
from .db import Listing, SessionLocal

COLLECTION = "listings"
_REGION_CODES = frozenset({"EBD", "ECD", "EBE", "WBD"})

# Longer phrases first so "east bank demerara" wins over "east bank".
_REGION_ALIASES: list[tuple[str, str]] = [
    ("east bank demerara", "EBD"),
    ("east coast demerara", "ECD"),
    ("east bank essequibo", "EBE"),
    ("west bank demerara", "WBD"),
    ("east bank", "EBD"),
    ("east coast", "ECD"),
    ("georgetown", "Georgetown"),
    ("ebd", "EBD"),
    ("ecd", "ECD"),
    ("ebe", "EBE"),
    ("wbd", "WBD"),
]

# Longer names first so "lamaha gardens" wins over "lamaha".
_KNOWN_AREAS: list[str] = sorted(
    [
        "lamaha gardens",
        "prashad nagar",
        "nandy park",
        "republic park",
        "atlantic gardens",
        "parika village",
        "campbellville",
        "subryanville",
        "queenstown",
        "herstelling",
        "providence",
        "bel air",
        "eccles",
        "diamond",
        "lamaha",
        "kitty",
        "grove",
        "melanie",
        "ogle",
        "parika",
        "berbice",
        "lethem",
        "linden",
    ],
    key=len,
    reverse=True,
)

_vectorstore: Chroma | None = None


def norm_region(s: str | None) -> str:
    if not s:
        return ""
    text = s.strip()
    lower = text.lower()
    for phrase, code in _REGION_ALIASES:
        if lower == phrase or lower == code.lower():
            return code
    upper = text.upper()
    if upper in _REGION_CODES:
        return upper
    return text.title()


def norm_area(s: str | None) -> str:
    return s.strip().lower() if s else ""


def infer_place_from_query(query: str) -> tuple[str, str]:
    """Extract region code and area name from a free-text search query.

    Returns (region, area) — either may be empty. Used as a safety net when
    the LLM forgets to pass structured filter args.
    """
    if not query:
        return "", ""
    q = query.lower()
    region = ""
    for phrase, code in _REGION_ALIASES:
        # word-ish match: avoid matching "ecd" inside unrelated tokens via
        # simple boundary for short codes; phrases can be substring.
        if len(phrase) <= 3:
            if re.search(rf"\b{re.escape(phrase)}\b", q):
                region = code
                break
        elif phrase in q:
            region = code
            break
    area = ""
    for name in _KNOWN_AREAS:
        if name in q:
            area = name
            break
    return region, area


@dataclass
class SearchFilters:
    listing_type: str = ""
    bedrooms: int = 0
    region: str = ""
    areas: list[str] = field(default_factory=list)
    budget_max: float = 0
    budget_currency: str = ""

    def has_constraints(self) -> bool:
        return bool(
            self.listing_type
            or self.bedrooms > 0
            or self.region
            or self.areas
            or (self.budget_max > 0 and self.budget_currency in ("USD", "GYD"))
        )


def _get_vectorstore() -> Chroma:
    global _vectorstore
    if _vectorstore is None:
        _vectorstore = Chroma(
            collection_name=COLLECTION,
            embedding_function=OpenAIEmbeddings(
                model=EMBEDDING_MODEL,
                api_key=OPENAI_API_KEY,
            ),
            persist_directory=CHROMA_PERSIST_DIR,
        )
    return _vectorstore


def listing_document(row: Listing) -> str:
    feats = json.loads(row.features or "[]")
    lines = [
        row.raw_text or "",
        f"{row.bedrooms} bedroom" if row.bedrooms else "",
        row.property_type or "",
        row.listing_type or "",
        row.area or "",
        row.region or "",
        ", ".join(feats),
    ]
    if row.price_amount:
        lines.append(
            f"price {row.price_amount} {row.price_currency or ''} {row.period or ''}".strip()
        )
    return "\n".join(line for line in lines if line)


def _listing_metadata(row: Listing) -> dict:
    return {
        "agent_id": row.agent_id,
        "listing_id": row.id,
        "status": row.status or "available",
        "listing_type": row.listing_type or "",
        "bedrooms": row.bedrooms if row.bedrooms is not None else -1,
        "region": norm_region(row.region),
        "area": norm_area(row.area),
        "price_amount": float(row.price_amount) if row.price_amount else -1.0,
        "price_currency": (row.price_currency or "").upper(),
    }


def index_listing(row: Listing) -> None:
    if row.id is None:
        return
    status = row.status or "available"
    if status == "gone":
        remove_listing(row.id)
        return
    vs = _get_vectorstore()
    vs.add_texts(
        texts=[listing_document(row)],
        metadatas=[_listing_metadata(row)],
        ids=[str(row.id)],
    )


def remove_listing(listing_id: int) -> None:
    vs = _get_vectorstore()
    try:
        vs.delete(ids=[str(listing_id)])
    except Exception:
        pass


def _budget_limits(filters: SearchFilters) -> tuple[float, float]:
    currency = filters.budget_currency.upper()
    if currency == "USD":
        return filters.budget_max, filters.budget_max * GYD_PER_USD
    return filters.budget_max / GYD_PER_USD, filters.budget_max


def _build_chroma_filter(agent_id: int, filters: SearchFilters | None) -> dict:
    clauses: list[dict] = [
        {"agent_id": agent_id},
        {"status": {"$ne": "gone"}},
    ]
    if filters:
        if filters.listing_type:
            clauses.append({"listing_type": {"$eq": filters.listing_type}})
        if filters.bedrooms > 0:
            clauses.append({"bedrooms": {"$eq": filters.bedrooms}})
        if filters.region:
            clauses.append({"region": {"$eq": norm_region(filters.region)}})
        if filters.areas:
            clauses.append(
                {"area": {"$in": [norm_area(a) for a in filters.areas]}}
            )
        if filters.budget_max > 0 and filters.budget_currency in ("USD", "GYD"):
            budget_usd, budget_gyd = _budget_limits(filters)
            clauses.append({
                "$or": [
                    {"price_amount": {"$lte": 0}},
                    {"price_currency": {"$eq": ""}},
                    {"$and": [
                        {"price_currency": "USD"},
                        {"price_amount": {"$lte": budget_usd}},
                    ]},
                    {"$and": [
                        {"price_currency": "GYD"},
                        {"price_amount": {"$lte": budget_gyd}},
                    ]},
                ]
            })
    return {"$and": clauses}


def _relax_filters(filters: SearchFilters) -> SearchFilters | None:
    """Return the next relaxed tier, or None when only the base filter remains."""
    relaxed = copy(filters)
    if relaxed.areas:
        relaxed.areas = []
        return relaxed
    if relaxed.budget_max > 0 and relaxed.budget_currency in ("USD", "GYD"):
        relaxed.budget_max = 0
        relaxed.budget_currency = ""
        return relaxed
    if relaxed.bedrooms > 0 or relaxed.region or relaxed.listing_type:
        relaxed.bedrooms = 0
        relaxed.region = ""
        relaxed.listing_type = ""
        return relaxed
    return None


def _bedroom_boost(rows: list[Listing], query: str) -> list[Listing]:
    digits = re.findall(r"\d+", query)
    if not digits:
        return rows
    bedroom_hits = [r for r in rows if r.bedrooms and str(r.bedrooms) in digits]
    if not bedroom_hits:
        return rows
    rest = [r for r in rows if r not in bedroom_hits]
    return bedroom_hits + rest


def _chroma_search(agent_id: int, query: str, k: int, chroma_filter: dict) -> list[int]:
    vs = _get_vectorstore()
    docs = vs.similarity_search(query, k=k, filter=chroma_filter)
    listing_ids: list[int] = []
    for doc in docs:
        listing_id = doc.metadata.get("listing_id")
        if listing_id is not None:
            listing_ids.append(int(listing_id))
    return listing_ids


def _hydrate_listings(agent_id: int, listing_ids: list[int]) -> list[Listing]:
    if not listing_ids:
        return []
    s = SessionLocal()
    try:
        rows = (
            s.query(Listing)
            .filter(Listing.id.in_(listing_ids), Listing.agent_id == agent_id)
            .all()
        )
        by_id = {row.id: row for row in rows}
        return [by_id[i] for i in listing_ids if i in by_id]
    finally:
        s.close()


def search_listings(
    agent_id: int,
    query: str,
    k: int = 5,
    filters: SearchFilters | None = None,
) -> list[Listing]:
    active = filters or SearchFilters()
    if not active.has_constraints():
        listing_ids = _chroma_search(
            agent_id, query, k, _build_chroma_filter(agent_id, None)
        )
    else:
        listing_ids = []
        current = active
        while current is not None:
            listing_ids = _chroma_search(
                agent_id, query, k, _build_chroma_filter(agent_id, current)
            )
            if listing_ids:
                break
            current = _relax_filters(current)

    if not listing_ids:
        return []

    ordered = _hydrate_listings(agent_id, listing_ids)
    if not active.bedrooms:
        return _bedroom_boost(ordered, query)
    return ordered


def reindex_agent(agent_id: int) -> int:
    s = SessionLocal()
    try:
        rows = s.query(Listing).filter(Listing.agent_id == agent_id).all()
        for row in rows:
            index_listing(row)
        return len(rows)
    finally:
        s.close()


def reindex_all() -> int:
    s = SessionLocal()
    try:
        rows = s.query(Listing).all()
        for row in rows:
            index_listing(row)
        return len(rows)
    finally:
        s.close()
