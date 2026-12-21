"""The ops side: the morning dashboard and the follow-up sender.

Both read the same SQLite log that /events reads, and both go through
kipps_client, so they run unchanged on the mock. Nothing here changes an
existing endpoint: the router is added in main.py and the paths are new.

FOLLOW UP is the third automated step: a reminder before the visit, a nudge to
someone who asked and then went quiet, and one line to the front desk. It is
idempotent, so a cron that fires twice sends once.
"""

import json
import os
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from app import db, kipps_client

router = APIRouter()

IST = ZoneInfo("Asia/Kolkata")

TEMPLATE_REMINDER = "clinic_appt_reminder"
TEMPLATE_NUDGE = "clinic_followup_24h"
TEMPLATE_DESK = "clinic_desk_summary"

BOOKED_STAGES = ("Booked", "Confirmed", "Rescheduled")
OPEN_STAGES = ("Qualified", "New")


# ---------- small helpers ----------

def _check_token(token: Optional[str]) -> None:
    """Same secret as /events: CLINIC_TOKEN."""
    expected = os.getenv("CLINIC_TOKEN", "")
    if not expected or token != expected:
        raise HTTPException(status_code=401, detail="bad token")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ist_day_start_utc(now: Optional[datetime] = None) -> str:
    """Midnight in Chennai, as a UTC ISO string, because db timestamps are UTC."""
    now = now or _now()
    local = now.astimezone(IST)
    start = datetime(local.year, local.month, local.day, tzinfo=IST)
    return start.astimezone(timezone.utc).isoformat(timespec="seconds")


def _ist_date(now: Optional[datetime] = None) -> str:
    return (now or _now()).astimezone(IST).date().isoformat()


def _pretty(iso: Optional[str]) -> str:
    """UTC ISO from the database -> '21 Dec, 3:06 PM' in Chennai time."""
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).astimezone(IST).strftime("%d %b, %I:%M %p").replace(" 0", " ")
    except ValueError:
        return iso


def _slot_label(slot_at: str) -> str:
    try:
        return datetime.fromisoformat(slot_at).astimezone(IST).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
    except ValueError:
        return slot_at


def _rows(conn, sql: str, params=()) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _clinic_name() -> str:
    return os.getenv("CLINIC_NAME", "Clinic Front Desk")


def _masked(phone: Optional[str]) -> str:
    return "…" + (phone or "")[-4:] if phone else ""


# ---------- follow-ups ----------

def _reminder_due(slot_at: str, now: datetime) -> bool:
    """DEMO_MODE=1 sends as soon as a slot is booked, so a demo needs no waiting.

    Otherwise the reminder is due 24 hours before the visit, the same rule
    main.reminder_times writes into the contact's reminder_at field.
    """
    try:
        slot = datetime.fromisoformat(slot_at)
    except (TypeError, ValueError):
        return False
    if slot <= now:
        return False
    if os.getenv("DEMO_MODE", "0") == "1":
        return True
    return slot - timedelta(hours=24) <= now


def _already_sent(conn, key: str) -> bool:
    """Idempotency without a new table: every send logs a followup_sent event with its key."""
    for event in db.recent_events(conn, limit=500):
        if event.get("kind") != "followup_sent":
            continue
        try:
            payload = json.loads(event.get("payload_json") or "{}")
        except ValueError:
            continue
        if payload.get("key") == key:
            return True
    return False


