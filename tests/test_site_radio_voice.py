"""Site Radio: Voxtral requests are well formed. No network."""
import base64
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "site-radio-3d/operations"))

import voice  # noqa: E402


@pytest.fixture
def sent(monkeypatch):
    seen = {}
    monkeypatch.setenv("MISTRAL_API_KEY", "k3y")
    monkeypatch.delenv("SITE_RADIO_VOICE", raising=False)

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(seen["reply"]).encode()

    def fake(request, timeout):
        seen.update(url=request.full_url, body=request.data, headers=dict(request.header_items()))
        return Reply()

    monkeypatch.setattr(voice.urllib.request, "urlopen", fake)
    return seen


def test_speak_posts_the_text_and_decodes_the_audio(sent):
    sent["reply"] = {"audio_data": base64.b64encode(b"ID3audio").decode()}
    assert voice.speak("Hello operator") == b"ID3audio"
    body = json.loads(sent["body"])
    assert sent["url"] == "https://api.mistral.ai/v1/audio/speech" and sent["headers"]["Authorization"] == "Bearer k3y"
    assert body["input"] == "Hello operator" and body["response_format"] == "mp3" and body["voice_id"] and body["model"]
    sent["reply"] = {}
    with pytest.raises(voice.VoiceError):
        voice.speak("Hello")


def test_transcribe_uploads_the_recording(sent):
    sent["reply"] = {"text": " Yes, go ahead. "}
    assert voice.transcribe(b"RIFFdata") == "Yes, go ahead."
    assert sent["url"].endswith("/v1/audio/transcriptions") and b"RIFFdata" in sent["body"]
    assert b'name="model"' in sent["body"] and b'filename="answer.wav"' in sent["body"]
    assert sent["headers"]["Content-type"].startswith("multipart/form-data; boundary=")
    assert b'name="language"' in sent["body"]
    assert voice.transcribe(b"RIFFdata", language=None) == "Yes, go ahead."
    assert b'name="language"' not in sent["body"]


def test_voice_can_be_switched_off(sent, monkeypatch):
    assert voice.available()
    monkeypatch.setenv("SITE_RADIO_VOICE", "off")
    assert not voice.available()
    monkeypatch.delenv("MISTRAL_API_KEY")
    assert not voice.available()
