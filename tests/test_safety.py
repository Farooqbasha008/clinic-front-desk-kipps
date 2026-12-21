from app import safety


def test_emergencies_in_three_languages():
    assert safety.check("I have chest pain since morning")["level"] == "emergency"
    assert safety.check("amma ku nenju vali")["level"] == "emergency"
    assert safety.check("நெஞ்சு வலி இருக்கு")["level"] == "emergency"
    assert "self_harm" in safety.check("I want to die")["matched"]
    assert "baby_fever" in safety.check("my baby has fever")["matched"]


def test_routine_requests_are_not_emergencies():
    for text in ["blood test tomorrow morning", "fasting sugar test", "ratha parisothanai",
                 "naalai kaalai slot irukka", "what is the consultation fee", "fever and cough"]:
        assert safety.check(text)["level"] == "none", text
