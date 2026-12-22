"""Demo appointment slots and the patient-facing texts that go with them.

The clinic is synthetic. Slots are generated for the next open day
(Monday to Saturday): two morning slots with Dr Rao and one evening slot
with Dr Nandini, matching the timings in the clinic FAQ.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

SLOT_TIMES = [  # (hour, minute, doctor)
    (10, 0, "Dr Rao"),
    (11, 30, "Dr Rao"),
    (18, 0, "Dr Nandini"),
]

ADDRESS = "12 Example Street, Anna Nagar, Chennai (opposite the park)"


def next_open_day(now=None):
    day = (now or datetime.now(IST)).date() + timedelta(days=1)
    while day.weekday() == 6:  # Sunday: closed
        day += timedelta(days=1)
    return day


def open_slots(now=None):
    """Three slots on the next open day, as dicts with id, label, iso and doctor."""
    day = next_open_day(now)
    slots = []
    for number, (hour, minute, doctor) in enumerate(SLOT_TIMES, start=1):
        at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)
        slots.append({
            "id": str(number),
            "label": f"{at:%a %d %b}, {at:%I:%M %p}".replace(" 0", " ") + f" with {doctor}",
            "iso": at.isoformat(),
            "doctor": doctor,
        })
    return slots


def find_slot(choice, now=None):
    """Match what the patient picked: '1', '2', '3', an ISO time, or words like '11:30'."""
    choice = str(choice or "").strip().lower()
    if not choice:
        return None
    slots = open_slots(now)
    for slot in slots:  # exact matches first, so "2" never matches the "20" in a date
        if choice in (slot["id"], slot["iso"].lower()):
            return slot
    if len(choice) >= 4:
        for slot in slots:
            if choice in slot["label"].lower():
                return slot
    return None


def prep_notes(reason):
    """What the patient should do before the visit, chosen from the reason they gave."""
    reason = (reason or "").lower()
    notes = ["Please bring any previous prescriptions, reports and a list of your current medicines."]
    if any(word in reason for word in ("blood", "sugar", "fasting", "lipid", "cholesterol", "test")):
        notes.insert(0, "For a fasting blood test, do not eat for 10 to 12 hours before. Plain water is fine.")
    notes.append(f"Address: {ADDRESS}.")
    return notes


def slot_text(slot):
    """Readable time for templates and the Kipps contact, e.g. 'Tue 22 Dec, 6:00 PM'."""
    at = datetime.fromisoformat(slot["iso"])
    return f"{at:%a %d %b}, {at:%I:%M %p}".replace(" 0", " ")


def parse_slot_text(text, now=None):
    """Back from 'Tue 22 Dec, 6:00 PM' (or an ISO time) to an ISO time in IST, or None."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).isoformat()
    except ValueError:
        pass
    now = now or datetime.now(IST)
    try:
        parsed = datetime.strptime(f"{text} {now.year}", "%a %d %b, %I:%M %p %Y")
    except ValueError:
        try:
            parsed = datetime.strptime(f"{text.split(',', 1)[1].strip()} {text.split(',')[0][4:]} {now.year}",
                                       "%I:%M %p %d %b %Y")
        except (ValueError, IndexError):
            return None
    at = parsed.replace(tzinfo=IST)
    if (now - at).days > 180:  # 'Tue 05 Jan' read in December means next year
        at = at.replace(year=now.year + 1)
    return at.isoformat()