def run_followups(conn, now: Optional[datetime] = None) -> dict:
    now = now or _now()
    today = _ist_date(now)
    reminders: list[dict] = []
    nudges: list[dict] = []

    # 1. A reminder for every booked visit whose time has come.
    for appointment in _rows(conn, "SELECT * FROM appointments WHERE status = 'booked' ORDER BY slot_at"):
        if not _reminder_due(appointment["slot_at"], now):
            continue
        patient = _rows(conn, "SELECT * FROM enquiries WHERE id = ?", (appointment["enquiry_id"],))
        if not patient:
            continue
        patient = patient[0]
        key = f"reminder:{appointment['id']}"
        if _already_sent(conn, key):
            continue
        label = _slot_label(appointment["slot_at"])
        ok, data = kipps_client.send_template(patient["phone"], TEMPLATE_REMINDER,
                                              [_clinic_name(), label])
        db.log_event(conn, patient["id"], "followup_sent", {
            "key": key, "kind": "appointment_reminder", "to": patient["phone"],
            "template": TEMPLATE_REMINDER, "slot": appointment["slot_at"],
            "ok": ok, "error": None if ok else str(data)[:300],
        })
        if ok:
            kipps_client.upsert_contact(patient["phone"], tags=["followup-sent"],
                                        custom_fields={"stage": patient.get("stage") or ""})
        reminders.append({"enquiry_id": patient["id"], "to": _masked(patient["phone"]),
                          "slot": label, "ok": ok})

    # 2. A nudge to anyone who asked before today and never booked.
    for patient in _rows(conn, "SELECT * FROM enquiries WHERE created_at < ?", (_ist_day_start_utc(now),)):
        if patient.get("stage") not in OPEN_STAGES:
            continue
        booked = _rows(conn, "SELECT 1 FROM appointments WHERE enquiry_id = ? AND status = 'booked' "
                             "AND slot_at > ?", (patient["id"], now.isoformat(timespec="seconds")))
        if booked:
            continue
        key = f"nudge:{patient['id']}:{today}"
        if _already_sent(conn, key):
            continue
        who = patient.get("patient_name") or patient.get("name") or "there"
        ok, data = kipps_client.send_template(patient["phone"], TEMPLATE_NUDGE,
                                              [who, _clinic_name()])
        db.log_event(conn, patient["id"], "followup_sent", {
            "key": key, "kind": "enquiry_nudge", "to": patient["phone"],
            "template": TEMPLATE_NUDGE, "ok": ok, "error": None if ok else str(data)[:300],
        })
        if ok:
            kipps_client.upsert_contact(patient["phone"], tags=["followup-sent"],
                                        custom_fields={"stage": patient.get("stage") or ""})
        nudges.append({"enquiry_id": patient["id"], "to": _masked(patient["phone"]), "ok": ok})

    # 3. One line for the front desk.
    summary = desk_summary(conn, now)
    desk_phone = os.getenv("DESK_PHONE", "").strip()
    desk_sent = False
    if desk_phone:
        key = f"desk:{today}"
        if not _already_sent(conn, key):
            ok, _data = kipps_client.send_template(desk_phone, TEMPLATE_DESK, [summary])
            db.log_event(conn, None, "followup_sent", {
                "key": key, "kind": "desk_summary", "to": desk_phone,
                "template": TEMPLATE_DESK, "ok": ok, "summary": summary,
            })
            desk_sent = ok

    return {
        "ok": True,
        "mode": "mock" if kipps_client_mode() == "mock" else "live",
        "date": today,
        "appointment_reminders": reminders,
        "enquiry_nudges": nudges,
        "desk_summary": summary,
        "desk_sent": desk_sent,
        "desk_phone_set": bool(desk_phone),
    }


def desk_summary(conn, now: Optional[datetime] = None) -> str:
    """The one line the front desk reads before opening."""
    now = now or _now()
    tomorrow = (now.astimezone(IST).date() + timedelta(days=1)).isoformat()
    visits = []
    for appointment in _rows(conn, "SELECT * FROM appointments WHERE status = 'booked' "
                                   "AND slot_at LIKE ? ORDER BY slot_at", (f"{tomorrow}%",)):
        patient = _rows(conn, "SELECT * FROM enquiries WHERE id = ?", (appointment["enquiry_id"],))
        if not patient:
            continue
        who = patient[0].get("patient_name") or patient[0].get("name") or "Patient"
        visits.append(f"{who} {_slot_label(appointment['slot_at']).split(', ')[-1]}")
    open_count = len([p for p in _rows(conn, "SELECT stage FROM enquiries")
                      if p.get("stage") in OPEN_STAGES])
    word = "appointment" if len(visits) == 1 else "appointments"
    line = f"Tomorrow ({datetime.fromisoformat(tomorrow).strftime('%d %b')}): {len(visits)} {word}"
    if visits:
        line += " - " + ", ".join(visits)
    line += f". {open_count} open {'enquiry' if open_count == 1 else 'enquiries'} waiting."
    return line


def kipps_client_mode() -> str:
    from app import mock_kipps
    return "mock" if mock_kipps.enabled() else "live"


# ---------- routes ----------

@router.post("/followup/run")
def followup_run(token: str = ""):
    """Cron target. Safe to call twice: each send is keyed and logged."""
    _check_token(token)
    return run_followups(db.get_db())


