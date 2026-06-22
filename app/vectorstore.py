"""Chroma vector index for semantic listing search.

SQLite remains the source of truth; this module indexes listing text for
match_listing and hydrates results back from the DB.
"""
from __future__ import annotations

import json
import re

from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings

from .config import CHROMA_PERSIST_DIR, EMBEDDING_MODEL, OPENAI_API_KEY
from .db import Listing, SessionLocal

COLLECTION = "listings"

_vectorstore: Chroma | None = None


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


def _agent_filter(agent_id: int) -> dict:
    return {
        "$and": [
            {"agent_id": agent_id},
            {"status": {"$ne": "gone"}},
        ]
    }


def _bedroom_boost(rows: list[Listing], query: str) -> list[Listing]:
    digits = re.findall(r"\d+", query)
    if not digits:
        return rows
    bedroom_hits = [r for r in rows if r.bedrooms and str(r.bedrooms) in digits]
    if not bedroom_hits:
        return rows
    rest = [r for r in rows if r not in bedroom_hits]
    return bedroom_hits + rest


def search_listings(agent_id: int, query: str, k: int = 5) -> list[Listing]:
    vs = _get_vectorstore()
    docs = vs.similarity_search(
        query,
        k=k,
        filter=_agent_filter(agent_id),
    )
    if not docs:
        return []

    listing_ids: list[int] = []
    for doc in docs:
        listing_id = doc.metadata.get("listing_id")
        if listing_id is not None:
            listing_ids.append(int(listing_id))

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
        ordered = [by_id[i] for i in listing_ids if i in by_id]
        return _bedroom_boost(ordered, query)
    finally:
        s.close()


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
