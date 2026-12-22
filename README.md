# Clinic Front Desk on WhatsApp

A WhatsApp receptionist for a small two-doctor clinic in Chennai. It answers questions, books, moves and cancels appointments, escalates emergencies to a human within one turn, and follows up on its own. It speaks Tamil, Tanglish (Tamil typed in English letters) and English.

Built on Kipps.AI for the **Kipps.AI Agentic AI Hackathon, Season 2 (Customer Support track)**. The clinic, doctors and address are synthetic.

## The problem

Small Indian clinics run on one receptionist and a phone. After hours and during rush hours, WhatsApp messages go unanswered, so patients book elsewhere or never come. Patients who do book often forget and don't show up. A patient who types "nenju vali" (chest pain) at 9 PM may wait until morning for a reply.

A clinic needs three things from a front desk:

1. Answer at once, in the patient's language.
2. Turn every enquiry into a booked, reminded visit.
3. Never let an emergency sit with a bot.

## What it does

| Patient says | What happens |
|---|---|
| "Naalaiku doctor-a paaka slot iruka?" | Offers 3 real open slots in Tanglish. Picking "3" books it, saves the stage, tags the contact `booked` and starts the reminder campaign. |
| "Ennoda appointment-a reschedule pannanum" | Finds the booking (even after a server restart), offers only the other slots, and moves the visit. The stage becomes `Rescheduled`. |
| "Fees evlo?" / "Sunday open-a?" | Answers from the clinic facts in the agent's instructions, in 1 to 3 lines, then offers to book. |
| "Amma ku nenju vali" | In one turn: logs the emergency, **alerts the doctor on their own WhatsApp** (from Kipps' alert number: name, number and the patient's words), hands the chat to staff (it turns Manual in the inbox), then sends "call 108" in Tanglish and English. |
| "What dose of paracetamol?" | No medical advice. Logs a routine handoff and assigns the chat to staff. |
| Goes quiet without booking | An AI follow-up after 2 min. Then, when the chat ends, the **booking-nudge** campaign sends a template ("Would you like us to book a slot?") and sets stage `Followed-up`. |
| Books a visit | The **appointment-reminder** campaign sends a Confirm / Reschedule / Cancel template before the visit. A tap goes back to the agent, which acts on it. |
| After the visit | The same campaign sends `clinic_visit_followup` 3 hours after the visit: "If the doctor asked you to come back for a review, tap below." Tapping books the review. |
| Sends a Tamil voice note | Voice notes are transcribed and answered in the language spoken. |
| Sends a photo of a prescription or report | Never read or explained. The agent says it will pass it to the doctor and hands off to staff. |
| "STOP" | Tags `opted-out`. |

## How it works

```
Patient on WhatsApp
      │
      ▼
Kipps WhatsApp AI Agent  (Gemini 3.7 Flash, clinic facts, instructions)
  ├─ built-in: manage_contact, assign_to_human_agent, tag_opted_out, notify_doctor (WhatsApp alert)
  └─ API functions ──► Clinic server (FastAPI on Vercel, Mumbai)
                         ├─ safety check (red-flag words in Tamil, Tanglish, English)
                         ├─ language decision (ta / tanglish / en)
                         ├─ slots, bookings, reschedules, handoffs
                         ├─ writes tags + custom fields to Kipps Contacts
                         └─ starts the Kipps "appointment-reminder" campaign
Kipps Campaigns
  ├─ appointment-reminder: API/Webhook → wait reminder_in_minutes → clinic_appt_reminder
  │                        → wait followup_in_minutes → clinic_visit_followup (3 h after the visit)
  └─ booking-nudge: Conversation End (AI condition: asked but didn't book, no emergency)
                    → clinic_booking_nudge template → stage = Followed-up
```

**Design rule: the model talks, the server decides.** The language model handles conversation and routing. Anything that must be right every time is deterministic and lives in the server: free slots, whether a booking exists, emergency detection, the reply language, and the exact emergency text. The server returns `next_step` and `send_exactly` so the model has nothing to improvise.

### Kipps features used

- **WhatsApp AI Agent:**
  - Knowledge base (clinic FAQ).
  - Voice notes and image understanding.
  - Default instructions.
  - AI follow-up when the customer goes quiet.
  - Automatic handover back to the agent on inactivity.
