"""
Environment/config loading. Nothing pharmacy-specific here — this is the
generic "which model, which staff numbers, where's the data" layer that
would be identical for any industry configuration of this template.
"""
import os
from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")

TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")

# Comma-separated list of WhatsApp-format numbers, e.g. "whatsapp:+234..."
PHARMACIST_NUMBERS = os.environ.get(
    "PHARMACIST_NUMBERS", "whatsapp:+2348011111111"
).split(",")

DATA_DIR = os.environ.get("DATA_DIR", "./data")
DB_PATH = os.path.join(DATA_DIR, "pharmline.db")
CHECKPOINT_DB_PATH = os.path.join(DATA_DIR, "pharmline_checkpoints.db")

# Single config value for the model — change this one line (or the env var)
# to swap models/providers later.
# MODEL_NAME = "llama-3.3-70b-versatile"   # <- switch back once free-tier quota resets
MODEL_NAME = os.environ.get("MODEL_NAME", "qwen/qwen3.6-27b")

os.makedirs(DATA_DIR, exist_ok=True)
