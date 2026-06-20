"""The LangGraph agent.

create_react_agent gives us the full tool-calling loop (model -> tools ->
model -> ...) and SqliteSaver persists conversation state per thread, so
each buyer phone number is its own ongoing conversation across webhooks and
restarts — no manual history management.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.prebuilt import create_react_agent

from .config import CHECKPOINT_DB, OPENAI_MODEL
from .db import AgentProfile, MessageLog, SessionLocal, get_or_create_lead
from .prompts import QUALIFIER_SYSTEM_PROMPT
from .tools import ALL_TOOLS, current_agent_id, current_lead_id, simulate_mode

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


def _extract_reply(result: dict) -> str:
    reply = result["messages"][-1].content
    if isinstance(reply, list):
        reply = " ".join(b.get("text", "") for b in reply
                         if isinstance(b, dict))
    return reply or ""


def _extract_tool_calls(messages: list) -> list[dict[str, Any]]:
    outputs_by_id: dict[str, str] = {}
    for msg in messages:
        if isinstance(msg, ToolMessage):
            content = msg.content
            if isinstance(content, list):
                content = " ".join(
                    b.get("text", "") for b in content if isinstance(b, dict)
                )
            outputs_by_id[msg.tool_call_id] = str(content)

    tool_calls: list[dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, AIMessage) or not msg.tool_calls:
            continue
        for tc in msg.tool_calls:
            tc_id = tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", "")
            name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "")
            args = tc.get("args") if isinstance(tc, dict) else getattr(tc, "args", {})
            tool_calls.append({
                "tool": name,
                "input": args,
                "output": outputs_by_id.get(tc_id, ""),
            })
    return tool_calls


def _prepare_turn(
    agent_profile_id: int,
    buyer_phone: str,
    text: str,
    buyer_name: str = "",
) -> tuple[int, int, bool]:
    """Log buyer message; return (lead_id, agent_id, silent)."""
    s = SessionLocal()
    try:
        profile = s.get(AgentProfile, agent_profile_id)
        if profile is None:
            raise ValueError(f"No agent profile with id {agent_profile_id}")
        lead = get_or_create_lead(s, profile.id, buyer_phone)
        if buyer_name and not lead.buyer_name:
            lead.buyer_name = buyer_name

        if lead.status == "human_takeover":
            s.add(MessageLog(lead_id=lead.id, role="buyer", content=text))
            s.commit()
            return lead.id, profile.id, True

        s.add(MessageLog(lead_id=lead.id, role="buyer", content=text))
        s.commit()
        return lead.id, profile.id, False
    finally:
        s.close()


def _invoke_turn(
    agent_profile_id: int,
    buyer_phone: str,
    text: str,
    lead_id: int,
    agent_id: int,
    simulate: bool,
) -> tuple[str, list[dict[str, Any]]]:
    current_lead_id.set(lead_id)
    current_agent_id.set(agent_id)
    simulate_mode.set(simulate)

    agent = _build_agent_cached(agent_profile_id)
    config = {"configurable": {"thread_id": f"{agent_profile_id}:{buyer_phone}"}}
    result = agent.invoke({"messages": [("user", text)]}, config=config)
    reply = _extract_reply(result)
    tool_calls = _extract_tool_calls(result["messages"])
    return reply, tool_calls


def _log_assistant(lead_id: int, content: str) -> None:
    s = SessionLocal()
    try:
        s.add(MessageLog(lead_id=lead_id, role="assistant", content=content))
        s.commit()
    finally:
        s.close()


def run_turn(agent_profile_id: int, buyer_phone: str, text: str,
             buyer_name: str = "", simulate: bool = False) -> str:
    """Process one incoming buyer message; returns the assistant's reply."""
    lead_id, agent_id, silent = _prepare_turn(
        agent_profile_id, buyer_phone, text, buyer_name)
    if silent:
        return ""

    reply, _ = _invoke_turn(
        agent_profile_id, buyer_phone, text, lead_id, agent_id, simulate)
    _log_assistant(lead_id, reply)
    return reply


def run_turn_debug(
    agent_profile_id: int,
    buyer_phone: str,
    text: str,
    buyer_name: str = "",
    simulate: bool = True,
) -> dict[str, Any]:
    """Like run_turn but returns reply metadata and tool traces for the debug UI."""
    lead_id, agent_id, silent = _prepare_turn(
        agent_profile_id, buyer_phone, text, buyer_name)
    if silent:
        return {
            "reply": "",
            "silent": True,
            "tool_calls": [],
            "lead_id": lead_id,
        }

    reply, tool_calls = _invoke_turn(
        agent_profile_id, buyer_phone, text, lead_id, agent_id, simulate)
    _log_assistant(lead_id, reply)
    return {
        "reply": reply,
        "silent": False,
        "tool_calls": tool_calls,
        "lead_id": lead_id,
    }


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
