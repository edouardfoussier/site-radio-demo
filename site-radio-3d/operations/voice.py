"""The agent's voice and ears on a call: Mistral Voxtral speech synthesis and transcription. Standard library only."""
import base64
import json
import os
import secrets
import urllib.error
import urllib.request

API = "https://api.mistral.ai/v1/audio"


class VoiceError(RuntimeError):
    """Speech could not be produced or understood; the caller falls back to Twilio's own voice."""


def available() -> bool:
    return bool(os.getenv("MISTRAL_API_KEY")) and os.getenv("SITE_RADIO_VOICE", "") != "off"


def listens() -> bool:
    """Whether Voxtral transcribes the operator. SITE_RADIO_LISTEN=twilio leaves that to Twilio."""
    return available() and os.getenv("SITE_RADIO_LISTEN", "voxtral") != "twilio"


def _send(path: str, body: bytes, content_type: str, timeout: float) -> dict:
    request = urllib.request.Request(API + path, data=body, method="POST")
    request.add_header("Authorization", "Bearer " + os.getenv("MISTRAL_API_KEY", ""))
    request.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            reply = json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise VoiceError(f"Mistral audio refused the request (HTTP {error.code}).") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise VoiceError("Mistral audio could not be reached.") from None
    if not isinstance(reply, dict):
        raise VoiceError("Mistral audio returned an unreadable answer.")
    return reply


def speak(text: str, timeout: float = 20) -> bytes:
    """MP3 audio of `text` in the agent's voice."""
    body = json.dumps({
        "model": os.getenv("SITE_RADIO_TTS_MODEL", "voxtral-mini-tts-3"),
        "voice_id": os.getenv("SITE_RADIO_VOICE", "voice_478"),
        "input": text,
        "response_format": "mp3",
    }).encode()
    data = _send("/speech", body, "application/json", timeout).get("audio_data")
    if not data:
        raise VoiceError("Mistral audio returned no speech.")
    return base64.b64decode(data)


def transcribe(audio: bytes, name: str = "answer.wav", timeout: float = 8, language: str | None = "en") -> str:
    """What the operator said in a recording."""
    boundary = secrets.token_hex(16)
    fields = {"model": os.getenv("SITE_RADIO_STT_MODEL", "voxtral-mini-transcribe-3")}
    if language is not None:
        fields["language"] = language
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n".encode() + audio + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    reply = _send("/transcriptions", b"".join(parts), f"multipart/form-data; boundary={boundary}", timeout)
    return str(reply.get("text") or "").strip()
