"""Speech-to-text for WhatsApp voice notes via OpenAI Whisper."""
from __future__ import annotations

import io

from openai import OpenAI

from .config import OPENAI_API_KEY, WHISPER_MODEL

WHISPER_PROMPT = (
    "Guyana real estate inquiry. Areas: Lamaha Gardens, Eccles, Providence, "
    "Parika, Georgetown, EBD, ECD. GYD, USD, rent, buy, transport title, lease."
)

_client = OpenAI(api_key=OPENAI_API_KEY)


def _filename_for_mime(mime_type: str) -> str:
    if "mpeg" in mime_type or "mp3" in mime_type:
        return "voice.mp3"
    if "mp4" in mime_type or "m4a" in mime_type:
        return "voice.m4a"
    return "voice.ogg"


def transcribe_audio(data: bytes, mime_type: str = "") -> str:
    """Transcribe audio bytes; returns empty string on failure."""
    if not data:
        return ""
    try:
        resp = _client.audio.transcriptions.create(
            model=WHISPER_MODEL,
            file=(_filename_for_mime(mime_type), io.BytesIO(data)),
            prompt=WHISPER_PROMPT,
            language="en",
        )
        return (resp.text or "").strip()
    except Exception:
        return ""
