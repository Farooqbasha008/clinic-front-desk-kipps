from app import db


def make_conn(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    return db.get_db()


def test_insert_enquiry(tmp_path, monkeypatch):
    conn = make_conn(tmp_path, monkeypatch)
    enquiry = db.upsert_enquiry(conn, "919876543210", name="Priya", reason="fever")
    assert enquiry["id"].startswith("enq_")
    assert enquiry["name"] == "Priya"


def test_same_phone_twice_gives_one_row(tmp_path, monkeypatch):
    conn = make_conn(tmp_path, monkeypatch)
    first = db.upsert_enquiry(conn, "919876543210", name="Priya")
    second = db.upsert_enquiry(conn, "919876543210", reason="cough", name="")
    count = conn.execute("SELECT COUNT(*) FROM enquiries").fetchone()[0]
    assert count == 1
    assert second["id"] == first["id"]
    assert second["name"] == "Priya"  # an empty value never wipes a stored one
    assert second["reason"] == "cough"


def test_insert_appointment(tmp_path, monkeypatch):
    conn = make_conn(tmp_path, monkeypatch)
    enquiry = db.upsert_enquiry(conn, "919876543210", name="Priya")
    appointment_id = db.add_appointment(conn, enquiry["id"], "2026-12-20T10:00:00+05:30", "Dr Rao")
    latest = db.latest_appointment(conn, enquiry["id"])
    assert latest["id"] == appointment_id
    assert latest["status"] == "booked"