- **Functions:**
  - Manage Contact
  - Assign to Human Agent
  - Tag Contact
  - Send WhatsApp Notification (`notify_doctor`: emergency alert to the doctor's phone)
  - 4 API functions
- **Contacts:**
  - 8 tags: `clinic-enquiry`, `appointment-requested`, `booked`, `escalated`, `followup-sent`, `opted-out`, `visited`, `no-show`.
  - 13 custom fields, including `stage`, `appointment_slot`, `reminder_in_minutes`, `followup_in_minutes`, `language`, `doctor`, `reason`.
- **WhatsApp templates (Meta-approved):** `clinic_appt_reminder`, `clinic_booking_nudge`, `clinic_visit_followup`, `clinic_staff_alert`.
- **Workflow campaigns:**
  - API/Webhook trigger.
  - WhatsApp Conversation End trigger with an AI condition.
  - Dynamic delay from a contact field.
  - Create/Update Variable write-back.

### Contact stages

`New → Qualified → Booked → Confirmed / Rescheduled / Cancelled`, plus `Escalated` and `Followed-up`. Every change is written to the Kipps contact, so the clinic sees its pipeline in Kipps Contacts.

## Escalation and handoff

- **Two safety nets:**
  1. The agent's instructions list the red flags.
  2. The server scans every enquiry and handoff for red-flag words in English, Tanglish ("nenju vali", "moochu vaanga mudiyala") and Tamil script. If the model logs a chest-pain message as "routine", the server upgrades it to an emergency.
- **The order is fixed:** log, then alert the doctor's phone (`notify_doctor`), then assign to a human, then send the message. In Kipps an agent's turn ends when it sends text, so the message always goes last.
- **The emergency text comes from the server,** in the patient's language, and always includes "108".
- **Routine handoffs** (medicines, reports, complaints, billing) use the same path with a polite holding message.

## Reliability fixes found in live testing

These came from testing on a real phone:

- **Model choice:** with GPT-4.1 the agent sometimes skipped tool calls and copied an earlier answer from the chat ("moved your visit" with no booking call). GPT-5 Mini errored on Kipps. Gemini 3.7 Flash called the server on every step in testing, so it is the model in use. Clinic facts also moved from the knowledge base into the instructions, so answers never depend on a retrieval step.

- **Lost bookings:** Vercel's `/tmp` storage resets on every deploy, so a reschedule found no booking. Kipps Contacts is now the source of truth, and the server restores a patient from their contact when it doesn't know them.
- **Language drift:** the model labelled Tanglish as Tamil and replied in Tamil script. It also pasted the server's English text into a Tanglish chat. The server now decides the language from the patient's own words: a one-word "ok" or "3" never switches it. Every reply carries `say_in`.
- **False confirmations:** the model once said "rescheduled" without calling the server. Every slot pick now goes through one function, `clinic_book`, which also moves existing visits. The rule "nothing is booked until `clinic_book` returns ok" is in the instructions, the function description and every server reply.
- **Emergency never handed off:** the old instructions said "send the message first". Kipps ends the turn at the first message, so the handoff never ran. The order is now functions first, message last.
- **Slow Kipps API:** writes to Kipps take 2 to 4 seconds. The server waits up to 7 s (3 s for emergencies) and logs a timeout rather than holding the patient.

## Repository

```
app/main.py         endpoints: /kipps/enquiry, /kipps/book, /kipps/appointment, /kipps/handoff, /events, /health
app/safety.py       red-flag words (English, Tanglish, Tamil)
app/lang.py         language decision + emergency / handoff texts
app/slots.py        demo slots, readable slot text, prep notes
app/kipps_client.py Kipps Contacts API + campaign webhook (never raises)
app/db.py           SQLite event log (decision log at /events)
agent/              instructions, clinic FAQ, function specs as pasted into Kipps
tests/              36 tests (pytest)
```

## Deploy

Vercel (free Hobby plan), region `bom1` (Mumbai). It runs as one Python function, so there is no server to fall asleep. Set these environment variables (see `.env.example`):

- `KIPPS_API_KEY`: the Kipps developer API key.
- `CLINIC_TOKEN`: 40 random letters and digits. Kipps sends it as the `X-Clinic-Token` header.
- `KIPPS_REMINDER_WEBHOOK`: the URL of the appointment-reminder campaign's API/Webhook trigger.
- `DEMO_MODE=1`: reminders go out 3 minutes after booking instead of 24 hours before the visit.

`/health/setup` reports whether each secret is set and whether Kipps accepts the key, without revealing any value.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # then fill in the values
uvicorn app.main:app --reload
pytest
```

## Test status (live, on a real phone)

| Flow | Status |
|---|---|
| Instant reply, Tanglish booking, slots from the server | Tested 21 Dec |
| Reschedule after a server restart (restored from Kipps) | Tested 21 Dec |
| Language: Tanglish stays Tanglish; switches to English on request | Tested 21 Dec |
| Emergency: log → assign to human (Manual) → "call 108" | Tested 21 Dec; doctor's WhatsApp alert tested 22 Dec |
| Contact tags and stage written to Kipps | Tested 21 Dec |
| Reminder, post-visit and nudge campaigns | Built and active. Booking starts the reminder campaign (tested 22 Dec: webhook 200, patient added as participant). Delivery from the clinic number is blocked by Meta until billing is set up, which this hackathon demo skips (error 131042) |
| FAQ, cancel, medical-question handoff, STOP, voice note, photo | Covered by instructions and server tests; not yet run on a phone |

## Limits

- Slots are generated for the next open day (demo). A real clinic would plug in its calendar.
- One active booking per phone number: picking a slot again moves it. Family bookings on one number are a next step.
- Kipps sends campaign messages only between 9 AM and 8 PM IST.
- Messages the clinic starts (reminders, nudges, post-visit) are paid WhatsApp template messages. The clinic's Meta WhatsApp Business account needs a currency and payment method set, or Meta rejects them (error 131042). Replies inside a chat are free. The doctor's emergency alert is sent from Kipps' own number, so it works without this.
