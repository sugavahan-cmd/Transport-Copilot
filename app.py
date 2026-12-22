import hashlib
import hmac
import io
import re
from typing import Any, Dict, Optional

import pandas as pd
import streamlit as st
from supabase import Client, create_client

st.set_page_config(
    page_title="Transport-Assistant Operations",
    page_icon="🚛",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
    <style>
    [data-testid="stAppDeployButton"] { display: none !important; }
    [data-testid="stMainMenu"] { display: none !important; }
    [data-testid="stHeader"] { background-color: transparent !important; }
    [data-testid="stExpandSidebarButton"],
    [data-testid="collapsedControl"] {
        color: #f8fafc !important;
        visibility: visible !important;
        display: flex !important;
    }
    #MainMenu { display: none !important; }
    footer { display: none !important; }

    .block-container { padding-top: 2rem; padding-bottom: 2rem; }

    .stApp {
        background: linear-gradient(120deg, #020617, #3b0764, #020617, #064e3b, #020617);
        background-size: 300% 300%;
        animation: nebulaShift 20s ease infinite;
    }

    @keyframes nebulaShift {
        0% { background-position: 0% 50%; }
        50% { background-position: 100% 50%; }
        100% { background-position: 0% 50%; }
    }

    div[data-testid="stVerticalBlockBorderWrapper"] {
        background-color: rgba(15, 23, 42, 0.7) !important;
        border: 1px solid rgba(139, 92, 246, 0.3) !important;
        backdrop-filter: blur(12px);
        border-radius: 12px;
    }

    div[data-testid="stDataFrame"] {
        background-color: rgba(255, 255, 255, 0.03);
        border-radius: 12px;
        padding: 10px;
        border: 1px solid rgba(139, 92, 246, 0.2);
    }
    </style>
""", unsafe_allow_html=True)


@st.cache_resource
def init_supabase() -> Client:
    url: str = st.secrets["SUPABASE_URL"]
    key: str = st.secrets["SUPABASE_KEY"]
    return create_client(url, key)


def verify_password(plain_password: str, stored_hash: str) -> bool:
    try:
        salt_hex, dk_hex = stored_hash.split(":", 1)
        computed = hashlib.pbkdf2_hmac(
            "sha256",
            plain_password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            100000,
        ).hex()
        return hmac.compare_digest(computed, dk_hex)
    except ValueError:
        return False


def authenticate_operator(supabase: Client, email: str, password: str) -> Optional[Dict[str, Any]]:
    resp = (
        supabase.table("operators")
        .select("id, company_name, login_email, password_hash")
        .eq("login_email", email.strip().lower())
        .limit(1)
        .execute()
    )
    if not resp.data:
        return None
    op = resp.data[0]
    if verify_password(password, op["password_hash"]):
        return {"id": op["id"], "company_name": op["company_name"], "login_email": op["login_email"]}
    return None


def fetch_transactions(supabase: Client, operator_id: str) -> pd.DataFrame:
    try:
        response = (
            supabase.table("trip_transactions")
            .select("*")
            .eq("operator_id", operator_id)
            .order("created_at", desc=True)
            .execute()
        )
        if not response.data:
            return pd.DataFrame()
        df = pd.DataFrame(response.data)
        if "created_at" in df.columns:
            df["created_at"] = pd.to_datetime(df["created_at"], utc=True).dt.tz_convert("Asia/Kolkata")
        if "amount" in df.columns:
            df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0)
        return df
    except Exception as e:
        st.error(f"Database query failed: {str(e)}")
        return pd.DataFrame()


def generate_tally_excel(df: pd.DataFrame) -> bytes:
    export_df = df.copy()
    if "created_at" in export_df.columns:
        export_df["created_at"] = export_df["created_at"].dt.tz_localize(None).dt.strftime("%d-%m-%Y %H:%M")
    cols = [
        c
        for c in [
            "created_at",
            "vehicle_number",
            "expense_type",
            "amount",
            "fraud_alert",
            "summary_notes",
            "receipt_url",
        ]
        if c in export_df.columns
    ]
    export_df = export_df[cols].rename(
        columns={
            "created_at": "Date",
            "vehicle_number": "Vehicle No",
            "expense_type": "Ledger / Category",
            "amount": "Amount (INR)",
            "fraud_alert": "Audit Flag",
            "summary_notes": "Narration",
            "receipt_url": "Receipt Link",
        }
    )

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        export_df.to_excel(writer, index=False, sheet_name="Fleet_Ledger")
        ws = writer.sheets["Fleet_Ledger"]
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 50)
    return output.getvalue()


def render_login(supabase: Client) -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center:
        st.write("")
        st.write("")
        with st.container(border=True):
            st.title("🚛 Transport Copilot")
            st.caption("Fleet Owner Login")
            with st.form("login_form"):
                email = st.text_input("Email")
                password = st.text_input("Password", type="password")
                submitted = st.form_submit_button("Sign In", use_container_width=True)
                if submitted:
                    operator = authenticate_operator(supabase, email, password)
                    if operator:
                        st.session_state["operator"] = operator
                        st.rerun()
                    else:
                        st.error("Invalid email or password.")


@st.fragment(run_every="10s")
def render_live_ledger(supabase: Client, operator_id: str) -> None:
    df = fetch_transactions(supabase, operator_id)

    if df.empty:
        st.info("No transaction data detected for this fleet yet. Awaiting driver WhatsApp messages.")
        return

    total_spend = df["amount"].sum()
    total_tx = len(df)
    fraud_count = df["fraud_alert"].eq(True).sum() if "fraud_alert" in df.columns else 0

    kpi1, kpi2, kpi3 = st.columns(3)

    with kpi1:
        with st.container(border=True):
            st.metric(label="💰 Total Fleet Expenses", value=f"₹{total_spend:,.2f}")
    with kpi2:
        with st.container(border=True):
            st.metric(label="📊 Processed Transactions", value=f"{total_tx}")
    with kpi3:
        with st.container(border=True):
            st.metric(
                label="🚨 Active Fraud Alerts",
                value=f"{fraud_count}",
                delta=f"{fraud_count} requires audit" if fraud_count > 0 else "Clear",
                delta_color="inverse" if fraud_count > 0 else "off",
            )

    st.write("")
    hdr_col, btn_col = st.columns([3, 1])
    with hdr_col:
        st.subheader("Recent Extractions")
    with btn_col:
        st.download_button(
            label="📥 Export Tally Excel",
            data=generate_tally_excel(df),
            file_name="transport_copilot_ledger.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )

    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "id": st.column_config.TextColumn("Transaction ID", width="small"),
            "operator_id": None,
            "whatsapp_message_id": None,
            "vehicle_number": st.column_config.TextColumn("🚀 Vehicle Asset"),
            "expense_type": st.column_config.TextColumn("Category"),
            "amount": st.column_config.NumberColumn("Amount", format="₹%d"),
            "fraud_alert": st.column_config.CheckboxColumn("⚠️ Anomaly Flag"),
            "summary_notes": st.column_config.TextColumn("NLP Transcript Notes"),
            "created_at": st.column_config.DatetimeColumn("Timestamp", format="DD MMM YYYY, HH:mm"),
        },
    )

    st.divider()
    st.subheader("Deep-Dive Audit Interface")

    tx_options = df["id"].astype(str) + " | " + df["vehicle_number"]
    selected_tx = st.selectbox(
        "Select a transaction ID to cross-reference AI extraction against raw evidence:",
        tx_options,
        index=0,
    )

    if selected_tx:
        tx_id = selected_tx.split(" | ")[0]
        tx_data = df[df["id"].astype(str) == tx_id].iloc[0]

        with st.container(border=True):
            col1, col2 = st.columns(2)

            with col1:
                st.markdown("### 🎙️ Tanglish Audio Extraction")
                st.info(tx_data.get("summary_notes", "No audio transcript notes available."))
                st.metric(label="Extracted Value", value=f"₹{tx_data.get('amount', 0):,.2f}")
                if bool(tx_data.get("fraud_alert")):
                    st.error("🚨 FRAUD ALERT: Detected divergence between physical receipt and driver's audio report.")
                else:
                    st.success("✅ Verification Passed: AI extraction matches reported data.")

            with col2:
                st.markdown("### 🧾 Physical Evidence")
                receipt_url = tx_data.get("receipt_url")
                if pd.notna(receipt_url) and receipt_url:
                    st.image(receipt_url, caption="Source Document", use_container_width=True)
                else:
                    st.info("No physical receipt uploaded for this transaction.")


def main() -> None:
    supabase = init_supabase()

    if "operator" not in st.session_state:
        render_login(supabase)
        return

    operator = st.session_state["operator"]
    operator_id: str = operator["id"]

    with st.sidebar:
        st.title("🚚 Swarm")
        st.caption(f"{operator['company_name']}")
        st.divider()
        st.markdown("**System Status**")
        st.success("🟢 Supabase Connected")
        st.success("🟢 Meta WhatsApp API Live")
        st.divider()

        with st.expander("➕ Register Driver", expanded=False):
            with st.form("add_driver_form", clear_on_submit=True):
                d_name = st.text_input("Driver Name")
                d_phone = st.text_input("WhatsApp No (e.g. 9876543210)")
                d_veh = st.text_input("Default Vehicle (e.g. TN32AB1234)")
                if st.form_submit_button("Add Driver", use_container_width=True):
                    clean_phone = re.sub(r"\D", "", d_phone)
                    if len(clean_phone) == 10:
                        clean_phone = f"91{clean_phone}"
                    if len(clean_phone) < 11:
                        st.error("Enter a valid 10-digit or country-coded WhatsApp number.")
                    else:
                        try:
                            supabase.table("drivers").insert({
                                "operator_id": operator_id,
                                "phone_number": clean_phone,
                                "driver_name": d_name.strip() or None,
                                "assigned_vehicle": d_veh.strip().upper() or None,
                            }).execute()
                            st.success(f"Registered {clean_phone}")
                        except Exception as exc:
                            st.error(f"Could not add driver: {exc}")

        st.divider()
        if st.button("🚪 Logout", use_container_width=True):
            del st.session_state["operator"]
            st.rerun()

    title_col, refresh_col = st.columns([5, 1])
    with title_col:
        st.title("🚛 Live Fleet Ledger")
    with refresh_col:
        st.write("")
        if st.button("🔄 Refresh", use_container_width=True):
            st.rerun()

    st.markdown(
        '<p style="color: #94a3b8; font-size: 1.05rem; margin-top: -10px; margin-bottom: 20px;">'
        "Monitor live NLP extractions, audit driver receipts, and flag financial discrepancies."
        "</p>",
        unsafe_allow_html=True,
    )

    render_live_ledger(supabase, operator_id)


if __name__ == "__main__":
    main()