"""Guardrails required before any outbound call or message.

India rules this enforces (not legal advice; confirm with your counsel):
  * DPDP Act 2023: only contact people who gave consent for this purpose; honour withdrawal.
  * TRAI TCCCPR 2018: no promotional calls/SMS to NCPR (DND) numbers without explicit consent,
    use DLT-registered headers/templates, call only 09:00-21:00.
  * Every contact must identify the business and offer an easy opt-out.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from . import db, settings

IST = ZoneInfo("Asia/Kolkata")
OPT_OUT_WORDS = {"stop", "unsubscribe", "dnd", "don't call", "dont call", "do not call", "remove my number",
                 "not interested stop", "band karo", "call mat karo", "vaddu", "call cheyakandi"}


def within_call_window(when: datetime | None = None) -> bool:
    t = (when or datetime.now(IST)).astimezone(IST)
    return settings.CALL_WINDOW_START <= t.hour < settings.CALL_WINDOW_END


def next_call_window_start(when: datetime | None = None) -> datetime:
    """Next moment calls are allowed (now if inside the window). Returned in UTC."""
    t = (when or datetime.now(IST)).astimezone(IST)
    if within_call_window(t):
        return t.astimezone(timezone.utc)
    start = t.replace(hour=settings.CALL_WINDOW_START, minute=0, second=0, microsecond=0)
    if t.hour >= settings.CALL_WINDOW_END:
        start += timedelta(days=1)
    return start.astimezone(timezone.utc)


def is_on_dnd(phone: str) -> bool:
    """Optional NCPR scrub via your provider. Returns False if no provider configured."""
    url = settings.env("DND_CHECK_URL")
    if not url:
        return False
    try:
        r = httpx.get(url, params={"phone": phone}, headers={"Authorization": f"Bearer {settings.env('DND_CHECK_API_KEY')}"},
                      timeout=10)
        return bool(r.json().get("dnd"))
    except Exception:
        return True  # fail closed: if we can't check, treat as DND


def can_contact(lead) -> tuple[bool, str]:
    if lead is None:
        return False, "lead not found"
    if lead["status"] == "do_not_contact" or db.is_opted_out(lead["phone"]):
        return False, "opted out"
    if not lead["consent_at"] or not lead["consent_text"]:
        return False, "no recorded consent"
    if is_on_dnd(lead["phone"]) and lead["consent_source"] not in ("lead_form", "website_form", "portal_enquiry", "inbound_call"):
        # Explicit, recorded consent from the person's own enquiry can override NCPR; anything weaker cannot.
        return False, "number on DND without explicit consent"
    if not within_call_window():
        return False, "outside calling hours"
    return True, "ok"


def is_opt_out_text(text: str) -> bool:
    t = (text or "").lower().strip()
    return any(w in t for w in OPT_OUT_WORDS)
