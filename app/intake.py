"""Lead intake from opt-in sources only. Each lead is stored with the consent the person gave."""
import csv
import io

import httpx

from . import db, settings

WEBSITE_CONSENT = ("I agree to be contacted by {builder} by call, SMS and WhatsApp about {project}, "
                   "even if my number is on DND.")


def from_website_form(form: dict, project: dict) -> int:
    if form.get("consent") not in ("on", "true", "yes", True):
        raise ValueError("consent checkbox not ticked")
    return db.upsert_lead(
        name=form.get("name", ""), phone=form["phone"], email=form.get("email", ""),
        budget=form.get("budget", ""), preferred_config=form.get("config", ""),
        language=form.get("language", "English"), source="website",
        consent_text=WEBSITE_CONSENT.format(builder=project["builder_name"], project=project["project_name"]),
        consent_source="website_form",
    )


def _field_map(field_data: list[dict]) -> dict:
    return {f["name"].lower(): (f.get("values") or [""])[0] for f in field_data}


def from_meta_leadgen(leadgen_id: str) -> int:
    """Facebook/Instagram Lead Ads. Add a custom consent question/disclaimer to the form in Ads Manager."""
    r = httpx.get(f"https://graph.facebook.com/v21.0/{leadgen_id}",
                  params={"access_token": settings.env("META_PAGE_ACCESS_TOKEN")}, timeout=15)
    r.raise_for_status()
    f = _field_map(r.json().get("field_data", []))
    return db.upsert_lead(
        name=f.get("full_name", ""), phone=f.get("phone_number", ""), email=f.get("email", ""),
        budget=f.get("budget", ""), preferred_config=f.get("villa_type", ""), source="meta_lead_ad",
        consent_text=f"Submitted Meta lead form {leadgen_id} with builder's contact disclaimer",
        consent_source="lead_form",
    )


def from_google_lead_form(payload: dict) -> int:
    """Google Ads lead form extension webhook."""
    if payload.get("google_key") != settings.env("WEBHOOK_SHARED_SECRET"):
        raise PermissionError("bad google_key")
    cols = {c["column_id"]: c.get("string_value", "") for c in payload.get("user_column_data", [])}
    return db.upsert_lead(
        name=cols.get("FULL_NAME", ""), phone=cols.get("PHONE_NUMBER", ""), email=cols.get("EMAIL", ""),
        source="google_lead_form",
        consent_text=f"Submitted Google Ads lead form {payload.get('lead_id', '')}", consent_source="lead_form",
    )


PORTAL_COLUMNS = {  # header aliases seen in 99acres / MagicBricks / Housing.com exports
    "name": ["name", "customer name", "buyer name", "lead name"],
    "phone": ["phone", "mobile", "mobile number", "contact number", "phone number"],
    "email": ["email", "email id", "email address"],
    "budget": ["budget"],
}


def from_portal_csv(text: str, portal: str) -> list[int]:
    """Leads that enquired on YOUR listing on a portal (export from your portal dashboard)."""
    reader = csv.DictReader(io.StringIO(text))
    header = {h.lower().strip(): h for h in reader.fieldnames or []}

    def col(row, key):
        for alias in PORTAL_COLUMNS[key]:
            if alias in header:
                return row.get(header[alias], "")
        return ""

    ids = []
    for row in reader:
        phone = col(row, "phone")
        if not phone:
            continue
        ids.append(db.upsert_lead(
            name=col(row, "name"), phone=phone, email=col(row, "email"), budget=col(row, "budget"),
            source=portal, consent_text=f"Enquired on our {portal} listing", consent_source="portal_enquiry"))
    return ids
