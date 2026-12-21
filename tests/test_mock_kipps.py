import pytest

from app import kipps_client, mock_kipps


@pytest.fixture(autouse=True)
def clean_mock():
    mock_kipps.reset()
    yield
    mock_kipps.reset()


def test_disabled_unless_mode_is_mock(monkeypatch):
    monkeypatch.delenv("KIPPS_MODE", raising=False)
    assert mock_kipps.enabled() is False
    monkeypatch.setenv("KIPPS_MODE", "live")
    assert mock_kipps.enabled() is False
    monkeypatch.setenv("KIPPS_MODE", "mock")
    assert mock_kipps.enabled() is True


def test_upsert_keeps_existing_tags_and_fields():
    ok, contact = mock_kipps.upsert_contact("919876543210", name="Priya",
                                            tags=["clinic-enquiry"],
                                            custom_fields={"stage": "Qualified"})
    assert ok and contact["first_name"] == "Priya"

    ok, contact = mock_kipps.upsert_contact("919876543210", tags=["booked"],
                                            custom_fields={"stage": "Booked"})
    names = [tag["name"] for tag in contact["tags"]]
    assert names == ["clinic-enquiry", "booked"]
    assert contact["custom_fields"] == {"stage": "Booked"}
    assert contact["id"].startswith("mock_")


def test_contacts_are_one_per_phone_and_findable():
    mock_kipps.upsert_contact("919876543210", name="Priya")
    mock_kipps.upsert_contact("919876543210", name="Priya")
    assert len(mock_kipps.contacts()) == 1
    ok, contact = mock_kipps.find_contact("919876543210")
    assert ok and contact["first_name"] == "Priya"
    ok, missing = mock_kipps.find_contact("910000000000")
    assert ok and missing is None


def test_send_template_is_recorded():
    ok, message = mock_kipps.send_template("919876543210", "clinic_appt_reminder",
                                           ["Clinic", "Tue 22 Dec, 10:00 AM"])
    assert ok and message["status"] == "delivered"
    assert message["id"] == "mock_msg_0001"
    assert mock_kipps.messages()[0]["template_name"] == "clinic_appt_reminder"


def test_kipps_client_routes_to_the_mock(monkeypatch):
    monkeypatch.setenv("KIPPS_MODE", "mock")
    ok, contact = kipps_client.upsert_contact("9876543210", name="Priya", tags=["clinic-enquiry"])
    assert ok and contact["phone_number"] == "919876543210"
    ok, found = kipps_client.find_contact("9876543210")
    assert ok and found["id"] == contact["id"]
    ok, message = kipps_client.send_template("9876543210", "clinic_followup_24h", ["Priya"])
    assert ok and message["to"] == "919876543210"
