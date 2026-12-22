from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import kipps_client, main
from app.slots import IST, find_slot, open_slots

TOKEN = {"X-Clinic-Token": "test-token"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("CLINIC_TOKEN", "test-token")
    monkeypatch.setenv("DEMO_MODE", "1")
    calls = []

    def fake_upsert(phone, name=None, tags=None, custom_fields=None):
        calls.append({"phone": phone, "tags": tags, "fields": custom_fields})
        return True, {"id": "contact-1"}

    monkeypatch.setattr(kipps_client, "upsert_contact", fake_upsert)
    kipps_contacts = {}
    monkeypatch.setattr(kipps_client, "find_contact",
                        lambda phone, **kw: (True, kipps_contacts.get(phone[-10:])))
    test_client = TestClient(main.app)
    test_client.kipps_contacts = kipps_contacts
    test_client.kipps_calls = calls
    return test_client


def test_setup_check_reveals_no_secrets(client, monkeypatch):
    monkeypatch.setenv("CLINIC_TOKEN", "a" * 40)
    monkeypatch.setenv("KIPPS_API_KEY", "secret-key-value")
    monkeypatch.setattr(kipps_client, "probe_auth",
                        lambda: {"Api-Key": 401, "Bearer": 200, "Token": 401, "(none)": 401})
    monkeypatch.setenv("KIPPS_AUTH_PREFIX", "Bearer")
    data = client.get("/health/setup").json()
    assert data["clinic_token_set"] and data["kipps_api_key_set"] and data["kipps_accepts_key"]
    assert data["auth_format_in_use"] == "Bearer"
    assert "secret-key-value" not in str(data)


def test_wrong_token_is_refused(client):
    r = client.post("/kipps/enquiry", json={"phone": "9876543210"}, headers={"X-Clinic-Token": "x"})
    assert r.status_code == 401


def test_enquiry_offers_slots_and_tags_contact(client):
    r = client.post("/kipps/enquiry", headers=TOKEN, json={
        "phone": "+91 98765 43210", "name": "Priya", "reason": "fever", "intent": "appointment"})
    data = r.json()
    assert data["stage"] == "Qualified"
    assert len(data["slots"]) == 3
    assert data["returning_patient"] is False
    sync = client.kipps_calls[-1]
    assert sync["phone"] == "919876543210"
    assert "appointment-requested" in sync["tags"]
    assert sync["fields"]["reason"] == "fever"


def test_returning_patient_is_recognised(client):
    client.post("/kipps/enquiry", headers=TOKEN, json={"phone": "9876543210", "name": "Priya"})
    data = client.post("/kipps/enquiry", headers=TOKEN, json={"phone": "9876543210"}).json()
    assert data["returning_patient"] is True
    assert data["known_name"] == "Priya"


def test_book_sets_stage_reminder_and_prep_notes(client):
    client.post("/kipps/enquiry", headers=TOKEN, json={
        "phone": "9876543210", "name": "Priya", "reason": "fasting blood sugar test"})
    data = client.post("/kipps/book", headers=TOKEN, json={"phone": "9876543210", "slot": "2"}).json()
    assert data["ok"] and data["stage"] == "Booked"
    assert "11:30" in data["slot"]
    assert "do not eat" in data["reply"]
    fields = client.kipps_calls[-1]["fields"]
    assert fields["stage"] == "Booked" and fields["reminder_in_minutes"] >= 1
    assert "booked" in client.kipps_calls[-1]["tags"]


def test_unknown_slot_offers_the_list_again(client):
    data = client.post("/kipps/book", headers=TOKEN, json={"phone": "9876543210", "slot": "9"}).json()
    assert data["ok"] is False and len(data["slots"]) == 3


def test_reschedule_then_cancel(client):
    client.post("/kipps/book", headers=TOKEN, json={"phone": "9876543210", "slot": "1"})
    asked = client.post("/kipps/appointment", headers=TOKEN,
                        json={"phone": "9876543210", "action": "reschedule"}).json()
    assert "Which new slot" in asked["reply"]
    moved = client.post("/kipps/appointment", headers=TOKEN,
                        json={"phone": "9876543210", "action": "reschedule", "slot": "3"}).json()
    assert moved["stage"] == "Rescheduled" and "Dr Nandini" in moved["slot"]
    cancelled = client.post("/kipps/appointment", headers=TOKEN,
                            json={"phone": "9876543210", "action": "cancel"}).json()
    assert cancelled["stage"] == "Cancelled"


def test_slow_kipps_never_delays_the_reply(client, monkeypatch):
    import time

    monkeypatch.setattr(main, "SYNC_BUDGET_SECONDS", 0.2)
    monkeypatch.setattr(kipps_client, "upsert_contact",
                        lambda *a, **k: (time.sleep(1), (True, {}))[1])
    started = time.monotonic()
    data = client.post("/kipps/handoff", headers=TOKEN,
                       json={"phone": "9876543210", "kind": "routine"}).json()
    assert time.monotonic() - started < 0.8
    assert data["stage"] == "Escalated"
    assert "kipps_timeout" in client.get("/events?token=test-token").text


def test_server_catches_an_emergency_the_model_missed(client):
    data = client.post("/kipps/enquiry", headers=TOKEN, json={
        "phone": "9876543210", "message": "romba nenju vali, moochu vaanga mudiyala",
        "intent": "appointment"}).json()
    assert data["safety"] == "emergency"
    assert "EMERGENCY" in data["next_step"] and "108" in data["send_exactly"]
    assert "slots" not in data


def test_phone_found_under_another_name_and_missing_phone_is_asked(client):
    data = client.post("/kipps/enquiry", headers=TOKEN,
                       json={"customer_phone": "+91 98765 43210", "reason": "fever"}).json()
    assert data["ok"] and data["safety"] == "none"
    missing = client.post("/kipps/book", headers=TOKEN, json={"slot": "1"}).json()
    assert missing["need_phone"] is True
    page = client.get("/events?token=test-token").text
    assert "inbound" in page and "phone_found" in page


def test_handoff_without_phone_still_succeeds(client):
    data = client.post("/kipps/handoff", headers=TOKEN, json={"kind": "emergency"}).json()
    assert data["stage"] == "Escalated"


def test_handoff_marks_escalated(client):
    data = client.post("/kipps/handoff", headers=TOKEN, json={
        "phone": "9876543210", "kind": "emergency", "reason": "chest pain"}).json()
    assert data["stage"] == "Escalated"
    assert "escalated" in client.kipps_calls[-1]["tags"]


def test_events_page_needs_token_and_hides_phone(client):
    client.post("/kipps/handoff", headers=TOKEN, json={"phone": "9876543210", "kind": "routine"})
    assert client.get("/events?token=wrong").status_code == 401
    page = client.get("/events?token=test-token").text
    assert "handoff_routine" in page
    assert "…3210" in page and "9876543210" not in page


def test_slot_choice_two_never_matches_the_date():
    saturday = datetime(2026, 12, 19, 9, 0, tzinfo=IST)  # next open day: Mon 21 Dec
    slots = open_slots(saturday)
    assert slots[0]["label"].startswith("Mon 21 Dec")
    assert find_slot("2", saturday)["id"] == "2"
    assert find_slot("6:00 pm", saturday)["doctor"] == "Dr Nandini"


PHONE = "9710347055"


def book_slot_3(client):
    client.post("/kipps/enquiry", headers=TOKEN, json={"phone": PHONE, "message": "naalaiku slot iruka?"})
    return client.post("/kipps/book", headers=TOKEN, json={"phone": PHONE, "slot": "3"}).json()


def test_booking_survives_a_redeploy_via_kipps(client, tmp_path, monkeypatch):
    book_slot_3(client)
    fields = client.kipps_calls[-1]["fields"]
    assert len(fields["appointment_at"]) == 10 and len(fields["reminder_at"]) == 10  # Date fields: YYYY-MM-DD
    assert fields["appointment_slot"].endswith("6:00 PM")
    # a new Vercel instance: empty /tmp database, Kipps still has the contact
    monkeypatch.setenv("DB_PATH", str(tmp_path / "fresh.db"))
    client.kipps_contacts[PHONE] = {"id": "c1", "first_name": "Farooq",
                                    "custom_fields": {**fields, "language": "tanglish"}}
    data = client.post("/kipps/appointment", headers=TOKEN,
                       json={"phone": PHONE, "action": "reschedule"}).json()
    assert data["ok"] and len(data["slots"]) == 2 and "next_step" in data
    assert "Tanglish" in data["say_in"]
    moved = client.post("/kipps/appointment", headers=TOKEN,
                        json={"phone": PHONE, "action": "reschedule", "slot": "1"}).json()
    assert moved["ok"] and moved["stage"] == "Rescheduled"


def test_no_booking_offers_real_slots(client):
    data = client.post("/kipps/appointment", headers=TOKEN,
                       json={"phone": PHONE, "action": "reschedule"}).json()
    assert data["ok"] is False and data["no_booking"] and len(data["slots"]) == 3


def test_cancel_after_reschedule_leaves_no_booking(client):
    book_slot_3(client)
    client.post("/kipps/appointment", headers=TOKEN, json={"phone": PHONE, "action": "reschedule", "slot": "1"})
    client.post("/kipps/appointment", headers=TOKEN, json={"phone": PHONE, "action": "cancel"})
    data = client.post("/kipps/appointment", headers=TOKEN, json={"phone": PHONE, "action": "confirm"}).json()
    assert data.get("no_booking")


def test_tanglish_is_not_stored_as_tamil_script(client):
    data = client.post("/kipps/enquiry", headers=TOKEN,
                       json={"phone": PHONE, "message": "Nalaiku doctor a paaka slot irukka?",
                             "language": "ta"}).json()
    assert data["language"] == "tanglish"
    assert client.kipps_calls[-1]["fields"]["language"] == "tanglish"
    # a short reply keeps the language; the booking reply says so
    booked = client.post("/kipps/book", headers=TOKEN, json={"phone": PHONE, "slot": "3"}).json()
    assert "Tanglish" in booked["say_in"]


def test_picking_a_slot_with_clinic_book_moves_an_existing_booking(client):
    book_slot_3(client)
    options = client.post("/kipps/appointment", headers=TOKEN,
                          json={"phone": PHONE, "action": "reschedule"}).json()
    assert [s["id"] for s in options["slots"]] == ["1", "2"]  # current 6 PM slot not offered
    assert "clinic_book" in options["next_step"]
    moved = client.post("/kipps/book", headers=TOKEN, json={"phone": PHONE, "slot": "1"}).json()
    assert moved["ok"] and moved["stage"] == "Rescheduled" and moved["reply"].startswith("Moved to")
    assert client.kipps_calls[-1]["fields"]["stage"] == "Rescheduled"


def test_emergency_handoff_returns_the_message_in_the_patients_language(client):
    data = client.post("/kipps/handoff", headers=TOKEN,
                       json={"phone": PHONE, "kind": "emergency",
                             "reason": "Amma ku nenju vali, romba kashtama irukku"}).json()
    assert data["kind"] == "emergency" and "108" in data["send_exactly"]
    assert data["send_exactly"].startswith("Idhu avasaramaa") and "assign_to_human_agent" in data["next_step"]


def test_routine_handoff_with_red_flag_words_becomes_emergency(client):
    data = client.post("/kipps/handoff", headers=TOKEN,
                       json={"phone": PHONE, "kind": "routine", "reason": "my father has chest pain"}).json()
    assert data["kind"] == "emergency" and "108" in data["send_exactly"]


def test_enquiry_emergency_gives_exact_text_and_order(client):
    data = client.post("/kipps/enquiry", headers=TOKEN,
                       json={"phone": PHONE, "message": "nenju vali romba irukku"}).json()
    assert data["safety"] == "emergency" and "108" in data["send_exactly"]
    assert data["next_step"].index("clinic_handoff_log") < data["next_step"].index("send_exactly")


def test_followup_is_three_hours_after_the_visit(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    assert main.followup_minutes("2026-12-24T10:00:00+05:30", "2026-12-23T10:00:00+05:30") == 27 * 60
    monkeypatch.setenv("DEMO_MODE", "1")
    assert main.followup_minutes("2026-12-24T10:00:00+05:30", "2026-12-23T10:00:00+05:30") == 5


def test_a_past_visit_is_not_an_upcoming_booking(client):
    from app import db
    client.post("/kipps/enquiry", headers=TOKEN, json={"phone": PHONE, "message": "naalaiku slot iruka?"})
    conn = db.get_db()
    record = db.get_enquiry(conn, "91" + PHONE)
    db.add_appointment(conn, record["id"], "2020-01-01T10:00:00+05:30", "Dr Rao")
    data = client.post("/kipps/appointment", headers=TOKEN, json={"phone": PHONE, "action": "confirm"}).json()
    assert data.get("no_booking")
    booked = client.post("/kipps/book", headers=TOKEN, json={"phone": PHONE, "slot": "1"}).json()
    assert booked["stage"] == "Booked"  # a new booking, not a "move" of the old one


def test_an_emergency_does_not_erase_a_booking(client, tmp_path, monkeypatch):
    book_slot_3(client)
    fields = dict(client.kipps_calls[-1]["fields"])
    fields["stage"] = "Escalated"  # the emergency came after the booking
    monkeypatch.setenv("DB_PATH", str(tmp_path / "fresh2.db"))
    client.kipps_contacts[PHONE] = {"id": "c1", "first_name": "Farooq", "custom_fields": fields}
    data = client.post("/kipps/appointment", headers=TOKEN, json={"phone": PHONE, "action": "reschedule"}).json()
    assert data["ok"] and not data.get("no_booking") and len(data["slots"]) == 2


def test_a_hanging_kipps_never_blocks_the_reply(client, monkeypatch):
    import time
    seen = {}

    def slow_find(phone, timeout=None, retry=True):
        seen.update(timeout=timeout, retry=retry)
        return False, "network error: ReadTimeout"

    monkeypatch.setattr(kipps_client, "find_contact", slow_find)
    started = time.monotonic()
    data = client.post("/kipps/appointment", headers=TOKEN, json={"phone": PHONE, "action": "reschedule"}).json()
    assert data.get("no_booking") and time.monotonic() - started < 2
    assert seen == {"timeout": main.RESTORE_TIMEOUT_SECONDS, "retry": False}
