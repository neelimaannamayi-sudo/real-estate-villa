import os
import tempfile

os.environ["DB_PATH"] = tempfile.mktemp(suffix=".db")
os.environ["DRY_RUN"] = "true"
os.environ["DISABLE_SCHEDULER"] = "true"
os.environ["ADMIN_PASSWORD"] = "pw"
os.environ["CALL_WINDOW_START"] = "0"
os.environ["CALL_WINDOW_END"] = "24"

from fastapi.testclient import TestClient  # noqa: E402

from app import agent, db, followup, main  # noqa: E402

client = TestClient(main.server)
client.__enter__()


def fake_respond(project, lead, transcript, channel="voice"):
    last = transcript[-1]["content"] if transcript else ""
    if "Saturday" in last:
        return {**agent.FALLBACK, "reply": "Booked for Saturday 11 AM. See you!", "lead_status": "visit_booked",
                "site_visit_at": "2026-12-05T11:00:00", "end_conversation": True, "summary": "Visit Sat 11am",
                "budget": "3 Cr", "preferred_config": "4 BHK"}
    return {**agent.FALLBACK, "reply": "Hello! I'm Priya, an AI assistant. Is now a good time?", "end_conversation": False,
            "lead_status": "contacted", "summary": ""}


agent.respond = fake_respond


def test_website_lead_requires_consent():
    r = client.post("/leads/website", data={"name": "A", "phone": "9876500000"})
    assert r.status_code == 400
    r = client.post("/leads/website", data={"name": "Ravi Kumar", "phone": "98765 43210", "consent": "on"})
    assert r.status_code == 200
    lead = db.get_lead(r.json()["lead_id"])
    assert lead["phone"] == "+919876543210" and lead["consent_at"]


def test_call_flow_books_visit():
    lead = db.list_leads()[0]
    r = client.post(f"/voice/answer?lead_id={lead['id']}", data={"CallSid": "CA1"})
    assert "<Gather" in r.text and "Priya" in r.text
    r = client.post(f"/voice/turn?lead_id={lead['id']}", data={"CallSid": "CA1", "SpeechResult": "Saturday 11 works"})
    assert "<Hangup/>" in r.text
    lead = db.get_lead(lead["id"])
    assert lead["status"] == "visit_booked" and lead["budget"] == "3 Cr"


def test_optout_on_call_stops_followups():
    lid = db.upsert_lead(name="B", phone="9000000001", source="website", consent_text="x", consent_source="website_form")
    client.post(f"/voice/answer?lead_id={lid}", data={"CallSid": "CA2"})
    client.post(f"/voice/turn?lead_id={lid}", data={"CallSid": "CA2", "SpeechResult": "please don't call me again"})
    assert db.get_lead(lid)["status"] == "do_not_contact"
    assert followup.run_one(db.get_lead(lid), {}) == "opted out"


def test_followup_cadence_and_whatsapp_stop():
    lid = db.upsert_lead(name="C", phone="9000000002", source="99acres", consent_text="x", consent_source="portal_enquiry")
    project = __import__("app.settings", fromlist=["x"]).load_project()
    assert followup.run_one(db.get_lead(lid), project) == "call"
    lead = db.get_lead(lid)
    assert lead["attempts"] == 1 and lead["next_followup_at"]
    client.post("/messages/inbound", data={"From": "whatsapp:+919000000002", "Body": "STOP"})
    assert db.get_lead(lid)["status"] == "do_not_contact"


def test_portal_csv_and_dashboard():
    csv = "Customer Name,Mobile Number,Budget\nDeepa,9111111111,2.5 Cr\n,,\n"
    r = client.post("/leads/portal-csv", data={"portal": "magicbricks"}, files={"file": ("l.csv", csv)}, auth=("a", "pw"))
    assert r.json() == {"imported": 1}
    assert "Deepa" in client.get("/", auth=("a", "pw")).text
    assert client.get("/").status_code == 401


def test_enquiry_form_triggers_instant_call():
    r = client.post("/leads/website", data={"name": "Instant", "phone": "9222222222", "consent": "on"})
    lead = db.get_lead(r.json()["lead_id"])
    assert lead["attempts"] == 1 and lead["status"] == "contacted"
    assert any("call placed" in i["content"] for i in db.interactions(lead["id"]))


def test_after_hours_enquiry_is_queued_for_next_window(monkeypatch):
    from datetime import datetime
    from app import compliance, settings
    monkeypatch.setattr(settings, "CALL_WINDOW_START", 10)
    monkeypatch.setattr(settings, "CALL_WINDOW_END", 20)
    late = datetime(2026, 12, 1, 22, 30, tzinfo=compliance.IST)
    monkeypatch.setattr(compliance, "within_call_window", lambda when=None: False)
    assert compliance.next_call_window_start(late).isoformat() == "2026-12-02T04:30:00+00:00"  # 10:00 IST next day
    r = client.post("/leads/website", data={"name": "Late", "phone": "9333333333", "consent": "on"})
    lead = db.get_lead(r.json()["lead_id"])
    assert lead["attempts"] == 0 and lead["next_followup_at"]


def test_inbound_customer_care_call_and_transfer(monkeypatch):
    seen = {}

    def inbound_respond(project, lead, transcript, channel="voice"):
        seen["direction"] = lead.get("direction")
        if transcript and "manager" in transcript[-1]["content"]:
            return {**agent.FALLBACK, "reply": "Connecting you to our sales manager.", "transfer_to_human": True,
                    "end_conversation": True, "lead_status": "interested", "summary": "wants manager"}
        return {**agent.FALLBACK, "reply": "Thank you for calling! How can I help?", "end_conversation": False}

    monkeypatch.setattr(agent, "respond", inbound_respond)
    monkeypatch.setattr(main.settings, "load_project",
                        lambda: {"sales_contact": {"name": "Ravi", "phone": "+919999999999"}, "project_name": "P",
                                 "builder_name": "B", "location": "L", "brochure_url": "u", "site_visit": {"address": "a"}})
    r = client.post("/voice/inbound", data={"CallSid": "CI1", "From": "+919444444444"})
    assert "Thank you for calling" in r.text and "<Gather" in r.text and seen["direction"] == "inbound"
    lead = [l for l in db.list_leads() if l["phone"] == "+919444444444"][0]
    assert lead["source"] == "inbound_call"
    r = client.post(f"/voice/turn?lead_id={lead['id']}", data={"CallSid": "CI1", "SpeechResult": "let me talk to the manager"})
    assert "<Dial" in r.text and "+919999999999" in r.text and seen["direction"] == "inbound"
