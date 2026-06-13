"""The LangGraph agent.

create_react_agent gives us the full tool-calling loop (model -> tools ->
model -> ...) and SqliteSaver persists conversation state per thread, so
each buyer phone number is its own ongoing conversation across webhooks and
restarts — no manual history management.
"""
from __future__ import annotations

import sqlite3

from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.prebuilt import create_react_agent

from .config import CHECKPOINT_DB, OPENAI_MODEL
from .db import (AgentProfile, MessageLog, SessionLocal, get_or_create_lead)
from .prompts import QUALIFIER_SYSTEM_PROMPT
from .tools import (ALL_TOOLS, current_agent_id, current_lead_id,
                    simulate_mode)

# MVP: hard-coded viewing slots. v2: read from the agent's calendar.
VIEWING_SLOTS = "Saturday 10:00 AM or Sunday 2:00 PM"

_checkpointer = SqliteSaver(
    sqlite3.connect(CHECKPOINT_DB, check_same_thread=False))

_model = ChatOpenAI(model=OPENAI_MODEL, temperature=0.3)


def _build_agent(profile: AgentProfile):
    prompt = QUALIFIER_SYSTEM_PROMPT.format(
        agent_name=profile.name,
        business_name=profile.business_name or profile.name,
        viewing_slots=VIEWING_SLOTS,
    )
    return create_react_agent(_model, ALL_TOOLS, prompt=prompt,
                              checkpointer=_checkpointer)


def run_turn(agent_profile_id: int, buyer_phone: str, text: str,
             buyer_name: str = "", simulate: bool = False) -> str:
    """Process one incoming buyer message; returns the assistant's reply."""
    s = SessionLocal()
    try:
        profile = s.get(AgentProfile, agent_profile_id)
        if profile is None:
            raise ValueError(f"No agent profile with id {agent_profile_id}")
        lead = get_or_create_lead(s, profile.id, buyer_phone)
        if buyer_name and not lead.buyer_name:
            lead.buyer_name = buyer_name

        # Human takeover switch: once flagged, the bot stays silent until the
        # agent reactivates the thread (lead.status changed off human_takeover).
        if lead.status == "human_takeover":
            s.add(MessageLog(lead_id=lead.id, role="buyer", content=text))
            s.commit()
            return ""

        s.add(MessageLog(lead_id=lead.id, role="buyer", content=text))
        s.commit()
        lead_id, agent_id = lead.id, profile.id
    finally:
        s.close()

    current_lead_id.set(lead_id)
    current_agent_id.set(agent_id)
    simulate_mode.set(simulate)

    agent = _build_agent_cached(agent_profile_id)
    config = {"configurable": {"thread_id": f"{agent_profile_id}:{buyer_phone}"}}
    result = agent.invoke({"messages": [("user", text)]}, config=config)
    reply = result["messages"][-1].content
    if isinstance(reply, list):  # content blocks -> plain text
        reply = " ".join(b.get("text", "") for b in reply
                         if isinstance(b, dict))

    s = SessionLocal()
    try:
        s.add(MessageLog(lead_id=lead_id, role="assistant", content=reply))
        s.commit()
    finally:
        s.close()
    return reply


_agent_cache: dict[int, object] = {}


def _build_agent_cached(agent_profile_id: int):
    if agent_profile_id not in _agent_cache:
        s = SessionLocal()
        try:
            profile = s.get(AgentProfile, agent_profile_id)
            _agent_cache[agent_profile_id] = _build_agent(profile)
        finally:
            s.close()
    return _agent_cache[agent_profile_id]
