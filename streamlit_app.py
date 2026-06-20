"""Streamlit debug UI for the Guyana Realty AI agent.

Run from an activated venv (must use venv Python, not system streamlit):

    pip install -r requirements-dev.txt
    python -m streamlit run streamlit_app.py
"""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from app.agent import VIEWING_SLOTS, run_turn_debug
from app.config import OPENAI_MODEL
from app.debug_helpers import (
    ensure_db,
    get_agent_profile,
    get_lead,
    get_message_log,
    list_leads,
    list_listings,
    reset_lead_status,
)
from app.listings import add_listings_from_text
from app.prompts import QUALIFIER_SYSTEM_PROMPT
from app.simulate import seed

LEAD_STATUSES = [
    "new", "qualifying", "hot", "warm", "cold",
    "handed_off", "human_takeover",
]


def _init_session() -> None:
    if "buyer_phone" not in st.session_state:
        st.session_state.buyer_phone = "5926999999"
    if "lead_picker" not in st.session_state:
        st.session_state.lead_picker = st.session_state.buyer_phone
    if "buyer_name" not in st.session_state:
        st.session_state.buyer_name = ""
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "last_trace" not in st.session_state:
        st.session_state.last_trace = []


def _clear_chat() -> None:
    st.session_state.messages = []
    st.session_state.last_trace = []


def _next_conversation_phone(profile_id: int) -> str:
    """Pick a fresh thread key not already used by an existing lead."""
    base = st.session_state.buyer_phone.split("-")[0]
    existing = {l["buyer_phone"] for l in list_leads(profile_id)}
    n = 2
    while True:
        candidate = f"{base}-{n}"
        if candidate not in existing:
            return candidate
        n += 1


def _start_new_conversation(profile_id: int) -> None:
    st.session_state.buyer_phone = _next_conversation_phone(profile_id)
    st.session_state.lead_picker = st.session_state.buyer_phone
    _clear_chat()


def _on_lead_picked() -> None:
    st.session_state.buyer_phone = st.session_state.lead_picker
    _clear_chat()


def _render_sidebar(profile) -> None:
    st.sidebar.header("Session")
    st.sidebar.caption(f"Model: `{OPENAI_MODEL}`")

    if st.sidebar.button("Seed demo data"):
        seed()
        st.sidebar.success("Demo agent + listings seeded.")
        st.rerun()

    st.sidebar.button(
        "New conversation",
        on_click=_start_new_conversation,
        args=(profile["id"],),
    )

    st.sidebar.text_input(
        "Buyer phone (thread key)",
        key="buyer_phone",
        on_change=_clear_chat,
    )

    st.sidebar.text_input("Buyer name", key="buyer_name")

    st.sidebar.caption(f"Thread: `{profile['id']}:{st.session_state.buyer_phone}`")

    st.sidebar.divider()
    st.sidebar.subheader("Lead")

    leads = list_leads(profile["id"])
    if leads:
        phone_to_label = {
            l["buyer_phone"]: f"{l['buyer_phone']} ({l['status']})"
            for l in leads
        }
        phones = list(phone_to_label.keys())
        if st.session_state.buyer_phone not in phone_to_label:
            phones = [st.session_state.buyer_phone] + phones
            phone_to_label[st.session_state.buyer_phone] = (
                f"{st.session_state.buyer_phone} (current)"
            )

        st.sidebar.selectbox(
            "Existing leads",
            options=phones,
            format_func=lambda p: phone_to_label.get(p, p),
            key="lead_picker",
            on_change=_on_lead_picked,
        )

    lead = get_lead(profile["id"], st.session_state.buyer_phone)
    if lead:
        status = st.sidebar.selectbox(
            "Lead status",
            LEAD_STATUSES,
            index=LEAD_STATUSES.index(lead["status"])
            if lead["status"] in LEAD_STATUSES else 0,
        )
        if st.sidebar.button("Save lead status"):
            reset_lead_status(lead["id"], status)
            st.sidebar.success(f"Status set to `{status}`")
            st.rerun()


