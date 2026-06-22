"""Parse natural-language listing posts and save them to the database."""
from __future__ import annotations

import json

from openai import OpenAI

from .config import OPENAI_API_KEY, OPENAI_MODEL
from .db import Listing, SessionLocal
from .prompts import PARSER_SYSTEM_PROMPT
from .vectorstore import index_listing, remove_listing

_client = OpenAI(api_key=OPENAI_API_KEY)


def parse_listings_text(raw: str) -> list[dict]:
    """Convert a raw WhatsApp-style post into structured listing dicts."""
    resp = _client.chat.completions.create(
        model=OPENAI_MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": PARSER_SYSTEM_PROMPT},
            {"role": "user", "content": raw},
        ],
    )
    data = json.loads(resp.choices[0].message.content)
    return data.get("listings", [])


def save_listing(session, agent_id: int, rec: dict, raw: str) -> Listing:
    row = Listing(
        agent_id=agent_id,
        listing_type=rec.get("listing_type"),
        property_type=rec.get("property_type"),
        area=rec.get("area") or "",
        region=rec.get("region") or "",
        raw_text=raw,
        price_amount=rec.get("price_amount"),
        price_currency=rec.get("price_currency"),
        currency_inferred=1 if rec.get("currency_inferred") else 0,
        negotiable=1 if rec.get("negotiable") else 0,
        period=rec.get("period") or "once",
        bedrooms=rec.get("bedrooms"),
        units=rec.get("units"),
        land_size_acres=rec.get("land_size_acres"),
        lot_width_ft=rec.get("lot_width_ft"),
        lot_depth_ft=rec.get("lot_depth_ft"),
        title_type=rec.get("title_type") or "unknown",
        features=json.dumps(rec.get("features") or []),
        flags=json.dumps(rec.get("flags") or []),
    )
    session.add(row)
    return row


def add_listings_from_text(text: str, agent_id: int) -> list[Listing]:
    """Parse one or more listing posts (split on '---') and save to DB."""
    chunks = [c.strip() for c in text.split("\n---") if c.strip()]
    if not chunks:
        return []

    s = SessionLocal()
    created: list[Listing] = []
    try:
        for raw in chunks:
            for rec in parse_listings_text(raw):
                created.append(save_listing(s, agent_id, rec, raw))
        s.commit()
        for row in created:
            s.refresh(row)
        for row in created:
            index_listing(row)
        return created
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def listing_to_dict(row: Listing) -> dict:
    """Serialize a Listing row for API responses."""
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "summary": row.summary(),
        "listing_type": row.listing_type,
        "property_type": row.property_type,
        "area": row.area or "",
        "region": row.region or "",
        "raw_text": row.raw_text or "",
        "price_amount": row.price_amount,
        "price_currency": row.price_currency,
        "currency_inferred": bool(row.currency_inferred),
        "negotiable": bool(row.negotiable),
        "period": row.period or "once",
        "bedrooms": row.bedrooms,
        "units": row.units,
        "land_size_acres": row.land_size_acres,
        "lot_width_ft": row.lot_width_ft,
        "lot_depth_ft": row.lot_depth_ft,
        "title_type": row.title_type or "unknown",
        "features": json.loads(row.features or "[]"),
        "flags": json.loads(row.flags or "[]"),
        "status": row.status or "available",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _listing_query(session, listing_id: int, agent_id: int | None):
    q = session.query(Listing).filter(Listing.id == listing_id)
    if agent_id is not None:
        q = q.filter(Listing.agent_id == agent_id)
    return q.first()


def get_listings_for_agent(agent_id: int) -> list[Listing]:
    s = SessionLocal()
    try:
        return (s.query(Listing)
                .filter(Listing.agent_id == agent_id)
                .order_by(Listing.id.desc())
                .all())
    finally:
        s.close()


def get_listing(listing_id: int, agent_id: int | None = None) -> Listing | None:
    s = SessionLocal()
    try:
        return _listing_query(s, listing_id, agent_id)
    finally:
        s.close()


def delete_listing(listing_id: int, agent_id: int | None = None) -> bool:
    s = SessionLocal()
    try:
        row = _listing_query(s, listing_id, agent_id)
        if row is None:
            return False
        s.delete(row)
        s.commit()
        remove_listing(listing_id)
        return True
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
