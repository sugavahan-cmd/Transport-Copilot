import hashlib
import hmac
import logging
import os
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from postgrest.exceptions import APIError

from ai_engine import build_ledger_json, extract_receipt_data, transcribe_tanglish
from database import get_driver_by_phone, insert_transaction, supabase, upload_receipt
from whatsapp_api import download_media, send_whatsapp_reply

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("transport_copilot")

WEBHOOK_VERIFY_TOKEN: str = os.getenv("WEBHOOK_VERIFY_TOKEN", "")
WHATSAPP_APP_SECRET: str = os.getenv("WHATSAPP_APP_SECRET", "")

app = FastAPI(title="Transport Copilot Webhook")


def verify_signature(payload: bytes, signature_header: str | None) -> bool:
    if not WHATSAPP_APP_SECRET or not signature_header:
        return False
    expected_prefix = "sha256="
    if not signature_header.startswith(expected_prefix):
        return False
    received_sig = signature_header[len(expected_prefix):]
    computed_sig = hmac.new(
        WHATSAPP_APP_SECRET.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(computed_sig, received_sig)


async def process_whatsapp_payload(payload: Dict[str, Any]) -> None:
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                messages = change.get("value", {}).get("messages", [])
                for msg in messages:
                    msg_id: Optional[str] = msg.get("id")
                    sender: str = msg.get("from", "")
                    msg_type: str = msg.get("type", "")

                    driver = get_driver_by_phone(sender)
                    if not driver:
                        logger.warning(f"Unregistered sender blocked: {sender}")
                        if sender:
                            await send_whatsapp_reply(
                                sender,
                                "⚠️ Number not registered. Ask your fleet manager to add your WhatsApp number in Transport Copilot.",
                            )
                        continue

                    operator_id: str = driver["operator_id"]
                    ocr_text = ""
                    driver_claim = ""
                    receipt_url: Optional[str] = None

                    if msg_type == "text":
                        driver_claim = msg.get("text", {}).get("body", "")

                    elif msg_type == "audio":
                        media_id = msg.get("audio", {}).get("id")
                        if media_id:
                            audio_bytes, _ = await download_media(media_id)
                            driver_claim = transcribe_tanglish(audio_bytes)

                    elif msg_type == "image":
                        image_obj = msg.get("image", {})
                        media_id = image_obj.get("id")
                        driver_claim = image_obj.get("caption", "")
                        if media_id:
                            img_bytes, mime_type = await download_media(media_id)
                            receipt_url = upload_receipt(img_bytes, mime_type)
                            ocr_text = extract_receipt_data(img_bytes, mime_type)
                    else:
                        continue

                    expenses = build_ledger_json(ocr_text=ocr_text, driver_claim=driver_claim)
                    if not expenses:
                        logger.warning(f"No expenses extracted for msg {msg_id}")
                        continue

                    reply_lines: List[str] = []

                    for idx, item in enumerate(expenses):
                        vehicle_no = str(item.get("vehicle_number", "UNKNOWN")).strip().upper()
                        if vehicle_no == "UNKNOWN" and driver.get("assigned_vehicle"):
                            vehicle_no = driver["assigned_vehicle"]

                        category = str(item.get("expense_type", "Other")).strip()
                        amount = float(item.get("final_amount", 0.0))
                        fraud_alert = bool(item.get("fraud_alert", False))
                        notes = str(item.get("summary_notes", driver_claim))
                        item_msg_id = f"{msg_id}_{idx}" if msg_id else None

                        try:
                            insert_transaction(
                                vehicle_number=vehicle_no,
                                expense_type=category,
                                amount=amount,
                                fraud_alert=fraud_alert,
                                summary_notes=notes,
                                receipt_url=receipt_url,
                                operator_id=operator_id,
                                whatsapp_message_id=item_msg_id,
                            )
                        except APIError as api_err:
                            if getattr(api_err, "code", None) == "23505":
                                logger.info(f"Duplicate webhook skipped: {item_msg_id}")
                                continue
                            raise

                        status_flag = "⚠️ Flagged for Audit" if fraud_alert else "✅ Logged"
                        reply_lines.append(
                            f"{status_flag}\n"
                            f"Vehicle: {vehicle_no}\n"
                            f"Category: {category}\n"
                            f"Amount: ₹{amount:,.2f}"
                        )

                    if sender and reply_lines:
                        await send_whatsapp_reply(sender, "\n\n".join(reply_lines))
                        logger.info(f"Processed {len(reply_lines)} expense(s) from {sender} (operator={operator_id})")
    except Exception as exc:
        logger.error(f"Pipeline error: {exc}", exc_info=True)


@app.get("/webhook", response_class=PlainTextResponse)
async def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
) -> str:
    if hub_mode == "subscribe" and hub_verify_token == WEBHOOK_VERIFY_TOKEN:
        logger.info("Webhook verified successfully.")
        return hub_challenge or ""
    raise HTTPException(status_code=403, detail="Verification token mismatch")


@app.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks) -> Dict[str, str]:
    raw_body = await request.body()
    if not verify_signature(raw_body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status_code=403, detail="Invalid signature")
    payload = await request.json()
    background_tasks.add_task(process_whatsapp_payload, payload)
    return {"status": "accepted"}


@app.api_route("/health", methods=["GET", "HEAD"])
async def health_check() -> Dict[str, str]:
    try:
        supabase.table("trip_transactions").select("id").limit(1).execute()
        return {"status": "ok"}
    except Exception as exc:
        logger.error(f"Health check failed: {exc}")
        raise HTTPException(status_code=503, detail="Database unreachable")