"""FastAPI entrypoint.

Run locally:  uvicorn app.main:app --reload --port 8000
Expose to Meta with ngrok during development:  ngrok http 8000
Webhook URL in Meta dashboard:  https://<your-ngrok-domain>/webhook
"""
from __future__ import annotations

import json
from typing import List, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import whatsapp
from .agent import run_turn
from .config import VOICE_NOTE_MAX_BYTES, WHATSAPP_VERIFY_TOKEN
from .db import AgentProfile, SessionLocal, init_db
from .listings import (add_listings_from_text, delete_listing, get_listing,
                       get_listings_for_agent, listing_to_dict)
from .transcription import transcribe_audio

app = FastAPI(title="Guyana Realty AI")
init_db()


@app.get("/webhook")
def verify(mode: str = Query(None, alias="hub.mode"),
           token: str = Query(None, alias="hub.verify_token"),
           challenge: str = Query(None, alias="hub.challenge")):
    """Meta's one-time webhook verification handshake."""
    if mode == "subscribe" and token == WHATSAPP_VERIFY_TOKEN:
        return Response(content=challenge, media_type="text/plain")
    return Response(status_code=403)


def _route_agent_profile(session) -> AgentProfile | None:
    """MVP: a single agent profile. Multi-tenant v2: look up the profile by
    the phone_number_id in the webhook payload instead."""
    return session.query(AgentProfile).first()


def _resolve_message_text(m: dict) -> str | None:
    kind = m.get("kind")
    if kind == "text":
        return m.get("text") or None
    if kind == "audio":
        data, mime_type = whatsapp.download_media(m["media_id"])
        if len(data) > VOICE_NOTE_MAX_BYTES:
            return None
        transcript = transcribe_audio(data, mime_type)
        if not transcript:
            return None
        return f"[voice note] {transcript}"
    return None


def _process(messages: list[dict]) -> None:
    s = SessionLocal()
    try:
        profile = _route_agent_profile(s)
        if profile is None:
            return
        profile_id = profile.id
    finally:
        s.close()
    for m in messages:
        try:
            text = _resolve_message_text(m)
            if not text:
                whatsapp.send_text(m["from"], whatsapp.VOICE_NOTE_FALLBACK)
                continue
            reply = run_turn(profile_id, m["from"], text,
                             buyer_name=m.get("name", ""))
            if reply:
                whatsapp.send_text(m["from"], reply)
        except Exception as exc:  # never let one bad message kill the loop
            print(f"[error] processing message from {m['from']}: {exc}")
            try:
                whatsapp.send_text(m["from"], whatsapp.VOICE_NOTE_FALLBACK)
            except Exception:
                pass


@app.post("/webhook")
async def receive(request: Request, background: BackgroundTasks):
    """Meta requires a fast 200 — acknowledge immediately, process async."""
    body = await request.json()
    messages = whatsapp.extract_incoming(body)
    if messages:
        background.add_task(_process, messages)
    return {"status": "ok"}


@app.get("/health")
def health():
    return {"ok": True}


def _resolve_agent_id(agent_id: Optional[int]) -> int:
    s = SessionLocal()
    try:
        if agent_id is not None:
            profile = s.get(AgentProfile, agent_id)
        else:
            profile = _route_agent_profile(s)
        if profile is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        return profile.id
    finally:
        s.close()


class AddListingsRequest(BaseModel):
    text: str = Field(..., min_length=1)
    agent_id: Optional[int] = None


class CreatedListing(BaseModel):
    id: int
    summary: str
    flags: List[str]
    currency_inferred: bool


class AddListingsResponse(BaseModel):
    agent_id: int
    created: List[CreatedListing]
    count: int


class ListingDetail(BaseModel):
    id: int
    agent_id: int
    summary: str
    listing_type: Optional[str] = None
    property_type: Optional[str] = None
    area: str
    region: str
    raw_text: str
    price_amount: Optional[float] = None
    price_currency: Optional[str] = None
    currency_inferred: bool
    negotiable: bool
    period: str
    bedrooms: Optional[int] = None
    units: Optional[int] = None
    land_size_acres: Optional[float] = None
    lot_width_ft: Optional[float] = None
    lot_depth_ft: Optional[float] = None
    title_type: str
    features: List[str]
    flags: List[str]
    status: str
    created_at: Optional[str] = None


class ListListingsResponse(BaseModel):
    agent_id: int
    listings: List[ListingDetail]
    count: int


@app.get("/listings", response_model=ListListingsResponse)
def list_listings(agent_id: Optional[int] = None):
    """List all listings for an agent. agent_id defaults to the first agent."""
    resolved_id = _resolve_agent_id(agent_id)
    rows = get_listings_for_agent(resolved_id)
    return ListListingsResponse(
        agent_id=resolved_id,
        listings=[ListingDetail(**listing_to_dict(r)) for r in rows],
        count=len(rows),
    )


@app.get("/listings/{listing_id}", response_model=ListingDetail)
def get_listing_detail(listing_id: int, agent_id: Optional[int] = None):
    """Get a single listing by id."""
    resolved_id = _resolve_agent_id(agent_id)
    row = get_listing(listing_id, agent_id=resolved_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Listing not found")
    return ListingDetail(**listing_to_dict(row))


@app.delete("/listings/{listing_id}", status_code=204)
def remove_listing(listing_id: int, agent_id: Optional[int] = None):
    """Delete a listing by id."""
    resolved_id = _resolve_agent_id(agent_id)
    if not delete_listing(listing_id, agent_id=resolved_id):
        raise HTTPException(status_code=404, detail="Listing not found")
    return Response(status_code=204)


@app.post("/listings", response_model=AddListingsResponse, status_code=201)
def add_listings(body: AddListingsRequest):
    """Parse natural-language listing text and save to the agent's inventory.

    No auth in MVP — lock this down before production. Paste one or more
    WhatsApp-style posts; separate multiple posts with a line containing
    only '---'."""
    agent_id = _resolve_agent_id(body.agent_id)

    created = add_listings_from_text(body.text, agent_id)
    if not created:
        raise HTTPException(
            status_code=400,
            detail="Could not extract any listings from text",
        )

    return AddListingsResponse(
        agent_id=agent_id,
        created=[
            CreatedListing(
                id=row.id,
                summary=row.summary(),
                flags=json.loads(row.flags or "[]"),
                currency_inferred=bool(row.currency_inferred),
            )
            for row in created
        ],
        count=len(created),
    )
