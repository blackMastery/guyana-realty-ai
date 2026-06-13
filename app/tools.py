"""Tools the LangGraph agent can call.

Context (which lead/agent this turn belongs to) is carried in contextvars set
by app.agent.run_turn, so tool signatures stay clean for the LLM.
"""
import contextvars
import json

from langchain_core.tools import tool

from . import whatsapp
from .config import GYD_PER_USD
from .db import AgentProfile, Lead, Listing, MessageLog, SessionLocal

current_lead_id: contextvars.ContextVar[int] = contextvars.ContextVar("lead_id")
current_agent_id: contextvars.ContextVar[int] = contextvars.ContextVar("agent_id")
# In simulate mode we don't actually hit the WhatsApp API.
simulate_mode: contextvars.ContextVar[bool] = contextvars.ContextVar("sim", default=False)


def _session():
    return SessionLocal()


@tool
def match_listing(query: str) -> str:
    """Look up the agent's listings matching a buyer's description, e.g.
    '3 bedroom Lamaha Gardens' or 'land in Parika'. Returns matching listings
    with id, details, price and availability, or 'NO_MATCH'."""
    s = _session()
    try:
        words = [w.lower() for w in query.replace(",", " ").split() if len(w) > 2]
        rows = (s.query(Listing)
                .filter(Listing.agent_id == current_agent_id.get())
                .all())
        scored = []
        for r in rows:
            hay = " ".join(filter(None, [r.area, r.region, r.property_type,
                                         r.listing_type, r.raw_text])).lower()
            hits = sum(1 for w in words if w in hay)
            if r.bedrooms and str(r.bedrooms) in query:
                hits += 1
            if hits:
                scored.append((hits, r))
        scored.sort(key=lambda t: -t[0])
        if not scored:
            return "NO_MATCH — do not invent a property; ask a clarifying question."
        return "\n".join(r.summary() for _, r in scored[:3])
    finally:
        s.close()


@tool
def update_lead(buyer_name: str = "", intent: str = "", budget_min: float = 0,
                budget_max: float = 0, budget_currency: str = "",
                areas: str = "", timeline: str = "", listing_id: int = 0,
                viewing_request: str = "", notes: str = "") -> str:
    """Save newly learned facts about this lead. Call incrementally whenever
    you learn something — pass only the fields you learned. intent is 'buy' or
    'rent'. areas is comma-separated. budget amounts are plain numbers in the
    stated currency."""
    s = _session()
    try:
        lead = s.get(Lead, current_lead_id.get())
        if buyer_name:
            lead.buyer_name = buyer_name
        if intent:
            lead.intent = intent
        if budget_min:
            lead.budget_min = budget_min
        if budget_max:
            lead.budget_max = budget_max
        if budget_currency:
            lead.budget_currency = budget_currency.upper()
        if areas:
            lead.areas = json.dumps([a.strip() for a in areas.split(",") if a.strip()])
        if timeline:
            lead.timeline = timeline
        if listing_id:
            lead.listing_id = listing_id
        if viewing_request:
            lead.viewing_request = viewing_request
        if notes:
            lead.notes = (lead.notes + "\n" + notes).strip()
        if lead.status == "new":
            lead.status = "qualifying"
        s.commit()
        return "saved"
    finally:
        s.close()


def _score(lead: Lead) -> int:
    """Deliberately boring rules-based scoring. Replace with something smarter
    only after real data tells you these rules are wrong."""
    score = 20
    if lead.intent in ("buy", "rent"):
        score += 15
    if lead.budget_max or lead.budget_min:
        score += 20
    if lead.timeline:
        t = lead.timeline.lower()
        score += 20 if any(k in t for k in
                           ("asap", "immediate", "week", "this month",
                            "early", "now")) else 10
    if lead.viewing_request:
        score += 25
    return min(score, 100)


@tool
def finalize_lead() -> str:
    """Score this lead, mark it hot/warm, and send the human agent a WhatsApp
    summary. Call when a viewing is requested or qualification is complete."""
    s = _session()
    try:
        lead = s.get(Lead, current_lead_id.get())
        agent = s.get(AgentProfile, current_agent_id.get())
        lead.score = _score(lead)
        lead.status = "hot" if lead.score >= 70 else "warm"
        listing = s.get(Listing, lead.listing_id) if lead.listing_id else None
        cur = {"USD": "US$", "GYD": "GY$"}.get(lead.budget_currency, "")
        budget = ""
        if lead.budget_min and lead.budget_max:
            budget = f"{cur}{lead.budget_min:,.0f}–{lead.budget_max:,.0f}"
        elif lead.budget_max or lead.budget_min:
            budget = f"{cur}{(lead.budget_max or lead.budget_min):,.0f}"
        lines = [
            f"🔥 {lead.status.upper()} lead · {lead.score}",
            f"New qualified lead — {listing.summary() if listing else 'general inquiry'}",
            f"Name: {lead.buyer_name or 'not given'} · Intent: {lead.intent or '?'}",
            f"Budget: {budget or 'not stated'} · Timeline: {lead.timeline or 'not stated'}",
        ]
        if lead.viewing_request:
            lines.append(f"Viewing requested: {lead.viewing_request}")
        lines.append(f"Contact: {lead.buyer_phone}")
        lines.append("Reply 1 to confirm · 2 to call them now · 3 to pass")
        body = "\n".join(lines)
        s.add(MessageLog(lead_id=lead.id, role="system",
                         content=f"NOTIFY AGENT:\n{body}"))
        s.commit()
        if not simulate_mode.get():
            whatsapp.send_text(agent.phone, body)
        lead.status = "handed_off"
        s.commit()
        return f"Lead saved and {agent.name} notified. Score {lead.score}."
    finally:
        s.close()


@tool
def flag_for_human(reason: str) -> str:
    """Escalate to the human agent: title/legal/tax questions, negotiation,
    frustration, explicit request for a human, or anything you're unsure of.
    State the reason briefly."""
    s = _session()
    try:
        lead = s.get(Lead, current_lead_id.get())
        agent = s.get(AgentProfile, current_agent_id.get())
        lead.status = "human_takeover"
        body = (f"⚠️ Needs you — {lead.buyer_phone}"
                f"{' (' + lead.buyer_name + ')' if lead.buyer_name else ''}\n"
                f"Reason: {reason}\nThe assistant has paused on this thread.")
        s.add(MessageLog(lead_id=lead.id, role="system",
                         content=f"FLAG FOR HUMAN: {reason}"))
        s.commit()
        if not simulate_mode.get():
            whatsapp.send_text(agent.phone, body)
        return (f"{agent.name} has been alerted and will take over. Tell the "
                "person this politely.")
    finally:
        s.close()


ALL_TOOLS = [match_listing, update_lead, finalize_lead, flag_for_human]
