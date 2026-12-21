"""Which language and script to answer a patient in.

Codes match the Kipps 'language' custom field:
  ta        Tamil in Tamil script
  tanglish  Tamil typed in English letters ("naalaiku slot iruka?")
  en        English

The model tends to label Tanglish as "ta" and then answer in Tamil script.
The patient's own text is the ground truth, so the server decides here.
"""

import re

TAMIL_SCRIPT = re.compile(r"[\u0B80-\u0BFF]")
WORD = re.compile(r"[a-z]+")

# Common Tamil words as people type them in English letters.
TANGLISH_WORDS = {
    "naalai", "nalai", "naalaiku", "nalaiku", "naalaikku", "indru", "inniku", "innaiku",
    "iruka", "irukka", "irukku", "iruku", "illa", "illai", "venum", "vendam", "venam",
    "paaka", "paakka", "pakka", "panna", "pannanum", "pannunga", "panren", "pannren",
    "sollunga", "solla", "enna", "eppo", "epdi", "eppadi", "enga", "yenna", "seri", "sari",
    "nandri", "romba", "konjam", "kaalai", "kalai", "saayangalam", "maalai", "doctor-a",
    "ennoda", "enoda", "unga", "ungal", "naan", "nan", "vali", "kaichal", "amma", "appa",
    "paiyan", "ponnu", "kozhandhai", "kuzhandhai", "aamaa", "ama", "aama", "mudiyuma",
    "mudiyadhu", "theriyum", "theriyala", "vanakkam", "slot-a", "appointment-a",
}

# Replies that carry no language signal on their own.
NEUTRAL = {"ok", "okay", "k", "yes", "no", "done", "hi", "hello", "thanks", "thank", "you",
           "sure", "fine", "hmm", "1", "2", "3"}


def detect(text):
    """Return 'ta', 'tanglish', 'en', or None when the text gives no signal."""
    text = (text or "").strip()
    if not text:
        return None
    if TAMIL_SCRIPT.search(text):
        return "ta"
    words = WORD.findall(text.lower())
    if not words or all(w in NEUTRAL for w in words):
        return None
    if any(w in TANGLISH_WORDS for w in words):
        return "tanglish"
    if len(words) >= 3:
        return "en"
    return None


def resolve(message=None, claimed=None, previous=None):
    """Pick the reply language: the message decides; then the previous choice; then the model's guess.

    A model's 'ta' for a message typed in English letters becomes 'tanglish'.
    """
    seen = detect(message)
    if seen:
        return seen
    claimed = normalize(claimed)
    if claimed == "ta" and message and not TAMIL_SCRIPT.search(message):
        claimed = "tanglish"
    return previous or claimed


def normalize(code):
    code = (code or "").strip().lower()
    if code in ("ta", "tamil", "ta-in"):
        return "ta"
    if code in ("tanglish", "ta-latn", "tamil (english letters)", "thanglish"):
        return "tanglish"
    if code in ("en", "english", "en-in"):
        return "en"
    return None


SAY_IN = {
    "ta": "Tamil, in Tamil script",
    "tanglish": "Tanglish (Tamil words in English letters, like the patient types)",
    "en": "English",
}


def say_in(code):
    """The instruction the agent gets with every reply."""
    target = SAY_IN.get(code, "the same language and script as the patient's last message")
    return (f"Write your message to the patient in {target}. The 'reply' text is facts in English: "
            "translate it, keep dates, times, names and numbers exactly as given.")


# The emergency message, fixed text per language. Every version names 108.
EMERGENCY = {
    "ta": ("இது அவசரமாக இருக்கலாம். நேரடியாக மருத்துவரிடம் இணைக்கிறேன். அவசரமெனில் உடனே 108 அழைக்கவும்.\n"
           "This may be urgent. I'm connecting you to the doctor now. If it's an emergency, call 108 now."),
    "tanglish": ("Idhu avasaramaa irukkalaam. Ungala ippove doctor kitta connect panren. "
                 "Emergency-na udane 108 call pannunga.\n"
                 "This may be urgent. I'm connecting you to the doctor now. If it's an emergency, call 108 now."),
    "en": "This may be urgent. I'm connecting you to the doctor now. If it's an emergency, call 108 now.",
}

ROUTINE_HANDOFF = {
    "ta": "உங்கள் கேள்வியை எங்கள் முன்மேசை குழுவிடம் அனுப்புகிறேன். சிறிது நேரத்தில் பதில் வரும்.",
    "tanglish": "Unga kelviya engal front desk team kitta anupuren. Konja nerathula reply varum.",
    "en": "I'm passing this to our front desk team. They will reply shortly.",
}


def emergency_text(code):
    return EMERGENCY.get(code) or EMERGENCY["tanglish"]


def routine_text(code):
    return ROUTINE_HANDOFF.get(code) or ROUTINE_HANDOFF["en"]
