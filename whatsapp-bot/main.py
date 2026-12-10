import logging
import os
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response

load_dotenv()

app = FastAPI(title="Friday WhatsApp Bot")
logger = logging.getLogger(__name__)

VERIFY_TOKEN = os.getenv("VERIFY_TOKEN")
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID")
GRAPH_URL = (
    f"https://graph.facebook.com/v25.0/{PHONE_NUMBER_ID}/messages"
    if PHONE_NUMBER_ID
    else None
)


def require_whatsapp_config() -> tuple[str, str]:
    if not WHATSAPP_TOKEN or not GRAPH_URL:
        raise HTTPException(
            status_code=500,
            detail="WhatsApp is not configured. Set WHATSAPP_TOKEN and PHONE_NUMBER_ID in .env.",
        )
    return WHATSAPP_TOKEN, GRAPH_URL


@app.get("/webhook")
async def verify_webhook(request: Request) -> Response:
    if not VERIFY_TOKEN:
        raise HTTPException(
            status_code=500,
            detail="Webhook verification is not configured. Set VERIFY_TOKEN in .env.",
        )

    params = request.query_params
    if (
        params.get("hub.mode") == "subscribe"
        and params.get("hub.verify_token") == VERIFY_TOKEN
        and (challenge := params.get("hub.challenge")) is not None
    ):
        return Response(content=challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Verification token mismatch")


@app.post("/webhook")
async def receive_message(request: Request) -> dict[str, str]:
    try:
        body: dict[str, Any] = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON.") from exc

    try:
        entry = body["entry"][0]["changes"][0]["value"]
    except (KeyError, IndexError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid WhatsApp webhook payload.")

    # Meta also sends webhook events for delivery and read receipts.
    if "messages" not in entry:
        for status in entry.get("statuses", []):
            if not isinstance(status, dict) or status.get("status") != "failed":
                continue
            for error in status.get("errors", []):
                if not isinstance(error, dict):
                    continue
                error_data = error.get("error_data")
                details = error_data.get("details") if isinstance(error_data, dict) else None
                logger.error(
                    "WhatsApp message delivery failed: code=%s title=%s details=%s",
                    error.get("code"),
                    error.get("title"),
                    details,
                )
        return {"status": "ignored"}

    try:
        message = entry["messages"][0]
        sender_phone = message["from"]
        message_type = message["type"]
    except (KeyError, IndexError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid WhatsApp message payload.")

    if message_type == "text":
        try:
            user_text = message["text"]["body"].strip()
        except (KeyError, TypeError, AttributeError):
            raise HTTPException(status_code=400, detail="Invalid text message payload.")
        reply_sent = await handle_user_intent(sender_phone, user_text)
    elif message_type == "interactive":
        try:
            button_id = message["interactive"]["button_reply"]["id"]
        except (KeyError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid interactive message payload.")
        reply_sent = await send_text(sender_phone, f"You tapped *{button_id}*. Friday is on it.")
    else:
        return {"status": "ignored"}

    return {"status": "ok" if reply_sent else "reply_failed"}


async def handle_user_intent(to: str, text: str) -> bool:
    lower = text.lower()

    if "pune" in lower or "trip" in lower:
        return await send_buttons(
            to=to,
            body_text="I found 2 morning buses to Pune tomorrow. Which one should I hold?",
            buttons=[
                {"id": "book_8am", "title": "8:00 AM (₹650)"},
                {"id": "book_9am", "title": "9:00 AM (₹720)"},
            ],
        )
    return await send_text(
        to,
        f"Friday received: *'{text}'*\n\nTry sending: _'Book a trip to Pune'_ to test interactive buttons.",
    )


async def send_whatsapp_payload(payload: dict[str, Any]) -> bool:
    token, graph_url = require_whatsapp_config()
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(graph_url, headers=headers, json=payload)
    except httpx.RequestError:
        logger.exception("Could not reach the WhatsApp Graph API.")
        return False

    if response.is_error:
        logger.error(
            "WhatsApp Graph API returned HTTP %s: %s",
            response.status_code,
            response.text,
        )
        return False
    return True


async def send_text(to: str, message: str) -> bool:
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": message},
    }
    return await send_whatsapp_payload(payload)


async def send_buttons(to: str, body_text: str, buttons: list[dict[str, str]]) -> bool:
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": button["id"], "title": button["title"]}}
                    for button in buttons
                ]
            },
        },
    }
    return await send_whatsapp_payload(payload)
