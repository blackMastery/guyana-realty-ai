"""Thin WhatsApp Cloud API client (Meta Graph API)."""
from __future__ import annotations

import httpx

from .config import GRAPH_API_BASE, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TOKEN


def send_text(to: str, body: str) -> dict:
    """Send a plain text message. `to` is an international number without
    '+', e.g. '5926001234'. Free-form text only works inside the 24-hour
    customer-service window; outside it you must use approved templates."""
    url = f"{GRAPH_API_BASE}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body[:4096]},
    }
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    with httpx.Client(timeout=15) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()


def send_template(to: str, template_name: str, lang: str = "en",
                  body_params: list[str] | None = None) -> dict:
    """Send a pre-approved template — required for proactive follow-ups
    outside the 24-hour window."""
    url = f"{GRAPH_API_BASE}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    components = []
    if body_params:
        components = [{
            "type": "body",
            "parameters": [{"type": "text", "text": p} for p in body_params],
        }]
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "template",
        "template": {"name": template_name,
                     "language": {"code": lang},
                     "components": components},
    }
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    with httpx.Client(timeout=15) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()


def extract_incoming(webhook_body: dict) -> list[dict]:
    """Pull incoming text messages out of a webhook POST. Returns a list of
    {'from': phone, 'text': body, 'name': profile_name}; ignores statuses,
    media and reactions (handle those later)."""
    out = []
    for entry in webhook_body.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            contacts = {c.get("wa_id"): c.get("profile", {}).get("name", "")
                        for c in value.get("contacts", [])}
            for msg in value.get("messages", []):
                if msg.get("type") == "text":
                    out.append({
                        "from": msg["from"],
                        "text": msg["text"]["body"],
                        "name": contacts.get(msg["from"], ""),
                    })
    return out
