# Clinic Front Desk on WhatsApp

A WhatsApp receptionist for a (synthetic) two-doctor clinic in Chennai, built on Kipps.AI for the Kipps.AI Agentic AI Hackathon, Season 2 (Customer Support track).

The WhatsApp conversation runs on a Kipps WhatsApp AI Agent (the prompt, FAQ and function specs are in [`agent/`](agent/)). This repository is the server behind that agent: it keeps the record of every enquiry, books and changes appointments, logs escalations, sends the follow-ups, and serves one page the clinic owner opens in the morning.

![The front desk dashboard on a phone](docs/dashboard.png)

## The three automated steps

| Step | What happens | Where you see it |
| --- | --- | --- |
| **SAVE** | A patient messages the clinic. The agent collects a name, what the visit is for and a preferred day, then calls `POST /kipps/enquiry`. An enquiry row is written locally and the patient becomes a Kipps contact with tags (`clinic-enquiry`, `appointment-requested`) and custom fields (`reason`, `preferred_slot`, `doctor`, `stage`, `enquiry_id`, `language`, `patient_name`, `relation`). | Dashboard, Kipps Contacts |
| **ACT** | The agent offers three real slots and calls `POST /kipps/book`; `POST /kipps/appointment` confirms, reschedules or cancels. The appointment is written, the contact's `stage` moves to `Booked`, `Confirmed`, `Rescheduled` or `Cancelled`, and the reply goes back with a `say_in` instruction so the agent answers in the patient's own language (Tamil script, Tanglish or English). Anything medical, any complaint or any request for a person goes to `POST /kipps/handoff` instead. A server-side red-flag check in `app/safety.py` stops the agent before it can give advice, whatever the model thought. | Dashboard, Kipps manual reply mode |
| **FOLLOW UP** | `POST /followup/run` runs on a schedule. It sends a reminder before every booked visit, a nudge to anyone who asked and then went quiet, and one summary line to the front desk. Each send is keyed, so a cron that fires twice sends once. | Dashboard, `followup_sent` events |

## Run it on the mock (no Kipps account, no keys, no WhatsApp number)

`KIPPS_MODE=mock` puts a deterministic in-memory Kipps behind the existing client in `app/kipps_client.py` (see `app/mock_kipps.py`): contacts are kept in memory, template sends are recorded instead of delivered, and nothing leaves the machine. It exists so the whole flow can be run, tested and recorded without the live number, the Meta display-name approval or error 131037.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

export KIPPS_MODE=mock CLINIC_TOKEN=dev-token DEMO_MODE=1 DB_PATH=clinic.db DESK_PHONE=919000000999
uvicorn app.main:app --port 8000
```

In a second terminal:

```bash
export KIPPS_MODE=mock CLINIC_TOKEN=dev-token
python3 scripts/demo_mock.py
```

That runs three patients through the same endpoints the Kipps agent calls: a booking, an emergency hand-off, and a question. Then the follow-up step, and it prints two URLs:

- `http://127.0.0.1:8000/dashboard?token=dev-token` is the morning page: today's enquiries, their stage, the booked slot, the escalations and the follow-ups that went out.
- `http://127.0.0.1:8000/events?token=dev-token` is the raw decision log.

`POST /mock/reset?token=...` clears both the log and the mock contacts, so a demo can be recorded again from scratch.

Run the tests:

```bash
pytest -q     # 39 tests, all on the mock, on a temporary database
```

## Run it against the live Kipps account

Set the environment:

```bash
KIPPS_MODE=live          # default; omit it entirely and it is live
KIPPS_API_KEY=...        # Kipps dashboard -> Developers
KIPPS_BASE_URL=https://backend.kipps.ai
KIPPS_AUTH_PREFIX=Api-Key   # Kipps' docs do not state the format; /health/setup probes it
CLINIC_TOKEN=...         # long random string; the agent sends it as X-Clinic-Token
KIPPS_AGENT_UUID=...     # the agent's UUID, used when sending a template
KIPPS_WHATSAPP_NUMBER=91...
DESK_PHONE=91...         # where the morning summary goes; leave empty to skip it
CLINIC_NAME=...
DB_PATH=clinic.db
```

In Kipps, create the tags `clinic-enquiry`, `appointment-requested`, `booked`, `escalated` and `followup-sent`, the custom fields listed above, and three templates: `clinic_appt_reminder` (`{{1}}` clinic, `{{2}}` slot), `clinic_followup_24h` (`{{1}}` name, `{{2}}` clinic) and `clinic_desk_summary` (`{{1}}` the line). Then add the API functions described in [`agent/functions.md`](agent/functions.md) and paste [`agent/instructions.md`](agent/instructions.md) into the agent.

`GET /health/setup` reports whether the secrets are set and whether Kipps accepts the key, without revealing either.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | liveness |
| `GET` | `/health/setup` | which secrets are set, and which auth header format Kipps accepts |
| `POST` | `/kipps/enquiry` | the agent's first call for a patient message; returns slots and a reply |
| `POST` | `/kipps/book` | book a slot |
| `POST` | `/kipps/appointment` | confirm, reschedule or cancel |
| `POST` | `/kipps/handoff` | log an escalation (emergency or routine) |
| `GET` | `/dashboard?token=` | the morning page |
| `POST` | `/followup/run?token=` | the follow-up sends; idempotent |
| `GET` | `/events?token=` | the raw decision log |
| `POST` | `/mock/reset?token=` | mock mode only: clear the log and the mock contacts |

All `/kipps/*` calls need the `X-Clinic-Token` header. The dashboard, the follow-up runner and the log use the same secret as `?token=`.

## Deploy

The server runs on Vercel (free Hobby plan) as a single Python function, so there is no server to fall asleep. Vercel detects the FastAPI app in `app/main.py`; `vercel.json` pins the `bom1` (Mumbai) region, close to Kipps and to the clinic. Set the environment variables above in the Vercel project. On Vercel the SQLite log lives in `/tmp` and is lost on redeploys, which is why the server rebuilds a patient's record from Kipps Contacts when it has not seen them before.

## What is mocked, and what is not

- **Mocked:** the Kipps Contacts API and WhatsApp delivery, only when `KIPPS_MODE=mock`. The live client is the default and is what the deployed server uses.
- **Not in this repo:** the WhatsApp conversation itself. That is the Kipps agent, defined by the prompt, FAQ and function specs in `agent/`.
- **Patient-facing language:** the server returns facts in English plus a `say_in` instruction; the agent writes the actual message in Tamil, Tanglish or English. Outbound templates are English-first because Kipps' template UI offers English and Hindi.
- **Synthetic data only.** Every patient, number and clinic detail in this repository is made up. No real patient data is stored here, and none should be added.
