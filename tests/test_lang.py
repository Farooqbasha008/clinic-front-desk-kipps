from app import lang


def test_detect():
    assert lang.detect("நாளை slot இருக்கா") == "ta"
    assert lang.detect("Nalaiku doctor a paaka slot irukka?") == "tanglish"
    assert lang.detect("Illa") == "tanglish"
    assert lang.detect("Done?") is None
    assert lang.detect("3") is None
    assert lang.detect("I want to book an appointment tomorrow") == "en"


def test_resolve_keeps_previous_on_neutral_reply():
    assert lang.resolve("Ok", "en", "tanglish") == "tanglish"
    assert lang.resolve("Done?", None, "tanglish") == "tanglish"
    assert lang.resolve("Is the doctor in today", "ta", "tanglish") == "en"
    assert lang.resolve("hmm ok", "ta", None) == "tanglish"
