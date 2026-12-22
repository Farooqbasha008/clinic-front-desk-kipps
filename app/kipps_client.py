"""Small client for the Kipps.AI Contacts API.

Every function returns (ok, data_or_error) and never raises, so a Kipps
outage can never break a patient's WhatsApp conversation.
"""

import logging
import os
import re

import httpx

log = logging.getLogger("kipps")

TIMEOUT_SECONDS = 8.0  # Kipps often takes 2-4 s and sometimes over 5 s; writes are capped in main.py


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


def _request(method, path, timeout=None, retry=True, **kwargs):
    """One HTTP call with one retry on a 5xx or a network error. Never raises."""
    attempts = (1, 2) if retry else (2,)
    for attempt in attempts:
        try:
            resp = httpx.request(method, _url(path), headers=_headers(),
                                 timeout=timeout or TIMEOUT_SECONDS, **kwargs)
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


def find_contact(phone, timeout=None, retry=True):
    """Return (ok, contact_or_None) for the contact with this phone number."""
    phone = normalize_phone(phone)
    ok, data = _request("GET", "/api/v1/contacts/contacts/", timeout=timeout, retry=retry,
                        params={"search": phone[-10:]})
    if not ok:
        return False, data
    results = data.get("results", []) if isinstance(data, dict) else data
    for contact in results or []:
        if normalize_phone(contact.get("phone_number"))[-10:] == phone[-10:]:
            return True, contact
    return True, None


def upsert_contact(phone, name=None, tags=None, custom_fields=None):
    """Create the contact, or update it without losing its existing tags or fields."""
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


def trigger_campaign(url, payload):
    """POST to a Kipps campaign API/Webhook trigger. Returns (ok, data_or_error); never raises."""
    if not url:
        return False, "no webhook url"
    try:
        resp = httpx.post(url, headers=_headers(), json=payload, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        log.warning("kipps campaign webhook failed: %s", exc)
        return False, f"network error: {exc}"
    log.info("kipps campaign webhook -> %s", resp.status_code)
    if resp.status_code >= 400:
        log.warning("kipps campaign webhook error: %s", resp.text[:300])
        return False, f"HTTP {resp.status_code}: {resp.text[:300]}"
    return True, {}
