import pytest


@pytest.fixture(autouse=True)
def no_real_phone_line(monkeypatch):
    """Site Radio loads a developer's .env on import; tests must never dial a real phone."""
    for name in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER",
                 "SITE_RADIO_APPROVER_PHONE", "SITE_RADIO_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
