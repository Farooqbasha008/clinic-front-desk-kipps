# Clinic Front Desk on WhatsApp

A WhatsApp receptionist for a (synthetic) two-doctor clinic in Chennai, built on Kipps.AI for the Kipps.AI Agentic AI Hackathon, Season 2 (Customer Support track).

Full README coming on Day 5.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in the values
uvicorn app.main:app --reload
```

Open http://localhost:8000/health and you should see `{"ok": true}`.