@router.post("/mock/reset")
def mock_reset(token: str = ""):
    """Clear the in-memory mock Kipps and the local log, so a demo can be re-recorded."""
    _check_token(token)
    from app import mock_kipps
    if not mock_kipps.enabled():
        raise HTTPException(status_code=404, detail="not available in live mode")
    mock_kipps.reset()
    conn = db.get_db()
    for table in ("events", "handoffs", "appointments", "enquiries"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    return {"ok": True, "mode": "mock"}


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(token: str = ""):
    """Today's enquiries, their stage, the booked slot and the follow-ups that went out."""
    _check_token(token)
    conn = db.get_db()
    now = _now()
    today_start = _ist_day_start_utc(now)

    todays = _rows(conn, "SELECT * FROM enquiries WHERE created_at >= ? ORDER BY created_at DESC",
                   (today_start,))
    earlier = _rows(conn, "SELECT * FROM enquiries WHERE created_at < ? ORDER BY created_at DESC LIMIT 10",
                    (today_start,))
    for patient in todays + earlier:
        appointment = db.latest_appointment(conn, patient["id"])
        patient["booked"] = _slot_label(appointment["slot_at"]) if appointment else ""
        patient["doctor"] = (appointment or {}).get("doctor") or patient.get("doctor") or ""
        patient["when"] = _pretty(patient.get("created_at"))
        patient["who"] = (patient.get("patient_name") or patient.get("name")
                          or "…" + (patient.get("phone") or "")[-4:] or "Unknown")
        patient["phone_masked"] = ("" if patient["who"].startswith("…")
                                   else _masked(patient.get("phone")))

    handoffs = _rows(conn, "SELECT * FROM handoffs ORDER BY rowid DESC LIMIT 10")
    for handoff in handoffs:
        handoff["when"] = _pretty(handoff.get("created_at"))

    followups = _rows(conn, "SELECT * FROM events WHERE kind = 'followup_sent' ORDER BY id DESC LIMIT 10")
    for event in followups:
        try:
            event["payload"] = json.loads(event.get("payload_json") or "{}")
        except ValueError:
            event["payload"] = {}
        if event["payload"].get("slot"):
            event["payload"]["slot"] = _slot_label(event["payload"]["slot"])
        event["when"] = _pretty(event.get("created_at"))

    sent_today = [e for e in followups if (e.get("created_at") or "") >= today_start]
    counts = {
        "today": len(todays),
        "booked": len([p for p in todays if p.get("stage") in BOOKED_STAGES]),
        "escalated": len([p for p in todays if p.get("stage") == "Escalated"]),
        "followups": len(sent_today),
    }

    def badge(stage):
        slug = (stage or "new").lower().replace(" ", "-")
        return f'<span class="badge {escape(slug)}">{escape(stage or "New")}</span>'

    cards = "".join(
        f"""<li class="card stage-{escape((p.get('stage') or 'new').lower())}">
              <div class="top"><b>{escape(p['who'])}</b>{badge(p.get('stage'))}</div>
              <p class="reason">{escape(p.get('reason') or '—')}</p>
              <p class="meta">{escape(p['phone_masked'])} · {escape(p['when'])}
                 {(' · ' + escape(p.get('language'))) if p.get('language') else ''}
                 {(' · ' + escape(p['doctor'])) if p.get('doctor') else ''}</p>
              {f'<p class="slot">Booked: <b>{escape(p["booked"])}</b></p>' if p['booked'] else ''}
            </li>"""
        for p in todays
    ) or '<p class="empty">No enquiries yet today.</p>'

    earlier_rows = "".join(
        f"""<li><span class="when">{escape(p['when'])}</span> {badge(p.get('stage'))}
              <p>{escape(p['who'])} · {escape(p['phone_masked'])} · {escape(p.get('reason') or '—')}
              {(' · booked ' + escape(p['booked'])) if p['booked'] else ''}</p></li>"""
        for p in earlier
    )

    handoff_rows = "".join(
        f"""<li><span class="badge escalated">{escape(h.get('kind') or 'handoff')}</span>
              <span class="when">{escape(h['when'])}</span>
              <p>{escape(h.get('reason') or '—')}{(' · ' + escape(h.get('summary'))) if h.get('summary') else ''}</p></li>"""
        for h in handoffs
    ) or '<p class="empty">Nothing escalated.</p>'

    followup_rows = "".join(
        f"""<li><span class="badge followup">{escape(e['payload'].get('kind', 'follow-up').replace('_', ' '))}</span>
              <span class="when">{escape(e['when'])} → {escape(_masked(e['payload'].get('to')))}</span>
              <p>{escape(e['payload'].get('slot') or e['payload'].get('summary')
                         or e['payload'].get('template') or '')}
                 {' · failed' if e['payload'].get('ok') is False else ''}</p></li>"""
        for e in followups
    ) or '<p class="empty">No follow-ups sent yet.</p>'

    mode = kipps_client_mode()
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(_clinic_name())} — front desk</title>
<style>
 :root {{ --ink:#14212b; --muted:#5c6b78; --line:#e2e8ee; --bg:#f6f8fa; --card:#fff;
          --teal:#0f766e; --red:#b91c1c; --green:#15803d; }}
 * {{ box-sizing: border-box; }}
 body {{ margin:0 auto; padding:16px 14px 40px; max-width:720px; background:var(--bg); color:var(--ink);
        font:16px/1.45 -apple-system,"Segoe UI",Roboto,"Noto Sans Tamil",sans-serif; }}
 header {{ display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-bottom:18px; }}
 h1 {{ font-size:1.25rem; margin:0; }} h2 {{ font-size:1rem; margin:26px 0 10px; }}
 .sub {{ margin:4px 0 0; color:var(--muted); font-size:.85rem; }}
 .mode {{ font-size:.7rem; font-weight:700; letter-spacing:.08em; padding:5px 9px; border-radius:999px;
          background:#e6f4f1; color:var(--teal); }}
 .mode.live {{ background:#fff4e5; color:#b45309; }}
 .stats {{ display:grid; grid-template-columns:repeat(2,1fr); gap:10px; }}
 @media (min-width:560px) {{ .stats {{ grid-template-columns:repeat(4,1fr); }} }}
 .stat {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px 14px; }}
 .stat b {{ display:block; font-size:1.5rem; line-height:1.1; }}
 .stat span {{ color:var(--muted); font-size:.78rem; }}
 ul {{ list-style:none; margin:0; padding:0; display:grid; gap:10px; }}
 .card {{ background:var(--card); border:1px solid var(--line); border-left:4px solid var(--teal);
          border-radius:12px; padding:12px 14px; }}
 .card.stage-escalated {{ border-left-color:var(--red); background:#fff6f6; }}
 .card.stage-booked,.card.stage-confirmed,.card.stage-rescheduled {{ border-left-color:var(--green); }}
 .top {{ display:flex; justify-content:space-between; align-items:center; gap:8px; }}
 .reason {{ margin:6px 0 4px; }} .meta {{ margin:0; color:var(--muted); font-size:.8rem; }}
 .slot {{ margin:8px 0 0; font-size:.9rem; }} .slot b {{ color:var(--green); }}
 .badge {{ font-size:.7rem; font-weight:700; text-transform:uppercase; letter-spacing:.04em;
           padding:4px 8px; border-radius:999px; background:#eef2f6; color:var(--muted); }}
 .badge.qualified {{ background:#e6f4f1; color:var(--teal); }}
 .badge.booked,.badge.confirmed,.badge.rescheduled,.badge.followup {{ background:#e8f6ec; color:var(--green); }}
 .badge.escalated {{ background:#fdeaea; color:var(--red); }}
 .list li {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 12px; }}
 .list p {{ margin:6px 0 0; font-size:.88rem; }}
 .when {{ color:var(--muted); font-size:.78rem; margin-left:8px; }}
 .empty {{ color:var(--muted); font-size:.88rem; margin:0; }}
 footer {{ margin-top:34px; color:var(--muted); font-size:.75rem; }}
 a {{ color:var(--teal); }}
</style></head><body>
<header>
  <div><h1>{escape(_clinic_name())}</h1>
    <p class="sub">WhatsApp front desk · {escape(now.astimezone(IST).strftime('%d %b %Y, %I:%M %p'))}</p></div>
  <span class="mode {mode}">{mode.upper()}</span>
</header>
<section class="stats">
  <div class="stat"><b>{counts['today']}</b><span>enquiries today</span></div>
  <div class="stat"><b>{counts['booked']}</b><span>booked</span></div>
  <div class="stat"><b>{counts['escalated']}</b><span>sent to a human</span></div>
  <div class="stat"><b>{counts['followups']}</b><span>follow-ups today</span></div>
</section>
<section><h2>Today's enquiries</h2><ul class="cards">{cards}</ul></section>
<section><h2>Escalated to a human</h2><ul class="list">{handoff_rows}</ul></section>
<section><h2>Follow-ups that went out</h2><ul class="list">{followup_rows}</ul></section>
{f'<section><h2>Earlier</h2><ul class="list">{earlier_rows}</ul></section>' if earlier_rows else ''}
<footer>Times in Chennai time. Demo data only: every patient here is synthetic.
· <a href="/events?token={escape(token)}">decision log</a></footer>
</body></html>"""
