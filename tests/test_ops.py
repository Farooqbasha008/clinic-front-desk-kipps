from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import db, mock_kipps

TOKEN = {"X-Clinic-Token": "test-token"}
PHONE = "+91 90000 00201"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "ops.db"))
    monkeypatch.setenv("CLINIC_TOKEN", "test-token")
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("KIPPS_MODE", "mock")
    monkeypatch.setenv("DESK_PHONE", "919000000999")
    monkeypatch.setenv("CLINIC_NAME", "Test Clinic")
    mock_kipps.reset()
    from app.main import app
    yield TestClient(app)
    mock_kipps.reset()


def book_one(client):
    enquiry = client.post("/kipps/enquiry", headers=TOKEN, json={
        "phone": PHONE, "name": "Karthik", "message": "naalaiku slot iruka",
        "reason": "fever", "intent": "appointment"}).json()
    booking = client.post("/kipps/book", headers=TOKEN, json={"phone": PHONE, "slot": "1"}).json()
    return enquiry, booking


def test_dashboard_needs_the_token(client):
    assert client.get("/dashboard").status_code == 401
    assert client.get("/dashboard?token=wrong").status_code == 401
    assert client.get("/dashboard?token=test-token").status_code == 200


def test_dashboard_shows_the_enquiry_and_the_booked_slot(client):
    book_one(client)
    page = client.get("/dashboard?token=test-token").text
    assert "Karthik" in page
    assert "Booked:" in page
    assert "MOCK" in page


def test_followup_run_sends_once(client):
    book_one(client)
    first = client.post("/followup/run?token=test-token").json()
    assert len(first["appointment_reminders"]) == 1
    assert first["desk_sent"] is True
    assert "Tomorrow" in first["desk_summary"]

    second = client.post("/followup/run?token=test-token").json()
    assert second["appointment_reminders"] == []

    templates = [m["template_name"] for m in mock_kipps.messages()]
    assert templates.count("clinic_appt_reminder") == 1
    assert templates.count("clinic_desk_summary") == 1


def test_quiet_enquiry_gets_a_nudge(client):
    conn = db.get_db()
    record = db.upsert_enquiry(conn, "919000000202", name="Meena", stage="Qualified", reason="fever")
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    conn.execute("UPDATE enquiries SET created_at = ? WHERE id = ?", (yesterday, record["id"]))
    conn.commit()

    result = client.post("/followup/run?token=test-token").json()
    assert len(result["enquiry_nudges"]) == 1
    assert any(m["template_name"] == "clinic_followup_24h" for m in mock_kipps.messages())


def test_mock_reset_clears_the_log(client):
    book_one(client)
    assert client.post("/mock/reset?token=test-token").json()["ok"] is True
    conn = db.get_db()
    assert conn.execute("SELECT COUNT(*) AS n FROM enquiries").fetchone()["n"] == 0
    assert mock_kipps.contacts() == {}
