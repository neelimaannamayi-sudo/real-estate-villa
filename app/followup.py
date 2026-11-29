"""Follow-up cadence + the scheduler that runs it."""
from datetime import datetime, timedelta, timezone

from . import compliance, db, settings, telephony

# attempt number -> (channel, wait before NEXT attempt)
CADENCE = {
    0: ("call", timedelta(hours=4)),
    1: ("call", timedelta(days=1)),
    2: ("whatsapp", timedelta(days=2)),
    3: ("call", timedelta(days=3)),
    4: ("whatsapp", timedelta(days=7)),
    5: ("call", timedelta(days=14)),
}
MAX_ATTEMPTS = len(CADENCE)
NURTURE_EVERY = timedelta(days=30)  # interested leads who went quiet get a monthly update


def schedule_next(lead_id: int, delay: timedelta | None = None, at_iso: str | None = None) -> None:
    lead = db.get_lead(lead_id)
    if at_iso:
        nxt = at_iso
    else:
        attempts = lead["attempts"]
        if attempts >= MAX_ATTEMPTS:
            nxt = (datetime.now(timezone.utc) + NURTURE_EVERY).isoformat(timespec="seconds") if lead["status"] in ("interested", "visit_booked", "visited") else None
            if nxt is None:
                db.update_lead(lead_id, next_followup_at=None, status="lost" if lead["status"] in ("new", "contacted") else lead["status"])
                return
        else:
            wait = delay or CADENCE[attempts][1]
            nxt = (datetime.now(timezone.utc) + wait).isoformat(timespec="seconds")
    db.update_lead(lead_id, next_followup_at=nxt)


def whatsapp_text(project: dict, lead) -> str:
    name = (lead["name"] or "").split(" ")[0] or "there"
    if lead["status"] == "visit_booked" and lead["site_visit_at"]:
        return (f"Hi {name}, reminder of your site visit to {project['project_name']} on {lead['site_visit_at']}. "
                f"Location: {project['site_visit']['address']}. Reply STOP to opt out.")
    return (f"Hi {name}, this is {project['builder_name']} about {project['project_name']} villas at {project['location']}. "
            f"Brochure: {project['brochure_url']}. Reply with a convenient time for a site visit, or STOP to opt out.")


def run_one(lead, project: dict) -> str:
    ok, why = compliance.can_contact(lead)
    if not ok:
        if why == "outside calling hours":
            db.update_lead(lead["id"], next_followup_at=compliance.next_call_window_start().isoformat(timespec="seconds"))
            return why  # queued for the next calling window
        if why in ("opted out", "no recorded consent", "number on DND without explicit consent"):
            db.update_lead(lead["id"], next_followup_at=None, status="do_not_contact" if why != "no recorded consent" else lead["status"])
        return why
    channel = CADENCE.get(min(lead["attempts"], MAX_ATTEMPTS - 1))[0]
    if lead["status"] == "visit_booked":
        channel = "whatsapp"  # reminders, not sales calls
    if channel == "call":
        sid = telephony.place_call(lead)
        db.log(lead["id"], "call", "out", f"call placed {sid}")
    else:
        telephony.send_whatsapp(lead, whatsapp_text(project, lead))
    db.update_lead(lead["id"], attempts=lead["attempts"] + 1, last_contact_at=db.now(),
                   status="contacted" if lead["status"] == "new" else lead["status"])
    schedule_next(lead["id"])
    return channel


def contact_now(lead_id: int) -> str:
    """Called right after a new enquiry: ring them within seconds, or queue for the next calling window."""
    lead = db.get_lead(lead_id)
    if lead is None or lead["attempts"] > 0:
        return "already contacted"
    result = run_one(lead, settings.load_project())
    print(f"[instant] lead {lead_id}: {result}")
    return result


def tick() -> None:
    project = settings.load_project()
    for lead in db.due_followups(db.now()):
        result = run_one(lead, project)
        print(f"[followup] lead {lead['id']} {lead['phone']}: {result}")


def start_scheduler():
    from apscheduler.schedulers.background import BackgroundScheduler
    s = BackgroundScheduler(timezone="Asia/Kolkata")
    s.add_job(tick, "interval", minutes=5, id="followups", max_instances=1, coalesce=True)
    s.start()
    return s
