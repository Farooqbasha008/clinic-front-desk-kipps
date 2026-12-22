"""Clinic Front Desk backend: the server the Kipps WhatsApp agent calls.

Every /kipps/* endpoint writes to Kipps Contacts before it answers, but waits
at most SYNC_BUDGET_SECONDS. If Kipps is slow, the patient still gets an
answer in time and the log records kipps_timeout. (Writing before answering
matters on Vercel, which may freeze a function once its response is sent.)
"""

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from app import db, kipps_client, lang, safety
from app.kipps_client import normalize_phone
from app.slots import find_slot, open_slots, parse_slot_text, prep_notes, slot_text

load_dotenv()

app = FastAPI(title="Clinic Front Desk backend")
log = logging.getLogger("clinic")


# ---------- shared helpers ----------

def require_token(x_clinic_token: str = Header(default="")):
    """The Kipps agent sends X-Clinic-Token; anything else is refused."""
    expected = os.getenv("CLINIC_TOKEN", "")
    if not expected or x_clinic_token != expected:
        raise HTTPException(status_code=401, detail="bad token")


def sync_contact(enquiry_id, phone, name=None, tags=None, fields=None, then=None):
    """Background job: write tags and custom fields to the Kipps contact, log the result.
    then(): runs only after the contact is saved (e.g. start a reminder campaign that reads its fields)."""
    ok, data = kipps_client.upsert_contact(phone, name=name, tags=tags, custom_fields=fields)
    conn = db.get_db()
    if ok and then:
        db.log_event(conn, enquiry_id, "campaign_triggered", {"ok": then()[0]})
    if ok:
        contact_id = data.get("id") if isinstance(data, dict) else None
        if contact_id:
            db.upsert_enquiry(conn, phone, kipps_contact_id=contact_id)
        db.log_event(conn, enquiry_id, "kipps_synced", {"tags": tags, "fields": fields})
    else:
        log.warning("kipps sync failed: %s", str(data)[:300])
        db.log_event(conn, enquiry_id, "kipps_error", {"error": data})


SYNC_BUDGET_SECONDS = 7.0
RESTORE_TIMEOUT_SECONDS = 3.0


def sync_now(enquiry_id, phone, name=None, tags=None, fields=None, budget=None, then=None):
    """Run sync_contact, but never hold the patient's reply for more than the budget."""
    worker = threading.Thread(target=sync_contact, args=(enquiry_id, phone, name, tags, fields, then),
                              daemon=True)
    worker.start()
    worker.join(budget or SYNC_BUDGET_SECONDS)
    if worker.is_alive():
        db.log_event(db.get_db(), enquiry_id, "kipps_timeout", {"budget_seconds": SYNC_BUDGET_SECONDS})