def _render_chat(profile) -> None:
    st.subheader("Chat")
    st.caption(
        "Simulated buyer thread — no WhatsApp. "
        f"Thread id: `{profile['id']}:{st.session_state.buyer_phone}`"
    )

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.write(msg["content"])
            if msg.get("silent"):
                st.warning("human_takeover — bot would stay silent on WhatsApp")

    if st.session_state.last_trace:
        with st.expander("Last turn — tool calls", expanded=True):
            for i, tc in enumerate(st.session_state.last_trace, 1):
                st.markdown(f"**{i}. `{tc['tool']}`**")
                st.json({"input": tc["input"], "output": tc["output"]})

    prompt = st.chat_input("Message as buyer…")
    if not prompt:
        return

    st.session_state.messages.append({"role": "user", "content": prompt})

    with st.spinner("Agent thinking…"):
        try:
            result = run_turn_debug(
                profile["id"],
                st.session_state.buyer_phone,
                prompt,
                buyer_name=st.session_state.buyer_name,
                simulate=True,
            )
        except Exception as exc:
            st.error(str(exc))
            return

    st.session_state.last_trace = result["tool_calls"]
    reply = result["reply"]
    silent = result["silent"]

    if silent:
        st.session_state.messages.append({
            "role": "assistant",
            "content": "(no reply — human_takeover)",
            "silent": True,
        })
    elif reply:
        st.session_state.messages.append({
            "role": "assistant",
            "content": reply,
        })

    st.rerun()


def _render_lead(profile) -> None:
    st.subheader("Lead state")
    lead = get_lead(profile["id"], st.session_state.buyer_phone)
    if lead is None:
        st.info("No lead yet — send a message in the Chat tab.")
        return
    if st.button("Refresh", key="refresh_lead"):
        st.rerun()
    st.json(lead)


def _render_message_log(profile) -> None:
    st.subheader("Message log")
    lead = get_lead(profile["id"], st.session_state.buyer_phone)
    if lead is None:
        st.info("No lead yet.")
        return
    rows = get_message_log(lead["id"])
    if not rows:
        st.info("No messages logged.")
        return
    df = pd.DataFrame(rows)
    st.dataframe(
        df,
        use_container_width=True,
        column_config={
            "content": st.column_config.TextColumn(width="large"),
        },
    )


def _render_listings(profile) -> None:
    st.subheader("Listings inventory")
    rows = list_listings(profile["id"])
    if rows:
        display = [
            {
                "id": r["id"],
                "summary": r["summary"],
                "status": r["status"],
                "currency_inferred": r["currency_inferred"],
                "flags": ", ".join(r["flags"]) if r["flags"] else "",
            }
            for r in rows
        ]
        st.dataframe(pd.DataFrame(display), use_container_width=True)
    else:
        st.info("No listings — seed demo data or add below.")

    st.divider()
    st.markdown("**Add listings** (paste WhatsApp-style posts; separate with `---`)")
    raw = st.text_area("Listing text", height=150, key="listing_input")
    if st.button("Parse & add", key="add_listings"):
        if not raw.strip():
            st.warning("Paste listing text first.")
        else:
            try:
                with st.spinner("Parsing…"):
                    created = add_listings_from_text(raw, profile["id"])
                st.success(f"Added {len(created)} listing(s).")
                for row in created:
                    flags = json.loads(row.flags or "[]")
                    warn = " (currency unconfirmed)" if row.currency_inferred else ""
                    st.write(f"- #{row.id}: {row.summary()}{warn}")
                    if flags:
                        st.caption(f"  flags: {', '.join(flags)}")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))


def _render_prompt(profile) -> None:
    st.subheader("System prompt preview")
    st.caption("Edit the source in `app/prompts.py` — this view is read-only.")
    formatted = QUALIFIER_SYSTEM_PROMPT.format(
        agent_name=profile["name"],
        business_name=profile["business_name"] or profile["name"],
        viewing_slots=VIEWING_SLOTS,
    )
    st.code(formatted, language=None)


def main() -> None:
    st.set_page_config(
        page_title="Guyana Realty AI — Debug",
        page_icon="🏠",
        layout="wide",
    )
    ensure_db()
    _init_session()

    st.title("Guyana Realty AI — Debug Console")

    profile = get_agent_profile()
    if profile is None:
        st.warning("No agent profile in the database.")
        if st.button("Seed demo data"):
            seed()
            st.rerun()
        return

    _render_sidebar(profile)

    tab_chat, tab_lead, tab_log, tab_listings, tab_prompt = st.tabs([
        "Chat", "Lead state", "Message log", "Listings", "Prompt",
    ])

    with tab_chat:
        _render_chat(profile)
    with tab_lead:
        _render_lead(profile)
    with tab_log:
        _render_message_log(profile)
    with tab_listings:
        _render_listings(profile)
    with tab_prompt:
        _render_prompt(profile)


if __name__ == "__main__":
    main()
