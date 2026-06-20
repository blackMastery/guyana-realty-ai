"""DB helpers for the Streamlit debug UI."""
from __future__ import annotations

import json
from typing import Any, Optional

from .db import AgentProfile, Lead, Listing, MessageLog, SessionLocal, get_or_create_lead, init_db
from .listings import listing_to_dict


def get_agent_profile() -> Optional[dict[str, Any]]:
    s = SessionLocal()
    try:
        profile = s.query(AgentProfile).first()
        if profile is None:
            return None
        return {
            "id": profile.id,
            "name": profile.name,
            "business_name": profile.business_name or "",
            "phone": profile.phone,
        }
    finally:
        s.close()


def lead_to_dict(lead: Lead) -> dict[str, Any]:
    return {
        "id": lead.id,
        "buyer_phone": lead.buyer_phone,
        "buyer_name": lead.buyer_name or "",
        "status": lead.status,
        "intent": lead.intent or "",
        "budget_min": lead.budget_min,
        "budget_max": lead.budget_max,
        "budget_currency": lead.budget_currency or "",
        "areas": json.loads(lead.areas or "[]"),
        "timeline": lead.timeline or "",
        "listing_id": lead.listing_id,
        "viewing_request": lead.viewing_request or "",
        "notes": lead.notes or "",
        "score": lead.score,
        "created_at": lead.created_at.isoformat() if lead.created_at else None,
        "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
    }


def get_lead(agent_id: int, buyer_phone: str) -> Optional[dict[str, Any]]:
    s = SessionLocal()
    try:
        lead = get_or_create_lead(s, agent_id, buyer_phone)
        return lead_to_dict(lead)
    finally:
        s.close()


def get_message_log(lead_id: int) -> list[dict[str, Any]]:
    s = SessionLocal()
    try:
        rows = (s.query(MessageLog)
                .filter(MessageLog.lead_id == lead_id)
                .order_by(MessageLog.id)
                .all())
        return [
            {
                "id": r.id,
                "role": r.role,
                "content": r.content,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    finally:
        s.close()


def reset_lead_status(lead_id: int, status: str = "qualifying") -> None:
    s = SessionLocal()
    try:
        lead = s.get(Lead, lead_id)
        if lead is None:
            raise ValueError(f"No lead with id {lead_id}")
        lead.status = status
        s.commit()
    finally:
        s.close()


def list_leads(agent_id: int) -> list[dict[str, Any]]:
    s = SessionLocal()
    try:
        rows = (s.query(Lead)
                .filter(Lead.agent_id == agent_id)
                .order_by(Lead.updated_at.desc())
                .all())
        return [
            {
                "id": r.id,
                "buyer_phone": r.buyer_phone,
                "buyer_name": r.buyer_name or "",
                "status": r.status,
            }
            for r in rows
        ]
    finally:
        s.close()


def list_listings(agent_id: int) -> list[dict[str, Any]]:
    s = SessionLocal()
    try:
        rows = (s.query(Listing)
                .filter(Listing.agent_id == agent_id)
                .order_by(Listing.id.desc())
                .all())
        return [listing_to_dict(r) for r in rows]
    finally:
        s.close()


def ensure_db() -> None:
    init_db()
