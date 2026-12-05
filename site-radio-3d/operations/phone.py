"""Call the approver's phone through Twilio Programmable Voice. Standard library only."""
import base64
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape, quoteattr

API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls"
ENV = {
    "sid": "TWILIO_ACCOUNT_SID",
    "token": "TWILIO_AUTH_TOKEN",
    "caller": "TWILIO_FROM_NUMBER",
    "to": "SITE_RADIO_APPROVER_PHONE",
    "public_url": "SITE_RADIO_PUBLIC_URL",
}
VOICE = 'language="en-US"'
WORDS = {
    "1": ("1", "one", "first"), "2": ("2", "two", "second", "to", "too"), "3": ("3", "three", "third"),
    "4": ("4", "four", "fourth", "for"), "5": ("5", "five", "fifth"), "6": ("6", "six", "sixth"),
    "7": ("7", "seven", "seventh"), "8": ("8", "eight", "eighth"), "9": ("9", "nine", "ninth"),
}
SPOKEN = {word: key for key, words in WORDS.items() for word in words}


class PhoneError(RuntimeError):
    """The call could not be placed; the message is safe to show on the dashboard."""


def settings() -> dict | None:
    values = {name: os.getenv(env, "").strip() for name, env in ENV.items()}
    # The public URL is optional: without it the call only briefs and the dashboard decides.
    if not all(value for name, value in values.items() if name != "public_url"):
        return None
    values["public_url"] = values["public_url"].rstrip("/")
    return values


def configured() -> bool:
    return settings() is not None


def masked(number: str) -> str:
    digits = re.sub(r"\D", "", number or "")
    if len(digits) < 4:
        return "••••"
    prefix = f"+{digits[:2]} " if number.strip().startswith("+") and len(digits) > 6 else ""
    return f"{prefix}•••• {digits[-4:]}"


def _say(text: str) -> str:
    return f"<Say {VOICE}>{escape(text)}</Say>"


def _listen(lines: list[str], options: list[dict], action_url: str, record: bool = False, *, case14: bool = False) -> str:
    """Speak, then take the operator's turn: Twilio transcribes it, or records it for Voxtral."""
    silence = _say("I did not get an answer. The decision stays open on the dashboard. Goodbye.") + "<Hangup/></Response>"
    head = '<?xml version="1.0" encoding="UTF-8"?><Response>'
    if record:
        # Any key ends the recording and arrives as Digits, so the keypad keeps working.
        return (
            head + "".join(lines)
            + f'<Record action={quoteattr(action_url)} method="POST" maxLength="30" timeout="4" '
            'playBeep="true" trim="trim-silence" finishOnKey="0123456789*#"/>' + silence
        )
    hints = ", ".join(WORDS[o["key"]][1] for o in options if o["key"] in WORDS)
    hints = ", ".join(filter(None, [hints, "yes, no, approve, go ahead, repeat", *(o["label"] for o in options)]))
    # Listen only once the agent has finished: a Gather around the speech takes line echo as an answer.
    gather = 'input="dtmf speech" numDigits="1"' if options else 'input="speech"'
    recognition = f'speechModel="phone_call" {VOICE}'
    speech_timeout = "auto"
    if case14 or not options:
        locale = os.getenv("SITE_RADIO_PHONE_LANGUAGE", "").strip() or "en-US"
        recognition = f"language={quoteattr(locale)}"
        speech_timeout = "1"
        hints = ("one hour later, in two hours, in three hours, show me the critical line"
                 if locale.startswith("en") else "dans une heure, dans deux heures, dans trois heures, montre-moi la ligne")
        hints += ", hang up, that's all, c'est bon c'est fini, raccroche"
        if options:
            hints += ", approve the outage, postpone the maintenance"
    return (
        head + "".join(lines)
        + f'<Gather {gather} timeout="8" speechTimeout="{speech_timeout}" {recognition} '
        f'action={quoteattr(action_url)} method="POST" hints={quoteattr(hints)}></Gather>' + silence
    )


def _play(url: str) -> str:
    return f"<Play>{escape(url)}</Play>"


def script(briefing: str, options: list[dict], *, case14: bool = False) -> list[str]:
    """Everything the agent says when the operator picks up, one sentence group per entry."""
    lines = [briefing]
    for option in options:
        # Only the recommendation carries its forecast; the operator can ask about the others.
        detail = f" {option['detail']}" if option.get("detail") and option.get("recommended") else ""
        lines.append(f"Option {option['key']}: {option['label']}.{detail}")
    if options and case14:
        lines.append("Press 1 or 2, or ask a question.")
    elif options:
        lines.append("How do you want to proceed? Say yes, no, or an option number, or ask me a question. "
                     "Press 9 to hear this again.")
    else:
        lines.append("Any questions?")
    return lines


def prompt_twiml(briefing: str, options: list[dict], action_url: str, play: str | None = None,
                 record: bool = False, *, case14: bool = False) -> str:
    """The briefing, every option, then the operator's turn. `play` is the same script as audio."""
    lines = [_play(play)] if play else [_say(line) for line in script(briefing, options, case14=case14)]
    return _listen(lines, options, action_url, record=record, case14=case14)


def reply_twiml(text: str, options: list[dict], action_url: str, play: str | None = None, record: bool = False,
                *, case14: bool = False) -> str:
    """One conversational turn: say `text`, then listen again."""
    return _listen([_play(play) if play else _say(text)], options, action_url, record=record, case14=case14)


