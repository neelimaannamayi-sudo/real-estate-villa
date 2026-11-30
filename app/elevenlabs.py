"""Voice calls through your own ElevenLabs agent (ElevenLabs Agents platform).

Our app keeps lead intake, consent, calling hours and the follow-up schedule. ElevenLabs does the talking:
  * outbound: we ask ElevenLabs to ring the lead (Twilio or SIP-trunk number imported into ElevenLabs)
  * inbound:  your number is attached to the agent in ElevenLabs; it asks us who the caller is (initiation webhook)
  * after every call: ElevenLabs posts the transcript + extracted fields (post-call webhook) and we update the CRM
"""
import hashlib
import hmac
import json
import time

import httpx

from . import db, settings

API = "https://api.elevenlabs.io"
LANG_CODES = {"English": "en", "Hindi": "hi", "Telugu": "te"}
# Fields to add under the agent's Analysis > Data collection (name: description), so we can update the CRM.
DATA_COLLECTION = {
    "lead_status": "One of: contacted, interested, visit_booked, lost, do_not_contact. Use do_not_contact if the customer asked not to be called or messaged again.",
    "site_visit_at": "Agreed site visit date and time in ISO format (YYYY-MM-DDTHH:MM, India time), or empty.",
    "callback_at": "Date and time the customer asked to be called back, ISO format India time, or empty.",
    "budget": "Customer's budget as they said it, or empty.",
    "preferred_config": "Villa type they want, e.g. 3 BHK or 4 BHK, or empty.",
    "language": "Language the customer spoke: English, Telugu or Hindi.",
    "send_brochure": "true if the customer wants the brochure on WhatsApp, else false.",
}


def enabled_for(lead) -> bool:
    if settings.env("VOICE_PROVIDER", "twilio").lower() != "elevenlabs":
        return False
    langs = [l.strip() for l in settings.env("ELEVENLABS_LANGUAGES", "English,Hindi,Telugu").split(",")]
    return (lead["language"] or "English") in langs


def dynamic_variables(lead, direction: str) -> dict:
    """Must match the {{variables}} used in your agent's prompt / first message."""
    name = (lead["name"] or "").strip() if lead else ""
    p = settings.load_project()
    if direction == "inbound":
        opening = (f"Thank you for calling {p['builder_name']}. I'm {p['agent_name']}, an AI assistant. "
                   f"How can I help you{', ' + name if name else ''}?")
    else:
        opening = (f"Hello {name or 'there'}, this is {p['agent_name']}, an AI assistant from {p['builder_name']}. "
                   f"You enquired about our villas at {p['project_name']}. Is this a good time to talk?")
    return {
        "opening_line": opening,
        "lead_id": str(lead["id"]) if lead else "",
        "customer_name": name or "there",
        "lead_source": (lead["source"] if lead else "") or "phone call",
        "budget": (lead["budget"] if lead else "") or "unknown",
        "preferred_config": (lead["preferred_config"] if lead else "") or "unknown",
        "preferred_language": (lead["language"] if lead else "") or "English",
        "call_direction": direction,
        "site_visit_at": (lead["site_visit_at"] if lead else "") or "none",
    }


def place_call(lead) -> str:
    body = {
        "agent_id": settings.env("ELEVENLABS_AGENT_ID"),
        "agent_phone_number_id": settings.env("ELEVENLABS_PHONE_NUMBER_ID"),
        "to_number": lead["phone"],
        "conversation_initiation_client_data": {"dynamic_variables": dynamic_variables(lead, "outbound")},
    }
    if settings.DRY_RUN:
        print(f"[DRY_RUN] ElevenLabs would call {lead['phone']}: {json.dumps(body)}")
        return f"dry-run-el-{lead['id']}"
    kind = "sip-trunk" if settings.env("ELEVENLABS_TELEPHONY", "twilio") == "sip_trunk" else "twilio"
    r = httpx.post(f"{API}/v1/convai/{kind}/outbound-call", json=body,
                   headers={"xi-api-key": settings.env("ELEVENLABS_API_KEY")}, timeout=30)
    r.raise_for_status()
    data = r.json()
    if not data.get("success", True):
        raise RuntimeError(f"ElevenLabs refused the call: {data.get('message')}")
    return data.get("conversation_id") or data.get("callSid") or "elevenlabs"


def verify_signature(raw_body: bytes, header: str, tolerance_secs: int = 30 * 60) -> bool:
    """ElevenLabs-Signature: 't=<unix>,v0=<hex hmac_sha256(secret, '<t>.<body>')>'."""
    secret = settings.env("ELEVENLABS_WEBHOOK_SECRET")
    if not secret or not header:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    ts, sig = parts.get("t", ""), parts.get("v0", "")
    if not ts.isdigit() or abs(time.time() - int(ts)) > tolerance_secs:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def initiation_data(caller_id: str) -> dict:
    """Inbound call: tell the agent who is calling. Unknown callers become new leads (they called us)."""
    phone = db.normalize_phone(caller_id)
    with db.conn() as c:
        lead = c.execute("SELECT * FROM leads WHERE phone=?", (phone,)).fetchone()
    if lead is None:
        lead_id = db.upsert_lead(name="", phone=phone, source="inbound_call",
                                 consent_text="Customer called our customer care number", consent_source="inbound_call")
        db.update_lead(lead_id, status="contacted")
        lead = db.get_lead(lead_id)
    db.log(lead["id"], "call", "in", "incoming call answered by ElevenLabs agent")
    db.update_lead(lead["id"], last_contact_at=db.now())
    return {"type": "conversation_initiation_client_data", "dynamic_variables": dynamic_variables(lead, "inbound")}


def _value(results: dict, key: str) -> str:
    v = (results or {}).get(key)
    if isinstance(v, dict):
        v = v.get("value")
    return "" if v is None else str(v).strip()


def outcome_from_post_call(payload: dict) -> tuple[int | None, dict, list[dict]]:
    """Turn a post_call_transcription payload into (lead_id, outcome dict for main.apply_outcome, transcript)."""
    data = payload.get("data", {})
    dyn = (data.get("conversation_initiation_client_data") or {}).get("dynamic_variables") or {}
    lead_id = int(dyn["lead_id"]) if str(dyn.get("lead_id", "")).isdigit() else None
    if lead_id is None:
        phone = dyn.get("system__caller_id") or dyn.get("system__called_number") or ""
        if phone:
            with db.conn() as c:
                row = c.execute("SELECT id FROM leads WHERE phone=?", (db.normalize_phone(phone),)).fetchone()
            lead_id = row["id"] if row else None
    analysis = data.get("analysis") or {}
    res = analysis.get("data_collection_results") or {}
    status = _value(res, "lead_status").lower()
    if status not in ("contacted", "interested", "visit_booked", "lost", "do_not_contact"):
        status = "contacted"
    lang = _value(res, "language").title()
    out = {
        "reply": "", "lead_status": status,
        "language": lang if lang in LANG_CODES else "",
        "site_visit_at": _value(res, "site_visit_at"), "callback_at": _value(res, "callback_at"),
        "budget": _value(res, "budget"), "preferred_config": _value(res, "preferred_config"),
        "send_brochure": _value(res, "send_brochure").lower() == "true",
        "end_conversation": True, "transfer_to_human": False,
        "summary": analysis.get("transcript_summary") or "ElevenLabs call finished",
    }
    for key in ("site_visit_at", "callback_at"):
        if out[key].lower() in ("none", "null", "empty", "n/a"):
            out[key] = ""
    transcript = [t for t in data.get("transcript") or [] if t.get("message")]
    return lead_id, out, transcript
