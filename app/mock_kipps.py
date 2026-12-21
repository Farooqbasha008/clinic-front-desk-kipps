"""Deterministic stand-in for the Kipps Contacts API.

Set KIPPS_MODE=mock and the whole server runs with no Kipps account, no API key
and no WhatsApp number: contacts are kept in memory and template sends are
recorded instead of delivered. Same return shapes as app/kipps_client.py
(`(ok, data_or_error)`), so nothing above this layer needs to know.

Nothing here is persistent, and nothing here is real patient data: the demo
script uses made-up numbers. Restart the process (or POST /mock/reset) to clear.
"""

import hashlib
import os
from typing import Any, Optional

_CONTACTS: dict[str, dict] = {}
_MESSAGES: list[dict] = []


def enabled() -> bool:
    """Mock only when KIPPS_MODE=mock. Anything else, including unset, is live."""
    return os.getenv("KIPPS_MODE", "live").strip().lower() == "mock"


def reset() -> None:
    _CONTACTS.clear()
    _MESSAGES.clear()


def contacts() -> dict[str, dict]:
    return {phone: dict(contact) for phone, contact in _CONTACTS.items()}


def messages() -> list[dict]:
    return [dict(message) for message in _MESSAGES]


def _contact_id(phone: str) -> str:
    return "mock_" + hashlib.sha1(phone.encode()).hexdigest()[:10]


def probe_auth() -> dict:
    """The setup page asks whether Kipps accepts the key. In mock mode there is no Kipps."""
    return {"mock": 200}


def find_contact(phone: str) -> tuple[bool, Optional[dict]]:
    contact = _CONTACTS.get(phone)
    return True, dict(contact) if contact else None


def upsert_contact(phone: str, name: Optional[str] = None, tags: Optional[list] = None,
                   custom_fields: Optional[dict[str, Any]] = None) -> tuple[bool, dict]:
    """Create or update, keeping existing tags and fields the way the live client does."""
    existing = _CONTACTS.get(phone, {})
    old_tags = [t.get("name") if isinstance(t, dict) else t for t in existing.get("tags") or []]
    merged_tags = list(dict.fromkeys([*old_tags, *(tags or [])]))
    contact = {
        "id": existing.get("id") or _contact_id(phone),
        "phone_number": phone,
        "first_name": name or existing.get("first_name"),
        "tags": [{"name": tag} for tag in merged_tags],
        "custom_fields": {**(existing.get("custom_fields") or {}), **(custom_fields or {})},
        "source": "WHATSAPP",
    }
    _CONTACTS[phone] = contact
    return True, dict(contact)


def send_template(to: str, template_name: str, parameters: Optional[list] = None) -> tuple[bool, dict]:
    message = {
        "id": f"mock_msg_{len(_MESSAGES) + 1:04d}",
        "to": to,
        "template_name": template_name,
        "parameters": parameters or [],
        "status": "delivered",
    }
    _MESSAGES.append(message)
    return True, dict(message)
