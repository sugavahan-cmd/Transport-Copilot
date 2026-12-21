import os
import re
import uuid
from typing import Any, Dict, Optional
from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()

supabase_url = os.environ.get("SUPABASE_URL")
supabase_key = os.environ.get("SUPABASE_SERVICE_KEY")
DEFAULT_OPERATOR_ID = os.environ.get("DEFAULT_OPERATOR_ID")

if not supabase_url or not supabase_key:
    raise ValueError("Missing Supabase credentials in .env file.")

supabase: Client = create_client(supabase_url, supabase_key)


def normalize_phone(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")


def get_driver_by_phone(phone_number: str) -> Optional[Dict[str, Any]]:
    clean_phone = normalize_phone(phone_number)
    if not clean_phone:
        return None
    resp = (
        supabase.table("drivers")
        .select("id, operator_id, driver_name, assigned_vehicle")
        .eq("phone_number", clean_phone)
        .limit(1)
        .execute()
    )
    return resp.data[0] if resp.data else None


def upload_receipt(file_bytes: bytes, mime_type: str) -> str:
    ext = "png" if "png" in mime_type else "jpg"
    file_path = f"receipt_{uuid.uuid4().hex}.{ext}"
    supabase.storage.from_("receipts").upload(
        path=file_path,
        file=file_bytes,
        file_options={"content-type": mime_type},
    )
    return supabase.storage.from_("receipts").get_public_url(file_path)


def insert_transaction(
    vehicle_number: str,
    expense_type: str,
    amount: float,
    fraud_alert: bool,
    summary_notes: str,
    receipt_url: Optional[str] = None,
    operator_id: Optional[str] = None,
    whatsapp_message_id: Optional[str] = None,
) -> Dict[str, Any]:
    op_id = operator_id or DEFAULT_OPERATOR_ID
    if not op_id:
        raise ValueError("Missing operator_id.")
    record = {
        "operator_id": op_id,
        "vehicle_number": vehicle_number,
        "expense_type": expense_type,
        "amount": amount,
        "fraud_alert": fraud_alert,
        "summary_notes": summary_notes,
        "receipt_url": receipt_url,
        "whatsapp_message_id": whatsapp_message_id,
    }
    response = supabase.table("trip_transactions").insert(record).execute()
    return response.data[0] if response.data else record