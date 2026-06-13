"""Central config. Everything comes from environment variables (.env)."""
import os
from dotenv import load_dotenv

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o")

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "verify-me")
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./realty.db")
CHECKPOINT_DB = os.getenv("CHECKPOINT_DB", "./checkpoints.db")
GYD_PER_USD = float(os.getenv("GYD_PER_USD", "208"))
