import hashlib
import hmac
import json
import os
import time

from tests.test_flow import client  # shares the app + temp DB set up there
from app import db, elevenlabs, followup, settings


def test_outbound_uses_elevenlabs_when_enabled(monkeypatch, capsys):
    monkeypatch.setenv("VOICE_PROVIDER", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_LANGUAGES", "English,Hindi")
    lid = db.upsert_lead(name="Suresh", phone="9666666666", source="website", consent_text="x", consent_source="website_form")
    assert followup.run_one(db.get_lead(lid), settings.load_project()) == "call"
    out = capsys.readouterr().out
    assert "ElevenLabs would call +919666666666" in out and '"call_direction": "outbound"' in out
    # Telugu lead not in ELEVENLABS_LANGUAGES -> falls back to built-in Twilio + Claude path
    lid2 = db.upsert_lead(name="T", phone="9666666667", source="website", consent_text="x", consent_source="website_form",
                          language="Telugu")
    followup.run_one(db.get_lead(lid2), settings.load_project())
    assert "would call +919666666667 -> " in capsys.readouterr().out


def test_initiation_webhook_requires_secret_and_creates_lead(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_INITIATION_SECRET", "s3")
    assert client.post("/elevenlabs/initiation", json={"caller_id": "+919777777777"}).status_code == 401
    r = client.post("/elevenlabs/initiation", json={"caller_id": "+919777777777", "agent_id": "a"},
                    headers={"X-Webhook-Secret": "s3"})
    body = r.json()
    assert body["type"] == "conversation_initiation_client_data"
    assert body["dynamic_variables"]["call_direction"] == "inbound"
    assert body["dynamic_variables"]["opening_line"].startswith("Thank you for calling")


def _signed(payload: dict, secret: str):
    raw = json.dumps(payload).encode()
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {"ElevenLabs-Signature": f"t={ts},v0={sig}", "content-type": "application/json"}


def test_post_call_updates_crm(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_WEBHOOK_SECRET", "whsec")
    lid = db.upsert_lead(name="Kavya", phone="9888888888", source="website", consent_text="x", consent_source="website_form")
    payload = {"type": "post_call_transcription", "data": {
        "conversation_initiation_client_data": {"dynamic_variables": {"lead_id": str(lid)}},
        "transcript": [{"role": "agent", "message": "Hello Kavya"}, {"role": "user", "message": "Saturday 11 is fine"}],
        "analysis": {"transcript_summary": "Booked visit", "data_collection_results": {
            "lead_status": {"value": "visit_booked"}, "site_visit_at": {"value": "2026-12-05T11:00"},
            "budget": {"value": "3 Cr"}, "language": {"value": "telugu"}, "send_brochure": {"value": False}}}}}
    raw, headers = _signed(payload, "wrong")
    assert client.post("/elevenlabs/post-call", content=raw, headers=headers).status_code == 401
    raw, headers = _signed(payload, "whsec")
    assert client.post("/elevenlabs/post-call", content=raw, headers=headers).json()["ok"]
    lead = db.get_lead(lid)
    assert lead["status"] == "visit_booked" and lead["site_visit_at"] == "2026-12-05T11:00"
    assert lead["budget"] == "3 Cr" and lead["language"] == "Telugu" and lead["next_followup_at"]
    assert any("Saturday 11" in i["content"] for i in db.interactions(lid))


def test_post_call_opt_out(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_WEBHOOK_SECRET", "whsec")
    lid = db.upsert_lead(name="N", phone="9888888889", source="website", consent_text="x", consent_source="website_form")
    payload = {"type": "post_call_transcription", "data": {
        "conversation_initiation_client_data": {"dynamic_variables": {"lead_id": str(lid)}},
        "analysis": {"data_collection_results": {"lead_status": {"value": "do_not_contact"}}}}}
    raw, headers = _signed(payload, "whsec")
    client.post("/elevenlabs/post-call", content=raw, headers=headers)
    assert db.is_opted_out("+919888888889")
