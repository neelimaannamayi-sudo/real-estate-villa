import json
import secrets
from xml.sax.saxutils import escape
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import agent, compliance, db, followup, intake, settings, telephony

app = FastAPI(title="Villa Lead Agent")
security = HTTPBasic()
IST = ZoneInfo("Asia/Kolkata")


@app.on_event("startup")
def _startup():
    db.init()
    if settings.env("DISABLE_SCHEDULER") != "true":
        followup.start_scheduler()


def admin(creds: HTTPBasicCredentials = Depends(security)):
    if not secrets.compare_digest(creds.password, settings.env("ADMIN_PASSWORD", "change-me")):
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})


async def verify_twilio(request: Request):
    if settings.DRY_RUN:
        return
    from twilio.request_validator import RequestValidator
    form = dict(await request.form())
    if not RequestValidator(settings.env("TWILIO_AUTH_TOKEN")).validate(
            str(request.url), form, request.headers.get("X-Twilio-Signature", "")):
        raise HTTPException(403, "bad Twilio signature")


# ---------- Lead intake ----------
@app.get("/enquire", response_class=HTMLResponse)
def enquiry_page():
    p = settings.load_project()
    html = (settings.ROOT / "static" / "enquiry_form.html").read_text()
    return html.replace("{{PROJECT}}", p["project_name"]).replace("{{BUILDER}}", p["builder_name"]).replace("{{LOCATION}}", p["location"])


@app.post("/leads/website")
async def website_lead(request: Request):
    form = dict(await request.form())
    try:
        lead_id = intake.from_website_form(form, settings.load_project())
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    return HTMLResponse("<h2>Thank you! Our team will contact you shortly.</h2>") if "text/html" in request.headers.get("accept", "") else {"lead_id": lead_id}


@app.get("/leads/meta")
def meta_verify(request: Request):
    q = request.query_params
    if q.get("hub.verify_token") == settings.env("META_VERIFY_TOKEN"):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403)


@app.post("/leads/meta")
async def meta_lead(request: Request):
    body = await request.json()
    ids = []
    for entry in body.get("entry", []):
        for ch in entry.get("changes", []):
            if ch.get("field") == "leadgen":
                ids.append(intake.from_meta_leadgen(ch["value"]["leadgen_id"]))
    return {"lead_ids": ids}


@app.post("/leads/google")
async def google_lead(request: Request):
    try:
        return {"lead_id": intake.from_google_lead_form(await request.json())}
    except PermissionError:
        raise HTTPException(403)


@app.post("/leads/portal-csv", dependencies=[Depends(admin)])
async def portal_csv(portal: str = Form(...), file: UploadFile = File(...)):
    ids = intake.from_portal_csv((await file.read()).decode("utf-8-sig"), portal)
    return {"imported": len(ids)}


# ---------- Voice agent (Twilio webhooks) ----------
def _transcript(call_sid: str, lead_id: int) -> list:
    with db.conn() as c:
        row = c.execute("SELECT transcript FROM call_sessions WHERE call_sid=?", (call_sid,)).fetchone()
        if not row:
            c.execute("INSERT INTO call_sessions (call_sid, lead_id, created_at) VALUES (?,?,?)", (call_sid, lead_id, db.now()))
            return []
        return json.loads(row["transcript"])


def _save_transcript(call_sid: str, t: list):
    with db.conn() as c:
        c.execute("UPDATE call_sessions SET transcript=? WHERE call_sid=?", (json.dumps(t, ensure_ascii=False), call_sid))


