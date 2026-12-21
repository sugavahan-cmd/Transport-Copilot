import base64
import json
import os
import re
from typing import Any, Dict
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


def build_ledger_json(ocr_text: str = "", driver_claim: str = "") -> Dict[str, Any]:
    prompt = f"""
    OCR Text (Truth from Receipt): {ocr_text or "None"}
    Driver Claim (Voice/Text): {driver_claim or "None"}

    Tanglish Number Glossary:
    - nooru = 100, irunooru = 200, munnooru = 300, nanooru = 400, ainooru = 500
    - ettnooru = 800, ennooru = 800
    - aayiram = 1000, rendayiram = 2000, moonayiram = 3000
    - naalayiram = 4000, naalayarathi ettnooru = 4800, pathayiram = 10000

    Return strict JSON:
    1. Extract vehicle_number (uppercase, no spaces, fix OCR state-code typos like IN32 -> TN32; use "UNKNOWN" if missing) and expense_type (e.g., "Diesel", "Toll", "Repair", "Bata", "Other").
    2. Extract amount_receipt_ocr (float, 0.0 if no receipt) and amount_claimed (float, 0.0 if no claim).
    3. Set final_amount to amount_receipt_ocr if > 0 else amount_claimed.
    4. Set fraud_alert to true ONLY if both amounts > 0 and amount_claimed > amount_receipt_ocr.
    5. Provide a concise summary_notes string.

    {{
      "vehicle_number": "string",
      "expense_type": "string",
      "amount_receipt_ocr": 0.0,
      "amount_claimed": 0.0,
      "final_amount": 0.0,
      "fraud_alert": false,
      "summary_notes": "string"
    }}
    """
    res = client.chat.completions.create(
        model="qwen/qwen3.8-27b",
        messages=[
            {"role": "system", "content": "You are a bilingual fleet fraud auditor. Output valid JSON only."},
            {"role": "user", "content": prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.0,
    )
    data = json.loads(res.choices[0].message.content)
    data["vehicle_number"] = normalize_vehicle_number(str(data.get("vehicle_number", "")))
    return data