"""SQLite log of enquiries, appointments, handoffs and every decision (events).

Kipps Contacts is the main record. This file is a fast local log: the free
Render plan wipes it on restart, so nothing here may be the only copy.
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS enquiries (
    id TEXT PRIMARY KEY,
    phone TEXT UNIQUE NOT NULL,
    name TEXT,
    patient_name TEXT,
    relation TEXT,
    reason TEXT,
    preferred_slot TEXT,
    doctor TEXT,
    language TEXT,
    stage TEXT,
    kipps_contact_id TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS appointments (
    id TEXT PRIMARY KEY,
    enquiry_id TEXT NOT NULL,
    slot_at TEXT NOT NULL,
    doctor TEXT,
    status TEXT NOT NULL,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS handoffs (
    id TEXT PRIMARY KEY,
    enquiry_id TEXT,
    kind TEXT,
    reason TEXT,
    summary TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enquiry_id TEXT,
    kind TEXT NOT NULL,
    payload_json TEXT,
    created_at TEXT
);
"""

ENQUIRY_FIELDS = ["name", "patient_name", "relation", "reason", "preferred_slot",
                  "doctor", "language", "stage", "kipps_contact_id"]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    """Open the database (path from DB_PATH) and make sure the tables exist."""
    default = "/tmp/clinic.db" if os.getenv("VERCEL") else "clinic.db"  # Vercel: only /tmp is writable
    conn = sqlite3.connect(os.getenv("DB_PATH", default), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_enquiry(conn, phone, **fields):
    """One row per phone number. Only non-empty fields overwrite stored values.

    Returns the enquiry as a dict.
    """
    fields = {k: v for k, v in fields.items() if k in ENQUIRY_FIELDS and v not in (None, "")}
    row = conn.execute("SELECT * FROM enquiries WHERE phone = ?", (phone,)).fetchone()
    if row is None:
        enquiry_id = "enq_" + uuid.uuid4().hex[:10]
        cols = ["id", "phone", "created_at", "updated_at"] + list(fields)
        vals = [enquiry_id, phone, now_iso(), now_iso()] + list(fields.values())
        conn.execute(
            f"INSERT INTO enquiries ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            vals,
        )
    elif fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE enquiries SET {sets}, updated_at = ? WHERE phone = ?",
            [*fields.values(), now_iso(), phone],
        )
    conn.commit()
    return get_enquiry(conn, phone)


def get_enquiry(conn, phone):
    row = conn.execute("SELECT * FROM enquiries WHERE phone = ?", (phone,)).fetchone()
    return dict(row) if row else None


def add_appointment(conn, enquiry_id, slot_at, doctor, status="booked"):
    appointment_id = "apt_" + uuid.uuid4().hex[:10]
    conn.execute(
        "INSERT INTO appointments (id, enquiry_id, slot_at, doctor, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (appointment_id, enquiry_id, slot_at, doctor, status, now_iso()),
    )
    conn.commit()
    return appointment_id


def latest_appointment(conn, enquiry_id):
    row = conn.execute(
        "SELECT * FROM appointments WHERE enquiry_id = ? AND status != 'cancelled' "
        "ORDER BY rowid DESC LIMIT 1",
        (enquiry_id,),
    ).fetchone()
    return dict(row) if row else None


def set_appointment_status(conn, appointment_id, status):
    conn.execute("UPDATE appointments SET status = ? WHERE id = ?", (status, appointment_id))
    conn.commit()


def add_handoff(conn, enquiry_id, kind, reason, summary):
    handoff_id = "hnd_" + uuid.uuid4().hex[:10]
    conn.execute(
        "INSERT INTO handoffs (id, enquiry_id, kind, reason, summary, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (handoff_id, enquiry_id, kind, reason, summary, now_iso()),
    )
    conn.commit()
    return handoff_id


def log_event(conn, enquiry_id, kind, payload=None):
    conn.execute(
        "INSERT INTO events (enquiry_id, kind, payload_json, created_at) VALUES (?, ?, ?, ?)",
        (enquiry_id, kind, json.dumps(payload or {}, ensure_ascii=False), now_iso()),
    )
    conn.commit()


def recent_events(conn, limit=200):
    rows = conn.execute(
        "SELECT e.*, q.phone FROM events e LEFT JOIN enquiries q ON q.id = e.enquiry_id "
        "ORDER BY e.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
