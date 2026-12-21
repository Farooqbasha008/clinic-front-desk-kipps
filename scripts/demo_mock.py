#!/usr/bin/env python3
"""Drive the whole flow on the mock Kipps, the way the Kipps agent would.

    KIPPS_MODE=mock CLINIC_TOKEN=dev-token uvicorn app.main:app --port 8000
    KIPPS_MODE=mock CLINIC_TOKEN=dev-token python3 scripts/demo_mock.py

Three patients: a booking, an emergency hand-off, and a question. Then the
follow-up runner, and the dashboard URL. Nothing leaves the machine: the mock
records contacts and template sends in memory.
"""

import os
import sys

import httpx

BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TOKEN = os.getenv("CLINIC_TOKEN", "dev-token")
HEADERS = {"X-Clinic-Token": TOKEN}


def call(method, path, **kwargs):
    response = httpx.request(method, f"{BASE_URL}{path}", headers=HEADERS, timeout=20, **kwargs)
    response.raise_for_status()
    return response.json()


def show(label, data):
    print(f"  {label}: {data}")


def main() -> int:
    try:
        health = httpx.get(f"{BASE_URL}/health", timeout=5).json()
    except httpx.HTTPError:
        print(f"No server at {BASE_URL}. Start it with: uvicorn app.main:app --port 8000")
        return 1
    print(f"server: {BASE_URL} {health}\n")
    try:
        call("POST", f"/mock/reset?token={TOKEN}")
    except httpx.HTTPStatusError as exc:
        print(f"mock/reset refused: {exc.response.text[:200]}")
        print("Run the server with KIPPS_MODE=mock to use this script.")
        return 1

    print("=" * 72)
    print("1. Booking: enquiry in Tanglish, then the patient picks slot 1")
    print("=" * 72)
    enquiry = call("POST", "/kipps/enquiry", json={
        "phone": "+91 90000 00101", "name": "Karthik", "patient_name": "Karthik",
        "message": "naalaiku kaalai slot iruka? kaichal irukku",
        "reason": "fever", "intent": "appointment", "language": "ta",
    })
    print("\n  patient: naalaiku kaalai slot iruka? kaichal irukku")
    print(f"  reply:   {enquiry['reply']}")
    show("stage", enquiry["stage"])
    show("say_in", enquiry.get("say_in"))
    booking = call("POST", "/kipps/book", json={"phone": "+91 90000 00101", "slot": "1"})
    print("\n  patient: 1")
    print(f"  reply:   {booking['reply']}")
    show("stage", booking["stage"])

    print("\n" + "=" * 72)
    print("2. Emergency: the server stops the agent before it can advise")
    print("=" * 72)
    emergency = call("POST", "/kipps/enquiry", json={
        "phone": "+91 90000 00102", "name": "Lakshmi",
        "message": "chest pain aa irukku, avasaram", "language": "tanglish",
    })
    show("safety", emergency.get("safety"))
    show("matched", emergency.get("matched"))
    show("instruction", emergency.get("instruction"))
    call("POST", "/kipps/handoff", json={"phone": "+91 90000 00102", "kind": "emergency",
                                         "reason": "chest pain, avasaram"})

    print("\n" + "=" * 72)
    print("3. A question the agent answers from its own knowledge base")
    print("=" * 72)
    faq = call("POST", "/kipps/enquiry", json={
        "phone": "+91 90000 00103", "name": "Meena",
        "message": "clinic timings enna?", "reason": "timings", "intent": "faq",
    })
    show("stage", faq["stage"])
    show("language", faq.get("language"))

    print("\n" + "=" * 72)
    print("4. FOLLOW UP: the morning sends, no one pressing anything")
    print("=" * 72)
    result = call("POST", f"/followup/run?token={TOKEN}")
    show("reminders", result["appointment_reminders"])
    show("nudges", result["enquiry_nudges"])
    show("desk summary", result["desk_summary"])
    print(f"\n  dashboard: {BASE_URL}/dashboard?token={TOKEN}")
    print(f"  decision log: {BASE_URL}/events?token={TOKEN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
