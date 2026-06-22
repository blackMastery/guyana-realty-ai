"""Thin WhatsApp Cloud API client (Meta Graph API)."""
from __future__ import annotations

import httpx

from .config import GRAPH_API_BASE, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TOKEN

VOICE_NOTE_FALLBACK = (
    "Sorry, I couldn't make out that voice note — could you type your "
    "message or try again?"
)


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}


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
    with httpx.Client(timeout=15) as client:
        resp = client.post(url, json=payload, headers=_auth_headers())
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
    with httpx.Client(timeout=15) as client:
        resp = client.post(url, json=payload, headers=_auth_headers())
        resp.raise_for_status()
        return resp.json()


def download_media(media_id: str) -> tuple[bytes, str]:
    """Download media from Meta. Returns (bytes, mime_type)."""
    meta_url = f"{GRAPH_API_BASE}/{media_id}"
    with httpx.Client(timeout=30) as client:
        meta_resp = client.get(meta_url, headers=_auth_headers())
        meta_resp.raise_for_status()
        meta = meta_resp.json()
        media_url = meta["url"]
        mime_type = meta.get("mime_type", "audio/ogg")
        file_resp = client.get(media_url, headers=_auth_headers())
        file_resp.raise_for_status()
        return file_resp.content, mime_type


def extract_incoming(webhook_body: dict) -> list[dict]:
    """Pull incoming text and audio messages from a webhook POST.

    Returns dicts with keys: from, name, kind ('text'|'audio'), and either
    text or media_id. Ignores statuses, reactions, and other media types.
    """
    out = []
    for entry in webhook_body.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            contacts = {c.get("wa_id"): c.get("profile", {}).get("name", "")
                        for c in value.get("contacts", [])}
            for msg in value.get("messages", []):
                phone = msg["from"]
                name = contacts.get(phone, "")
                msg_type = msg.get("type")
                if msg_type == "text":
                    out.append({
                        "from": phone,
                        "name": name,
                        "kind": "text",
                        "text": msg["text"]["body"],
                    })
                elif msg_type == "audio" and msg.get("audio", {}).get("id"):
                    out.append({
                        "from": phone,
                        "name": name,
                        "kind": "audio",
                        "media_id": msg["audio"]["id"],
                    })
    return out