def wait_twiml(url: str, announce: bool) -> str:
    """Keep the caller on the line while the server prepares the reply."""
    message = _say("Checking.") if announce else ""
    return (f'<Response>{message}<Pause length="4"/>'
            f'<Redirect method="POST">{escape(url)}</Redirect></Response>')


def notice_url(briefing: str, options: list[dict]) -> str:
    """A Twilio-hosted URL that reads the briefing when this server has no public address."""
    lines = [_say(briefing)]
    for option in options:
        detail = f" {option['detail']}" if option.get("detail") else ""
        lines.append(_say(f"Option {option['key']}: {option['label']}.{detail}"))
    lines.append(_say("I cannot take your answer on this line. Please decide on the dashboard. Goodbye."))
    twiml = "<Response>" + "".join(lines) + "<Hangup/></Response>"
    return "https://twimlets.com/echo?Twiml=" + urllib.parse.quote(twiml, safe="")


def message_twiml(text: str, play: str | None = None) -> str:
    line = _play(play) if play else _say(text)
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{line}<Hangup/></Response>'


def hold_twiml(text: str, next_url: str, play: str | None = None) -> str:
    """Acknowledge at once, then fetch the real reply: Twilio drops a call whose webhook takes 15 seconds."""
    line = (_play(play) if play else _say(text)) if text else '<Pause length="1"/>'
    return (f'<?xml version="1.0" encoding="UTF-8"?><Response>{line}'
            f'<Redirect method="POST">{escape(next_url)}</Redirect></Response>')


def confidence(form: dict) -> float:
    """Twilio's confidence in its transcription, 1.0 when it gives none (keypad, recordings)."""
    try:
        return float(form.get("Confidence") or 1.0)
    except ValueError:
        return 1.0


def fetch_recording(url: str) -> bytes:
    """Download what the operator said. A recording can take a moment to become readable."""
    cfg = settings()
    if cfg is None or not url.startswith("https://api.twilio.com/"):
        raise PhoneError("The recording is not available.")
    request = urllib.request.Request(url + ".wav")
    auth = base64.b64encode(f"{cfg['sid']}:{cfg['token']}".encode()).decode()
    request.add_header("Authorization", "Basic " + auth)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code != 404 or attempt == 3:
                raise PhoneError(f"Twilio refused the recording (HTTP {error.code}).") from None
            time.sleep(.4)
        except (urllib.error.URLError, TimeoutError, OSError):
            raise PhoneError("Twilio could not be reached.") from None


def parse_choice(form: dict, options: list[dict]) -> str | None:
    keys = {str(option["key"]) for option in options}
    digits = str(form.get("Digits") or "").strip()
    if digits:
        if digits in keys:
            return digits
        return "repeat" if digits == "9" else None
    words = re.sub(r"[^a-z0-9 ]", " ", str(form.get("SpeechResult") or "").lower()).split()
    if "repeat" in words or "again" in words:
        return "repeat"
    # "to"/"for" are only numbers when they are the whole answer or follow "option".
    weak = {"to", "too", "for"}
    for i, word in enumerate(words):
        if word in weak and not (len(words) == 1 or i and words[i - 1] in {"option", "number"}):
            continue
        key = SPOKEN.get(word)
        if key in keys:
            return key
    return None


def _request(url: str, data: list[tuple] | None, auth: tuple) -> dict:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, method="POST" if data is not None else "GET")
    request.add_header("Authorization", "Basic " + base64.b64encode(":".join(auth).encode()).decode())
    if data is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def _call_api(path: str, data: list[tuple] | None) -> dict:
    cfg = settings()
    if cfg is None:
        raise PhoneError("Phone approval is not configured.")
    try:
        reply = _request(API.format(sid=cfg["sid"]) + path, data, (cfg["sid"], cfg["token"]))
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = str(json.loads(error.read()).get("message", ""))[:160]
        except Exception:
            pass
        raise PhoneError(f"Twilio refused the call (HTTP {error.code}). {detail}".strip()) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise PhoneError("Twilio could not be reached.") from None
    except ValueError:
        raise PhoneError("Twilio returned an unreadable answer.") from None
    if not isinstance(reply, dict):
        raise PhoneError("Twilio returned an unreadable answer.")
    return reply


def place_call(url: str) -> str:
    """Ring the approver; Twilio fetches the script from `url`. Returns the call identifier.

    Only To, From and Url are sent: trial accounts reject every other parameter.
    """
    cfg = settings()
    if cfg is None:
        raise PhoneError("Phone approval is not configured.")
    sid = _call_api(".json", [("To", cfg["to"]), ("From", cfg["caller"]), ("Url", url)]).get("sid")
    if not sid:
        raise PhoneError("Twilio returned no call identifier.")
    return sid


def call_status(sid: str) -> str | None:
    """queued, ringing, in-progress, completed, busy, no-answer, failed or canceled."""
    return _call_api(f"/{urllib.parse.quote(sid, safe='')}.json", None).get("status")


def valid_signature(url: str, form: dict, signature: str | None) -> bool:
    cfg = settings()
    if cfg is None or not cfg["public_url"] or not signature:
        return False
    payload = url + "".join(f"{key}{form[key]}" for key in sorted(form))
    expected = base64.b64encode(hmac.new(cfg["token"].encode(), payload.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(expected, signature)
