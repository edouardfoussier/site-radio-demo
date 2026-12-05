"""Site Radio phone approvals: Twilio payloads, TwiML and webhook signatures, without network."""
import base64
import hashlib
import hmac
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "site-radio-3d/operations"))

import phone  # noqa: E402

ENV = {
    "TWILIO_ACCOUNT_SID": "AC123",
    "TWILIO_AUTH_TOKEN": "s3cret-token",
    "TWILIO_FROM_NUMBER": "+15005550006",
    "SITE_RADIO_APPROVER_PHONE": "+33612345678",
    "SITE_RADIO_PUBLIC_URL": "https://radio.example.test/",
}
OPTIONS = [
    {"key": "1", "label": "Suspend 18 servers", "detail": "Peak 29.1 °C & 12 jobs queued.", "recommended": True},
    {"key": "2", "label": "Limit admissions to 50%", "detail": "Peak <28 °C."},
    {"key": "3", "label": "Keep current policy", "detail": ""},
]


@pytest.fixture
def env(monkeypatch):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def no_env(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)


def test_settings_need_every_variable_but_the_public_url(env, monkeypatch):
    assert phone.configured()
    assert phone.settings() == dict(sid="AC123", token="s3cret-token", caller="+15005550006",
                                    to="+33612345678", public_url="https://radio.example.test")
    monkeypatch.delenv("SITE_RADIO_PUBLIC_URL")
    assert phone.configured() and phone.settings()["public_url"] == ""  # briefing-only calls
    assert not phone.valid_signature("https://x.test/", {}, "anything")
    monkeypatch.delenv("TWILIO_FROM_NUMBER")
    assert phone.settings() is None and not phone.configured()


def test_masked_shows_only_the_last_four_digits():
    shown = phone.masked("+33612345678")
    assert shown.endswith("5678") and "61234" not in shown and shown.startswith("+33")
    assert "12" not in phone.masked("12")


def test_prompt_twiml_is_well_formed_and_escaped():
    url = "https://radio.example.test/phone/answer?approval=abc&x=1"
    root = ET.fromstring(phone.prompt_twiml("Queue > capacity & rising <fast>.", OPTIONS, url))
    assert root.tag == "Response"
    gather = root.find("Gather")
    assert gather.get("action") == url and gather.get("input") == "dtmf speech" and gather.get("numDigits") == "1"
    assert gather.get("method") == "POST" and "three" in gather.get("hints")
    assert len(gather) == 0  # nothing is spoken while listening, so line echo is never an answer
    said = [say.text for say in root.findall("Say")]
    assert said[0] == "Queue > capacity & rising <fast>."
    assert said[1] == "Option 1: Suspend 18 servers. Peak 29.1 °C & 12 jobs queued."
    assert said[3] == "Option 3: Keep current policy."
    assert "Press 9" in said[-2] and "did not get an answer" in said[-1]
    assert [child.tag for child in root][-3:] == ["Gather", "Say", "Hangup"]


def test_message_twiml_is_well_formed():
    root = ET.fromstring(phone.message_twiml("Confirmed: A & B <done>. Goodbye."))
    assert root.find("Say").text == "Confirmed: A & B <done>. Goodbye." and root.find("Hangup") is not None


@pytest.mark.parametrize("form,expected", [
    ({"Digits": "2"}, "2"),
    ({"Digits": "9"}, "repeat"),
    ({"Digits": "7"}, None),
    ({"Digits": "1", "SpeechResult": "three"}, "1"),
    ({"SpeechResult": "Option one."}, "1"),
    ({"SpeechResult": "the second"}, "2"),
    ({"SpeechResult": "3"}, "3"),
    ({"SpeechResult": "Two."}, "2"),
    ({"SpeechResult": "I want to go for the third"}, "3"),
    ({"SpeechResult": "Say that again, please"}, "repeat"),
    ({"SpeechResult": "seven"}, None),
    ({"SpeechResult": "hmm"}, None),
    ({}, None),
])
def test_parse_choice(form, expected):
    assert phone.parse_choice(form, OPTIONS) == expected