def apply_outcome(lead_id: int, out: dict, channel: str):
    lead = db.get_lead(lead_id)
    fields = {"status": out["lead_status"]}
    if out.get("budget"):
        fields["budget"] = out["budget"]
    if out.get("preferred_config"):
        fields["preferred_config"] = out["preferred_config"]
    if out.get("language"):
        fields["language"] = out["language"]
    if out.get("summary"):
        fields["notes"] = (lead["notes"] or "") + f"\n[{db.now()}] {channel}: {out['summary']}"
    if out["lead_status"] == "visit_booked" and out.get("site_visit_at"):
        fields["site_visit_at"] = out["site_visit_at"]
    db.update_lead(lead_id, **fields)
    if out["lead_status"] == "do_not_contact":
        db.add_optout(lead["phone"], f"asked during {channel}")
        return
    if out.get("send_brochure"):
        telephony.send_whatsapp(db.get_lead(lead_id), followup.whatsapp_text(settings.load_project(), db.get_lead(lead_id)))
    if out.get("callback_at"):
        try:
            at = datetime.fromisoformat(out["callback_at"]).replace(tzinfo=IST) if "+" not in out["callback_at"] else datetime.fromisoformat(out["callback_at"])
            followup.schedule_next(lead_id, at_iso=at.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"))
        except ValueError:
            pass
    elif out["lead_status"] == "visit_booked" and out.get("site_visit_at"):
        try:
            visit = datetime.fromisoformat(out["site_visit_at"]).replace(tzinfo=IST)
            reminder = visit.replace(hour=max(9, visit.hour - 3))
            followup.schedule_next(lead_id, at_iso=reminder.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"))
        except ValueError:
            pass


@app.post("/voice/answer", dependencies=[Depends(verify_twilio)])
async def voice_answer(request: Request, lead_id: int):
    form = dict(await request.form())
    lead = db.get_lead(lead_id)
    if form.get("AnsweredBy", "human").startswith("machine"):
        return Response('<?xml version="1.0"?><Response><Hangup/></Response>', media_type="application/xml")
    call_sid = form.get("CallSid", f"local-{lead_id}")
    t = _transcript(call_sid, lead_id)
    out = agent.respond(settings.load_project(), dict(lead), t)
    t.append({"role": "user", "content": "(call connected; customer said hello)"})
    t.append({"role": "assistant", "content": out["reply"]})
    _save_transcript(call_sid, t)
    db.log(lead_id, "call", "out", f"AI: {out['reply']}")
    return Response(telephony.twiml_say_and_listen(out["reply"], out["language"], lead_id, out["end_conversation"]),
                    media_type="application/xml")


@app.post("/voice/turn", dependencies=[Depends(verify_twilio)])
async def voice_turn(request: Request, lead_id: int, silence: int = 0):
    form = dict(await request.form())
    call_sid = form.get("CallSid", f"local-{lead_id}")
    said = form.get("SpeechResult", "") or ("(customer silent)" if silence else "(unclear)")
    lead = db.get_lead(lead_id)
    t = _transcript(call_sid, lead_id)
    db.log(lead_id, "call", "in", f"Customer: {said}")
    t.append({"role": "user", "content": said})
    if compliance.is_opt_out_text(said):
        out = {**agent.FALLBACK, "reply": "Sorry for the trouble. We will not contact you again. Thank you.",
               "lead_status": "do_not_contact", "summary": "Opted out on call", "language": lead["language"] or "English"}
    else:
        out = agent.respond(settings.load_project(), dict(lead), t)
    t.append({"role": "assistant", "content": out["reply"]})
    _save_transcript(call_sid, t)
    db.log(lead_id, "call", "out", f"AI: {out['reply']}")
    end = out["end_conversation"] or len(t) > 40
    if end:
        apply_outcome(lead_id, out, "call")
    return Response(telephony.twiml_say_and_listen(out["reply"], out["language"], lead_id, end), media_type="application/xml")


@app.post("/voice/status", dependencies=[Depends(verify_twilio)])
async def voice_status(request: Request, lead_id: int):
    form = dict(await request.form())
    db.log(lead_id, "call", "status", f"{form.get('CallStatus')} {form.get('CallDuration', '')}s")
    return {"ok": True}


# ---------- WhatsApp / SMS inbound ----------
@app.post("/messages/inbound", dependencies=[Depends(verify_twilio)])
async def inbound_message(request: Request):
    form = dict(await request.form())
    phone = db.normalize_phone(form.get("From", "").replace("whatsapp:", ""))
    body = form.get("Body", "")
    channel = "whatsapp" if form.get("From", "").startswith("whatsapp:") else "sms"
    with db.conn() as c:
        lead = c.execute("SELECT * FROM leads WHERE phone=?", (phone,)).fetchone()
    if lead is None:  # someone messaged us first: that's an inbound enquiry with consent to reply
        lead_id = db.upsert_lead(name=form.get("ProfileName", ""), phone=phone, source=f"inbound_{channel}",
                                 consent_text=f"Customer messaged us first on {channel}", consent_source="inbound_call")
        lead = db.get_lead(lead_id)
    db.log(lead["id"], channel, "in", body)
    if compliance.is_opt_out_text(body):
        db.add_optout(phone, f"replied STOP on {channel}")
        reply = "You have been unsubscribed and won't be contacted again."
    else:
        history = [{"role": "user" if i["direction"] == "in" else "assistant", "content": i["content"]}
                   for i in db.interactions(lead["id"]) if i["channel"] == channel and i["direction"] in ("in", "out")]
        while history and history[0]["role"] != "user":
            history.pop(0)
        out = agent.respond(settings.load_project(), dict(lead), history[-20:], channel=channel)
        apply_outcome(lead["id"], out, channel)
        reply = out["reply"]
    db.log(lead["id"], channel, "out", reply)
    return Response(f'<?xml version="1.0"?><Response><Message>{escape(reply)}</Message></Response>',
                    media_type="application/xml")


# ---------- CRM dashboard ----------
@app.get("/", response_class=HTMLResponse, dependencies=[Depends(admin)])
def dashboard(status: str | None = None):
    leads = db.list_leads(status)
    counts = {s: 0 for s in db.STATUSES}
    for l in db.list_leads():
        counts[l["status"]] = counts.get(l["status"], 0) + 1
    pills = " ".join(f'<a class="pill" href="/?status={s}">{s.replace("_", " ")} <b>{n}</b></a>' for s, n in counts.items())
    rows = "".join(
        f"<tr><td><a href='/lead/{l['id']}'>{l['name'] or '-'}</a></td><td>{l['phone']}</td><td>{l['source']}</td>"
        f"<td>{l['status']}</td><td>{l['site_visit_at'] or ''}</td><td>{l['attempts']}</td><td>{l['next_followup_at'] or ''}</td></tr>"
        for l in leads)
    return f"""<html><head><title>Villa leads</title><style>
    body{{font-family:system-ui;margin:24px}} table{{border-collapse:collapse;width:100%}}
    td,th{{border-bottom:1px solid #ddd;padding:6px;text-align:left}} .pill{{display:inline-block;padding:4px 10px;
    margin:2px;border-radius:12px;background:#eef;text-decoration:none;color:#223}}</style></head><body>
    <h1>Lead pipeline</h1><p><a class="pill" href="/">all</a> {pills}</p>
    <form action="/leads/portal-csv" method="post" enctype="multipart/form-data">Import portal leads CSV:
    <select name="portal"><option>99acres</option><option>magicbricks</option><option>housing.com</option></select>
    <input type="file" name="file" accept=".csv"><button>Import</button></form>
    <table><tr><th>Name</th><th>Phone</th><th>Source</th><th>Status</th><th>Site visit</th><th>Attempts</th><th>Next follow-up (UTC)</th></tr>{rows}</table>
    </body></html>"""


@app.get("/lead/{lead_id}", response_class=HTMLResponse, dependencies=[Depends(admin)])
def lead_page(lead_id: int):
    l = db.get_lead(lead_id)
    if not l:
        raise HTTPException(404)
    log = "".join(f"<li><small>{i['created_at']} {i['channel']} {i['direction']}</small> {i['content']}</li>" for i in db.interactions(lead_id))
    opts = "".join(f"<option {'selected' if s == l['status'] else ''}>{s}</option>" for s in db.STATUSES)
    return f"""<html><body style="font-family:system-ui;margin:24px"><a href="/">&larr; back</a>
    <h2>{l['name']} &middot; {l['phone']}</h2><p>Source: {l['source']} &middot; Budget: {l['budget']} &middot; Wants: {l['preferred_config']}
    &middot; Language: {l['language']}</p><p><b>Consent:</b> {l['consent_text']} ({l['consent_at']})</p>
    <form method="post" action="/lead/{lead_id}/status"><select name="status">{opts}</select><button>Update</button></form>
    <form method="post" action="/lead/{lead_id}/call"><button>Call now with AI agent</button></form>
    <pre>{l['notes']}</pre><h3>History</h3><ul>{log}</ul></body></html>"""


@app.post("/lead/{lead_id}/status", dependencies=[Depends(admin)])
def set_status(lead_id: int, status: str = Form(...)):
    if status not in db.STATUSES:
        raise HTTPException(400)
    if status == "do_not_contact":
        db.add_optout(db.get_lead(lead_id)["phone"], "marked by sales team")
    else:
        db.update_lead(lead_id, status=status)
    return RedirectResponse(f"/lead/{lead_id}", 303)


@app.post("/lead/{lead_id}/call", dependencies=[Depends(admin)])
def call_now(lead_id: int):
    lead = db.get_lead(lead_id)
    ok, why = compliance.can_contact(lead)
    if not ok:
        raise HTTPException(409, f"Cannot call: {why}")
    sid = telephony.place_call(lead)
    db.log(lead_id, "call", "out", f"manual call placed {sid}")
    db.update_lead(lead_id, attempts=lead["attempts"] + 1, last_contact_at=db.now())
    return RedirectResponse(f"/lead/{lead_id}", 303)
