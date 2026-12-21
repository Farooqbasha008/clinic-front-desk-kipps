from app import kipps_client
from app.kipps_client import normalize_phone


def test_normalize_phone():
    assert normalize_phone("+91 98765-43210") == "919876543210"
    assert normalize_phone("09876543210") == "919876543210"
    assert normalize_phone("9876543210") == "919876543210"
    assert normalize_phone("919876543210") == "919876543210"


def test_update_keeps_existing_tags_and_fields(monkeypatch):
    existing = {
        "id": "abc",
        "phone_number": "919876543210",
        "first_name": "Priya",
        "tags": [{"name": "clinic-enquiry"}],
        "custom_fields": {"reason": "fever"},
    }
    sent = {}

    def fake_request(method, path, **kwargs):
        if method == "GET":
            return True, {"results": [existing]}
        sent.update(method=method, path=path, body=kwargs["json"])
        return True, {"id": "abc"}

    monkeypatch.setattr(kipps_client, "_request", fake_request)
    ok, _ = kipps_client.upsert_contact("9876543210", tags=["booked"],
                                        custom_fields={"stage": "Booked"})
    assert ok
    assert sent["method"] == "PATCH"
    assert sent["body"]["tags"] == ["clinic-enquiry", "booked"]
    assert sent["body"]["custom_fields"] == {"reason": "fever", "stage": "Booked"}
    assert sent["body"]["first_name"] == "Priya"


def test_kipps_down_never_raises(monkeypatch):
    monkeypatch.setattr(kipps_client, "_request", lambda *a, **k: (False, "HTTP 503"))
    ok, err = kipps_client.upsert_contact("9876543210", tags=["booked"])
    assert ok is False and "503" in err


def test_auth_header_format(monkeypatch):
    monkeypatch.setenv("KIPPS_API_KEY", "k123")
    monkeypatch.delenv("KIPPS_AUTH_PREFIX", raising=False)
    assert kipps_client._headers() == {"Authorization": "Api-Key k123"}
    monkeypatch.setenv("KIPPS_AUTH_PREFIX", "Bearer")
    assert kipps_client._headers() == {"Authorization": "Bearer k123"}
    assert kipps_client._headers("") == {"Authorization": "k123"}
