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

client = TestClient(main.app)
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