def reminder_times(slot_iso):
    """When the day-before reminder should go out, as an ISO time and as minutes from now."""
    slot_at = datetime.fromisoformat(slot_iso)
    now = datetime.now(timezone.utc)
    if os.getenv("DEMO_MODE", "0") == "1":
        remind_at = now + timedelta(minutes=3)
    else:
        remind_at = slot_at - timedelta(hours=24)
    minutes = max(1, int((remind_at - now).total_seconds() // 60))
    return remind_at.astimezone(slot_at.tzinfo).isoformat(timespec="minutes"), minutes


def slot_menu(slots):
    return "\n".join(f"{s['id']}. {s['label']}" for s in slots)


def upcoming(appointment):
    """The appointment if its time hasn't passed yet, else None. A past visit is not a booking."""
    if not appointment or appointment.get("status") in ("cancelled", "replaced"):
        return None
    try:
        if datetime.fromisoformat(appointment["slot_at"]) <= datetime.now(timezone.utc):
            return None
    except (TypeError, ValueError):
        return None
    return appointment


def existing_label(conn, record):
    """The patient's upcoming visit as an ISO time, or None."""
    if not record:
        return None
    current = upcoming(db.latest_appointment(conn, record["id"]))
    return current.get("slot_at") if current else None


# ---------- request bodies ----------

PHONE_ALIASES = ["phone", "phone_number", "customer_phone", "whatsapp_number", "mobile",
                 "contact_phone", "wa_id", "from_number", "recipient_id", "user_phone"]


class PatientRequest(BaseModel):
    """Base for every agent call. Unknown keys are kept, so we can see what Kipps sends."""
    model_config = ConfigDict(extra="allow")
    phone: Optional[str] = None

    def resolved_phone(self):
        for key in PHONE_ALIASES:
            value = getattr(self, key, None) or (self.model_extra or {}).get(key)
            digits = normalize_phone(value)
            if len(digits) >= 11:
                return digits
        return None


class Enquiry(PatientRequest):
    message: Optional[str] = None  # the patient's latest words, for the safety check
    name: Optional[str] = None
    patient_name: Optional[str] = None
    relation: Optional[str] = None
    reason: Optional[str] = None
    preferred_slot: Optional[str] = None
    doctor: Optional[str] = None
    language: Optional[str] = None
    intent: str = "appointment"  # faq | appointment


class Booking(PatientRequest):
    slot: str
    patient_name: Optional[str] = None
    language: Optional[str] = None


BOOKED_STAGES = ("Booked", "Confirmed", "Rescheduled")


def followup_minutes(slot_iso, remind_at_iso):
    """Minutes from the reminder to the post-visit message: 3 hours after the visit (5 min in demo)."""
    if os.getenv("DEMO_MODE", "0") == "1":
        return 5
    after_visit = datetime.fromisoformat(slot_iso) + timedelta(hours=3)
    return max(5, int((after_visit - datetime.fromisoformat(remind_at_iso)).total_seconds() // 60))


def kipps_fields_for(slot, stage):
    """Custom fields for a booking. Date fields get YYYY-MM-DD; the exact time goes in a text field."""
    remind_at, remind_in = reminder_times(slot["iso"])
    return {"stage": stage, "appointment_slot": slot_text(slot), "appointment_at": slot["iso"][:10],
            "reminder_at": remind_at[:10], "reminder_in_minutes": remind_in,
            "followup_in_minutes": followup_minutes(slot["iso"], remind_at),
            "doctor": slot["doctor"]}, remind_at


def restore_from_kipps(conn, phone):
    """The local log lives in /tmp and is lost on every deploy or cold start.
    Kipps Contacts is the source of truth: rebuild this patient's record from it."""
    # A patient's reply must never wait on Kipps: one quick try, then carry on without it.
    ok, contact = kipps_client.find_contact(phone, timeout=RESTORE_TIMEOUT_SECONDS, retry=False)
    if not ok or not contact:
        return db.get_enquiry(conn, phone)
    f = contact.get("custom_fields") or {}
    record = db.upsert_enquiry(
        conn, phone, name=contact.get("first_name"), patient_name=f.get("patient_name"),
        relation=f.get("relation"), reason=f.get("reason"), doctor=f.get("doctor"),
        language=lang.normalize(f.get("language")), stage=f.get("stage"),
        kipps_contact_id=contact.get("id"))
    slot_iso = parse_slot_text(f.get("appointment_slot"))
    # Trust the saved visit time, not the stage: an emergency or a nudge changes the stage
    # (Escalated, Followed-up) but does not cancel the visit.
    if (slot_iso and f.get("stage") != "Cancelled"
            and not upcoming(db.latest_appointment(conn, record["id"]))
            and upcoming({"slot_at": slot_iso, "status": "booked"})):
        db.add_appointment(conn, record["id"], slot_iso, f.get("doctor"))
    db.log_event(conn, record["id"], "restored_from_kipps", {"stage": f.get("stage")})
    return db.get_enquiry(conn, phone)


def patient_record(conn, phone):
    """This patient's record, restoring it from Kipps if this server instance has never seen them."""
    record = db.get_enquiry(conn, phone)
    if record is None or not upcoming(db.latest_appointment(conn, record["id"])):
        record = restore_from_kipps(conn, phone)  # this instance may simply not have seen the booking
    return record


class AppointmentAction(PatientRequest):
    action: str  # confirm | cancel | reschedule
    slot: Optional[str] = None
    language: Optional[str] = None


class Handoff(PatientRequest):
    kind: str = "routine"  # emergency | routine
    reason: Optional[str] = None
    summary: Optional[str] = None


NEED_PHONE = {
    "ok": False,
    "need_phone": True,
    "reply": "Could you share the 10-digit mobile number for this booking?",
}


def inbound(body, endpoint):
    """Log the shape of what Kipps sent (field names only, no values) and find the phone."""
    phone = body.resolved_phone()
    db.log_event(db.get_db(), None, "inbound", {
        "endpoint": endpoint,
        "fields": sorted(k for k, v in body.model_dump().items() if v not in (None, "")),
        "phone_found": bool(phone),
    })
    return phone


# ---------- endpoints ----------

@app.get("/health")
def health():
    return {"ok": True}


@app.get("/health/setup")
def health_setup():
    """Setup check that never reveals a secret: only whether each one is set and works."""
    key_set = bool(os.getenv("KIPPS_API_KEY"))
    statuses = kipps_client.probe_auth() if key_set else {}
    current = os.getenv("KIPPS_AUTH_PREFIX", "Api-Key") or "(none)"
    return {
        "clinic_token_set": len(os.getenv("CLINIC_TOKEN", "")) >= 24,
        "kipps_api_key_set": key_set,
        "kipps_accepts_key": statuses.get(current) == 200,
        "auth_format_in_use": current,
        "kipps_status_by_auth_format": statuses,
        "demo_mode": os.getenv("DEMO_MODE", "0") == "1",
    }


@app.post("/kipps/enquiry", dependencies=[Depends(require_token)])
def enquiry(body: Enquiry):
    phone = inbound(body, "enquiry")
    risk = safety.check(body.message, body.reason)
    if risk["level"] == "emergency":
        conn = db.get_db()
        before = db.get_enquiry(conn, phone) if phone else None
        code = lang.resolve(body.message, body.language, (before or {}).get("language"))
        record = db.upsert_enquiry(conn, phone, stage="Escalated") if phone else None
        db.log_event(conn, record and record["id"], "safety_emergency", risk)
        return {"ok": True, "safety": "emergency", "matched": risk["matched"],
                "send_exactly": lang.emergency_text(code),
                "next_step": "EMERGENCY. Now call clinic_handoff_log with kind=emergency and the patient's "
                             "words as reason, then notify_doctor, then assign_to_human_agent, then send "
                             "send_exactly word for word as your only message. No advice, no questions, no booking."}
    if not phone:
        return NEED_PHONE
    conn = db.get_db()
    before = patient_record(conn, phone)
    returning = before is not None
    reply_lang = lang.resolve(body.message, body.language, (before or {}).get("language"))
    stage = "Qualified" if body.intent == "appointment" else (before or {}).get("stage") or "New"
    record = db.upsert_enquiry(
        conn, phone, name=body.name, patient_name=body.patient_name, relation=body.relation,
        reason=body.reason, preferred_slot=body.preferred_slot, doctor=body.doctor,
        language=reply_lang, stage=stage,
    )
    db.log_event(conn, record["id"], "enquiry",
                 body.model_dump(include={"reason", "intent", "language", "doctor", "relation"}))

    slots = open_slots() if body.intent == "appointment" else []
    reply = ("Here are the next open slots. Reply with the number:\n" + slot_menu(slots)
             if slots else "Noted. How else can I help?")

    tags = ["clinic-enquiry"] + (["appointment-requested"] if body.intent == "appointment" else [])
    # The booking-nudge template says "a visit for {{reason}}": never leave it empty.
    reason = body.reason or (before or {}).get("reason") or (
        "a doctor's consultation" if body.intent == "appointment" else None)
    fields = {k: v for k, v in {
        "reason": reason, "preferred_slot": body.preferred_slot, "doctor": body.doctor,
        "language": reply_lang, "patient_name": body.patient_name,
        "relation": body.relation, "stage": stage, "enquiry_id": record["id"],
    }.items() if v}
    sync_now(record["id"], phone, body.name, tags, fields)

    return {
        "ok": True,
        "safety": "none",
        "enquiry_id": record["id"],
        "returning_patient": returning,
        "known_name": (before or {}).get("name"),
        "stage": stage,
        "slots": [{"id": s["id"], "label": s["label"]} for s in slots],
        "existing_appointment": existing_label(conn, before),
        "next_step": "Nothing is booked yet. When the patient picks a number, you MUST call clinic_book "
                     "with it before saying anything is booked." if slots else None,
        "reply": reply,
        "language": reply_lang,
        "say_in": lang.say_in(reply_lang),
    }


@app.post("/kipps/book", dependencies=[Depends(require_token)])
def book(body: Booking):
    phone = inbound(body, "book")
    if not phone:
        return NEED_PHONE
    body.phone = phone
    conn = db.get_db()
    record = patient_record(conn, phone)
    has_booking = bool(record and existing_label(conn, record))
    # One path for every slot pick: if a visit is already booked, picking a slot moves it.
    return do_booking(body, stage="Rescheduled" if has_booking else "Booked")


def do_booking(body: Booking, stage: str):
    """Book a slot. stage is 'Booked' for a new booking, 'Rescheduled' for a moved one."""
    phone = normalize_phone(body.phone)
    conn = db.get_db()
    before = patient_record(conn, phone)
    reply_lang = lang.resolve(None, body.language, (before or {}).get("language"))
    slot = find_slot(body.slot)
    if slot is None:
        return {"ok": False, "reply": "That slot isn't available. Please pick one of these:\n"
                + slot_menu(open_slots()), "slots": open_slots(), "say_in": lang.say_in(reply_lang)}

    record = db.upsert_enquiry(conn, phone, patient_name=body.patient_name, stage=stage,
                               doctor=slot["doctor"], language=reply_lang)
    old = db.latest_appointment(conn, record["id"])
    if old:
        db.set_appointment_status(conn, old["id"], "replaced")
    appointment_id = db.add_appointment(conn, record["id"], slot["iso"], slot["doctor"])
    fields, remind_at = kipps_fields_for(slot, stage)
    db.log_event(conn, record["id"], stage.lower(), {"slot": slot, "reminder_at": remind_at})
    first_name = record.get("name") or body.patient_name or record.get("patient_name") or "there"

    def start_reminder():
        """Kipps campaign 'appointment-reminder': waits reminder_in_minutes, then sends clinic_appt_reminder."""
        return kipps_client.trigger_campaign(os.getenv("KIPPS_REMINDER_WEBHOOK", ""),
                                             {"phone": phone, "first_name": first_name})

    sync_now(record["id"], phone, None, ["booked"], fields, then=start_reminder)

    who = body.patient_name or record.get("patient_name") or record.get("name") or "you"
    verb = "Moved to" if stage == "Rescheduled" else "Booked"
    reply = (f"{verb}: {slot['label']} for {who}.\n" + "\n".join(prep_notes(record.get("reason")))
             + "\nWe'll send a reminder before the visit.")
    return {"ok": True, "appointment_id": appointment_id, "slot": slot["label"],
            "stage": stage, "reply": reply, "say_in": lang.say_in(reply_lang)}


@app.post("/kipps/appointment", dependencies=[Depends(require_token)])
def manage_appointment(body: AppointmentAction):
    phone = inbound(body, "appointment")
    if not phone:
        return NEED_PHONE
    conn = db.get_db()
    record = patient_record(conn, phone)
    reply_lang = lang.resolve(None, body.language, (record or {}).get("language"))
    say = lang.say_in(reply_lang)
    current = upcoming(db.latest_appointment(conn, record["id"])) if record else None
    if current is None:
        slots = open_slots()
        return {"ok": False, "no_booking": True, "slots": [{"id": s["id"], "label": s["label"]} for s in slots],
                "next_step": "Nothing is booked. Show these slots exactly. When the patient picks one, "
                             "you MUST call clinic_book with that number before saying anything is booked.",
                "reply": "I couldn't find an upcoming booking for this number. These slots are open:\n"
                         + slot_menu(slots), "say_in": say}

    action = body.action.lower().strip()
    if action == "confirm":
        db.upsert_enquiry(conn, phone, stage="Confirmed")
        db.log_event(conn, record["id"], "confirmed", {"appointment_id": current["id"]})
        sync_now(record["id"], phone, None, [], {"stage": "Confirmed"})
        return {"ok": True, "stage": "Confirmed", "say_in": say,
                "reply": "Thank you, your visit is confirmed. See you soon."}

    if action == "cancel":
        db.set_appointment_status(conn, current["id"], "cancelled")
        db.upsert_enquiry(conn, phone, stage="Cancelled")
        db.log_event(conn, record["id"], "cancelled", {"appointment_id": current["id"]})
        sync_now(record["id"], phone, None, [], {"stage": "Cancelled"})
        return {"ok": True, "stage": "Cancelled", "say_in": say,
                "reply": "Your appointment is cancelled. Message us any time to book again."}

    if action == "reschedule":
        if not body.slot:
            slots = [s for s in open_slots() if s["iso"] != current["slot_at"]]
            return {"ok": True, "stage": record.get("stage"), "current": current["slot_at"],
                    "slots": [{"id": s["id"], "label": s["label"]} for s in slots], "say_in": say,
                    "next_step": "Nothing is moved yet. Show these slots exactly. When the patient picks one, "
                                 "you MUST call clinic_book with that number before saying anything is changed.",
                    "reply": "Sure. Which new slot suits you? Reply with the number:\n" + slot_menu(slots)}
        return do_booking(Booking(phone=phone, slot=body.slot, language=reply_lang), stage="Rescheduled")

    return {"ok": False, "say_in": say, "reply": "Do you want to confirm, reschedule or cancel?"}


@app.get("/events", response_class=HTMLResponse)
def events_page(token: str = ""):
    """Every decision the server made, newest first. Phone numbers show only the last 4 digits."""
    if not os.getenv("CLINIC_TOKEN") or token != os.getenv("CLINIC_TOKEN"):
        raise HTTPException(status_code=401, detail="bad token")
    rows = []
    for e in db.recent_events(db.get_db()):
        phone = "…" + (e.get("phone") or "")[-4:] if e.get("phone") else ""
        rows.append(
            f"<tr><td>{escape(e['created_at'][11:19])}</td><td><b>{escape(e['kind'])}</b></td>"
            f"<td>{escape(phone)}</td><td><code>{escape(e['payload_json'] or '')[:300]}</code></td></tr>"
        )
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Clinic Front Desk events</title>
<style>
 body {{ font: 14px system-ui, sans-serif; margin: 12px; color: #222; }}
 table {{ border-collapse: collapse; width: 100%; }}
 td {{ border-bottom: 1px solid #eee; padding: 6px 4px; vertical-align: top; }}
 code {{ font-size: 12px; word-break: break-all; color: #555; }}
</style></head><body>
<h2>Clinic Front Desk: decision log</h2>
<p>Times are UTC. {len(rows)} events, newest first.</p>
<table>{''.join(rows) or '<tr><td>No events yet.</td></tr>'}</table>
</body></html>"""


@app.post("/kipps/handoff", dependencies=[Depends(require_token)])
def handoff(body: Handoff):
    """Log a handoff and return the exact message to send. Fast: an emergency must not wait on Kipps."""
    phone = inbound(body, "handoff")
    conn = db.get_db()
    kind = (body.kind or "routine").strip().lower()
    if safety.check(body.reason, body.summary)["level"] == "emergency":
        kind = "emergency"  # the model called it routine, but the words say otherwise
    before = db.get_enquiry(conn, phone) if phone else None
    code = lang.resolve(body.reason, None, (before or {}).get("language"))
    text = lang.emergency_text(code) if kind == "emergency" else lang.routine_text(code)
    next_step = ("Now call notify_doctor (patient name, phone, their exact words), then assign_to_human_agent, "
                 "then send send_exactly word for word as your only message."
                 if kind == "emergency" else
                 "Now call assign_to_human_agent, then send send_exactly as your message.")
    result = {"ok": True, "stage": "Escalated", "kind": kind, "send_exactly": text, "next_step": next_step}
    if not phone:  # never block an escalation for want of a number
        db.log_event(conn, None, f"handoff_{kind}", {"reason": body.reason, "summary": body.summary})
        return result
    record = db.upsert_enquiry(conn, phone, stage="Escalated")
    db.add_handoff(conn, record["id"], kind, body.reason, body.summary)
    db.log_event(conn, record["id"], f"handoff_{kind}", {"reason": body.reason, "summary": body.summary})
    sync_now(record["id"], phone, None, ["escalated"], {"stage": "Escalated"},
             budget=3.0 if kind == "emergency" else SYNC_BUDGET_SECONDS)
    return result
