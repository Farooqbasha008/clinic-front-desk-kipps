from datetime import datetime

from app.slots import IST, open_slots, parse_slot_text, slot_text


def test_slot_text_round_trip():
    now = datetime(2026, 12, 21, 15, 0, tzinfo=IST)
    slot = open_slots(now)[2]
    text = slot_text(slot)
    assert text == "Tue 22 Dec, 6:00 PM"
    assert parse_slot_text(text, now) == slot["iso"]
    assert parse_slot_text(slot["iso"], now) == slot["iso"]
    jan = parse_slot_text("Tue 5 Jan, 10:00 AM", now)
    assert jan.startswith("2027-01-05T10:00")
