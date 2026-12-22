import base64
import json
import os
import re
from typing import Any, Dict, List

from dotenv import load_dotenv
from groq import Groq

load_dotenv()
client = Groq(api_key=os.environ.get("GROQ_API_KEY"))


def extract_receipt_data(image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
    b64_img = base64.b64encode(image_bytes).decode("utf-8")
    resp = client.chat.completions.create(
        model="qwen/qwen3.8-27b",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Extract all text, numbers, dates, and vendor names from this receipt."},
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_img}"}},
                ],
            }
        ],
        temperature=0.0,
    )
    return resp.choices[0].message.content or ""


def transcribe_tanglish(audio_bytes: bytes, filename: str = "voice.ogg") -> str:
    tx = client.audio.transcriptions.create(
        file=(filename, audio_bytes),
        model="whisper-large-v3",
        language="ta",
        prompt="TN32, diesel, toll, puncture, bata, rooba, bill, vandi, lorry.",
    )
    return tx.text


def normalize_vehicle_number(raw_plate: str) -> str:
    if not raw_plate:
        return "UNKNOWN"
    cleaned = re.sub(r"[^A-Z0-9]", "", raw_plate.upper())
    if not cleaned or cleaned == "UNKNOWN":
        return "UNKNOWN"
    cleaned = re.sub(r"^(IN|1N|7N|TM)(?=\d{2})", "TN", cleaned)
    return cleaned


def build_ledger_json(ocr_text: str = "", driver_claim: str = "") -> List[Dict[str, Any]]:
    system_prompt = """
You are a strict fleet accounting extractor for Indian lorry operations.
Extract ALL distinct expenses mentioned in the driver's claim and/or receipt OCR.
If a message mentions multiple expenses (e.g., "diesel 4000 and puncher 1500"), split them into SEPARATE objects in the "expenses" array. Never sum different expense categories together.

Allowed expense_type values: "Diesel", "Petrol", "Toll", "Repair", "Bata", "Loading", "Other".
If receipt OCR amount and driver claim amount conflict for the same item, set "fraud_alert": true and use the receipt OCR amount as "final_amount".

Return ONLY valid JSON matching this exact schema:
{
  "expenses": [
    {
      "vehicle_number": "TN32AB1234 or UNKNOWN",
      "expense_type": "Diesel",
      "final_amount": 4000.0,
      "fraud_alert": false,
      "summary_notes": "Short clean note"
    }
  ]
}
"""
    user_content = f"Receipt OCR:\n{ocr_text or 'None'}\n\nDriver Claim:\n{driver_claim or 'None'}"

    completion = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        temperature=0.0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system_prompt.strip()},
            {"role": "user", "content": user_content},
        ],
    )

    raw = completion.choices[0].message.content or "{}"
    parsed = json.loads(raw)
    expenses = parsed.get("expenses", [])
    if isinstance(expenses, dict):
        expenses = [expenses]
    if not isinstance(expenses, list):
        return []

    for item in expenses:
        if isinstance(item, dict):
            item["vehicle_number"] = normalize_vehicle_number(str(item.get("vehicle_number", "UNKNOWN")))
    return expenses