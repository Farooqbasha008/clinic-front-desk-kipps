"""Manual check of the Kipps client against the real API.

Usage: python -m scripts.try_contact 9876543210
Creates or updates one contact, then prints what Kipps returned.
"""

import json
import sys

from dotenv import load_dotenv

from app import kipps_client

load_dotenv()

phone = sys.argv[1] if len(sys.argv) > 1 else ""
if not phone:
    sys.exit("Give a phone number, e.g. python -m scripts.try_contact 9876543210")

ok, data = kipps_client.upsert_contact(
    phone,
    name="Test Patient",
    tags=["clinic-enquiry"],
    custom_fields={"reason": "client test", "stage": "New"},
)
print("ok:", ok)
print(json.dumps(data, indent=2, ensure_ascii=False)[:2000])