def test_valid_signature(env):
    url = "https://radio.example.test/phone/answer?approval=abc"
    form = {"Digits": "1", "CallSid": "CA1", "To": "+33612345678"}
    payload = url + "CallSidCA1" + "Digits1" + "To+33612345678"
    good = base64.b64encode(hmac.new(b"s3cret-token", payload.encode(), hashlib.sha1).digest()).decode()
    assert phone.valid_signature(url, form, good)
    assert not phone.valid_signature(url, {**form, "Digits": "2"}, good)
    assert not phone.valid_signature(url + "x", form, good)
    assert not phone.valid_signature(url, form, None)


def test_signature_is_rejected_when_unconfigured(no_env):
    assert not phone.valid_signature("https://x.test/", {}, "anything")


def test_place_call_payload(env, monkeypatch):
    seen = {}

    def fake(url, data, auth):
        seen.update(url=url, data=data, auth=auth)
        return {"sid": "CA42"}

    monkeypatch.setattr(phone, "_request", fake)
    assert phone.place_call("https://radio.example.test/phone/prompt?approval=abc") == "CA42"
    assert seen["url"] == "https://api.twilio.com/2010-04-01/Accounts/AC123/Calls.json"
    assert seen["auth"] == ("AC123", "s3cret-token")
    # Trial accounts reject anything beyond these three parameters.
    assert seen["data"] == [("To", "+33612345678"), ("From", "+15005550006"),
                            ("Url", "https://radio.example.test/phone/prompt?approval=abc")]


def test_call_status_reads_the_call(env, monkeypatch):
    seen = {}

    def fake(url, data, auth):
        seen.update(url=url, data=data)
        return {"status": "ringing"}

    monkeypatch.setattr(phone, "_request", fake)
    assert phone.call_status("CA42") == "ringing"
    assert seen == dict(url="https://api.twilio.com/2010-04-01/Accounts/AC123/Calls/CA42.json", data=None)


def test_notice_url_carries_a_spoken_briefing_without_a_gather():
    from urllib.parse import parse_qs, urlsplit
    url = phone.notice_url("Queue & heat", [dict(key="1", label="Suspend", detail="Peak <30.")])
    assert url.startswith("https://twimlets.com/echo?Twiml=")
    root = ET.fromstring(parse_qs(urlsplit(url).query)["Twiml"][0])
    said = " ".join(node.text for node in root.iter("Say"))
    assert root.find("Gather") is None and "Queue & heat" in said and "Option 1: Suspend. Peak <30." in said
    assert "dashboard" in said


def test_place_call_errors_never_leak_the_token(env, no_env, monkeypatch):
    with pytest.raises(phone.PhoneError):
        phone.place_call("https://x.test/prompt")
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)

    def broken(url, data, auth):
        raise OSError(f"connection reset for {auth}")

    monkeypatch.setattr(phone, "_request", broken)
    with pytest.raises(phone.PhoneError) as caught:
        phone.place_call("https://x.test/prompt")
    assert "s3cret-token" not in str(caught.value)
    monkeypatch.setattr(phone, "_request", lambda *a: {"message": "no sid"})
    with pytest.raises(phone.PhoneError):
        phone.place_call("https://x.test/prompt")


def test_recording_is_fetched_only_from_twilio(env, monkeypatch):
    with pytest.raises(phone.PhoneError):
        phone.fetch_recording("https://evil.example/Recordings/RE1")
    seen = {}

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"RIFF"

    def fake(request, timeout):
        seen.update(url=request.full_url, auth=request.get_header("Authorization"))
        return Reply()

    monkeypatch.setattr(phone.urllib.request, "urlopen", fake)
    assert phone.fetch_recording("https://api.twilio.com/2010-04-01/Accounts/AC123/Recordings/RE1") == b"RIFF"
    assert seen["url"].endswith("/Recordings/RE1.wav") and seen["auth"].startswith("Basic ")


def test_hold_twiml_acknowledges_then_redirects():
    root = ET.fromstring(phone.hold_twiml("One moment.", "https://radio.example.test/phone/result?turn=a&n=1"))
    assert [child.tag for child in root] == ["Say", "Redirect"]
    assert root.find("Redirect").text.endswith("turn=a&n=1") and root.find("Redirect").get("method") == "POST"
    assert [child.tag for child in ET.fromstring(phone.hold_twiml("", "https://x.test/r"))] == ["Pause", "Redirect"]


def test_confidence_defaults_to_certain():
    assert phone.confidence({"Confidence": "0.42"}) == 0.42
    assert phone.confidence({}) == 1.0 and phone.confidence({"Confidence": "n/a"}) == 1.0
