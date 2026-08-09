"""
FastAPI app + Twilio WhatsApp webhook (§7).

Includes Twilio request-signature validation (§7.3) — this confirms
requests genuinely came from Twilio and not a spoofed POST. Not optional
for a publicly deployed webhook, even a demo one.
"""
from fastapi import FastAPI, Form, Request, HTTPException
from fastapi.responses import Response
from twilio.request_validator import RequestValidator
from twilio.twiml.messaging_response import MessagingResponse

from app.config import TWILIO_AUTH_TOKEN
from app.db import init_db
from app.graph import run_graph_turn

app = FastAPI(title="PharmLine")

# Initialize the DB schema on startup (idempotent — CREATE TABLE IF NOT EXISTS).
# Seeding demo inventory is a separate, explicit step: `python -m scripts.seed_inventory`.
init_db()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/webhook/whatsapp")
async def whatsapp_webhook(request: Request, From: str = Form(...), Body: str = Form(...)):
    # --- Twilio signature validation (§7.3) ---
    if TWILIO_AUTH_TOKEN:
        validator = RequestValidator(TWILIO_AUTH_TOKEN)
        signature = request.headers.get("X-Twilio-Signature", "")
        # Twilio signs against the exact public URL Twilio called and the
        # posted form params — reconstruct the form dict for validation.
        form = await request.form()
        url = str(request.url)
        if not validator.validate(url, dict(form), signature):
            raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    # If TWILIO_AUTH_TOKEN isn't set (e.g. local dev without a .env yet),
    # validation is skipped — do not deploy publicly in that state.

    reply_text = run_graph_turn(customer_number=From, message_text=Body)

    resp = MessagingResponse()
    resp.message(reply_text)
    return Response(content=str(resp), media_type="application/xml")
