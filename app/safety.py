"""Server-side red-flag check: the second safety net behind the agent's own rules.

The agent sends the patient's own words. If any phrase below appears, the server
tells the agent to stop and do the emergency handoff, whatever the model thought.
Phrases are lower-case English, Tanglish (Tamil in Latin letters) and Tamil script.
Words that also appear in routine requests ("blood test", "ratha parisothanai")
are deliberately left out; only phrases that mean danger are listed.
"""

RED_FLAGS = {
    "chest pain": ["chest pain", "chest tight", "nenju vali", "nenjuvali", "நெஞ்சு வலி", "நெஞ்சுவலி"],
    "breathing": ["breathless", "can't breathe", "cant breathe", "cannot breathe",
                  "difficulty breathing", "short of breath", "moochu vaanga", "moochu vida mudiyala",
                  "மூச்சு விட முடியல", "மூச்சுத் திணறல்", "மூச்சு திணறல்"],
    "bleeding": ["heavy bleeding", "bleeding a lot", "won't stop bleeding", "not stopping bleeding",
                 "ratham nikkala", "ratham pogudhu", "இரத்தப்போக்கு", "ரத்தம் நிக்கல"],
    "fainting": ["fainted", "fainting", "unconscious", "collapsed", "passed out",
                 "mayakkam", "mayangi", "மயக்கம்", "மயங்கி"],
    "seizure_or_stroke": ["seizure", "fits", "convulsion", "stroke", "valippu", "வலிப்பு"],
    "injury_or_poison": ["accident", "badly injured", "head injury", "poison", "overdose",
                         "snake bite", "vipathu", "விபத்து", "விஷம்"],
    "pregnancy": ["pregnant and bleeding", "bleeding in pregnancy", "labour pain", "labor pain",
                  "water broke", "pregnancy pain"],
    "baby_fever": ["baby fever", "infant fever", "baby has fever", "kuzhandhaikku kaichal",
                   "pappaavukku kaichal", "குழந்தைக்கு காய்ச்சல்"],
    "self_harm": ["suicide", "kill myself", "end my life", "self harm", "self-harm", "want to die",
                  "saaganum", "sethudalam", "தற்கொலை", "சாகணும்"],
    "urgent_words": ["emergency", "urgent", "avasaram", "அவசரம்"],
}


def check(*texts):
    """Return {'level': 'emergency' | 'none', 'matched': [categories]} for the given texts."""
    blob = " ".join(t for t in texts if t).lower()
    matched = [category for category, phrases in RED_FLAGS.items()
               if any(phrase in blob for phrase in phrases)]
    return {"level": "emergency" if matched else "none", "matched": matched}
