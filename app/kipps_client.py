"""Small client for the Kipps.AI Contacts API.

Every function returns (ok, data_or_error) and never raises, so a Kipps
outage can never break a patient's WhatsApp conversation.
"""

import logging
import os
import re

import httpx

log = logging.getLogger("kipps")

TIMEOUT_SECONDS = 5.0  # Kipps often takes 2-4 s; the whole sync is capped in main.py


def normalize_phone(raw):
    """'+91 98765-43210', '09876543210' or '9876543210' -> '919876543210'."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = "91" + digits
    return digits


AUTH_PREFIXES = ["Api-Key", "Bearer", "Token", ""]  # what may go before the key


def _headers(prefix=None):
    """Authorization header. KIPPS_AUTH_PREFIX picks the format; Kipps' docs don't state it."""
    if prefix is None:
        prefix = os.getenv("KIPPS_AUTH_PREFIX", "Api-Key")
    key = os.getenv("KIPPS_API_KEY", "")
    return {"Authorization": f"{prefix} {key}".strip()}


def probe_auth():
    """For the setup page: Kipps' HTTP status for each header format. Never returns the key."""
    from app import mock_kipps
    if mock_kipps.enabled():
        return mock_kipps.probe_auth()
    results = {}
    for prefix in AUTH_PREFIXES:
        try:
            resp = httpx.get(_url("/api/v1/contacts/contacts/"), headers=_headers(prefix),
                             params={"search": "0"}, timeout=TIMEOUT_SECONDS)
            results[prefix or "(none)"] = resp.status_code
        except httpx.HTTPError as exc:
            results[prefix or "(none)"] = f"network error: {type(exc).__name__}"
    return results


def _url(path):
    return os.getenv("KIPPS_BASE_URL", "https://backend.kipps.ai").rstrip("/") + path


def _request(method, path, **kwargs):
    """One HTTP call with one retry on a 5xx or a network error. Never raises."""
    for attempt in (1, 2):
        try:
            resp = httpx.request(method, _url(path), headers=_headers(),
                                 timeout=TIMEOUT_SECONDS, **kwargs)
        except httpx.HTTPError as exc:
            log.warning("kipps %s %s attempt %s failed: %s", method, path, attempt, exc)
            if attempt == 2:
                return False, f"network error: {exc}"
            continue
        log.info("kipps %s %s -> %s", method, path, resp.status_code)
        if resp.status_code >= 500 and attempt == 1:
            continue
        if resp.status_code >= 400:
            return False, f"HTTP {resp.status_code}: {resp.text[:300]}"
        try:
            return True, resp.json()
        except ValueError:
            return True, {}
    return False, "unreachable"


def find_contact(phone):
    """Return (ok, contact_or_None) for the contact with this phone number."""
    from app import mock_kipps
    if mock_kipps.enabled():
        return mock_kipps.find_contact(normalize_phone(phone))
    phone = normalize_phone(phone)
    ok, data = _request("GET", "/api/v1/contacts/contacts/", params={"search": phone[-10:]})
    if not ok:
        return False, data
    results = data.get("results", []) if isinstance(data, dict) else data
    for contact in results or []:
        if normalize_phone(contact.get("phone_number"))[-10:] == phone[-10:]:
            return True, contact
    return True, None


def upsert_contact(phone, name=None, tags=None, custom_fields=None):
    """Create the contact, or update it without losing its existing tags or fields."""
    from app import mock_kipps
    if mock_kipps.enabled():
        return mock_kipps.upsert_contact(normalize_phone(phone), name=name, tags=tags,
                                         custom_fields=custom_fields)
    phone = normalize_phone(phone)
    ok, existing = find_contact(phone)
    if not ok:
        return False, existing

    body = {"phone_number": phone}
    if name:
        body["first_name"] = name

    if existing is None:
        body["tags"] = list(dict.fromkeys(tags or []))
        body["custom_fields"] = custom_fields or {}
        body["source"] = "WHATSAPP"
        return _request("POST", "/api/v1/contacts/contacts/", json=body)

    old_tags = [t.get("name") if isinstance(t, dict) else t for t in existing.get("tags") or []]
    body["tags"] = list(dict.fromkeys([*old_tags, *(tags or [])]))
    body["custom_fields"] = {**(existing.get("custom_fields") or {}), **(custom_fields or {})}
    if not name and existing.get("first_name"):
        body["first_name"] = existing["first_name"]
    return _request("PATCH", f"/api/v1/contacts/contacts/{existing['id']}/", json=body)


def send_template(to, template_name, parameters=None):
    """Send an approved WhatsApp template. Returns (ok, message_or_error).

    The follow-up step needs a way to reach a patient outside the 24-hour window;
    free-form replies are only allowed inside it. Template text lives in Kipps,
    so the language of the patient-facing words is Kipps' job, not this server's.
    """
    from app import mock_kipps
    if mock_kipps.enabled():
        return mock_kipps.send_template(normalize_phone(to), template_name, parameters)

    body = {"to": normalize_phone(to), "template_name": template_name, "parameters": parameters or []}
    agent_uuid = os.getenv("KIPPS_AGENT_UUID", "").strip()
    whatsapp_number = os.getenv("KIPPS_WHATSAPP_NUMBER", "").strip()
    if agent_uuid:
        body["agent_uuid"] = agent_uuid
    if whatsapp_number:
        body["whatsapp_number"] = whatsapp_number
    return _request("POST", "/integrations/whatsapp-agent/send-template/", json=body)
