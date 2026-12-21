# Clinic Front Desk on WhatsApp

A WhatsApp receptionist for a (synthetic) two-doctor clinic in Chennai, built on Kipps.AI for the Kipps.AI Agentic AI Hackathon, Season 2 (Customer Support track).

Full README coming on Day 5.

## Deploy

The server runs on Vercel (free Hobby plan) as a single Python function, so there is no server to fall asleep. Vercel detects the FastAPI app in `app/main.py`. Set two environment variables in the Vercel project: `KIPPS_API_KEY` and `CLINIC_TOKEN` (see `.env.example`).

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # then fill in the values
uvicorn app.main:app --reload
pytest
```

Open http://localhost:8000/health and you should see `{"ok": true}`.
