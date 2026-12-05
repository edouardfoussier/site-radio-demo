"""Local Site Radio simulation. Run with python3 server.py."""
import argparse
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from importlib.util import find_spec
import json
import os
import random
import re
from pathlib import Path
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
from urllib.parse import parse_qs, urlsplit

import approvals
import phone
import voice
from case14 import Case14Error, read_runs
from case14_contact import HEALTH, OperatorCallHandoff, tunnel_connected
from supervisor import Supervisor, Conflict
from rover import Rover
from engine import advance, execute, new_world, observe, options, triggers
from storage import Storage, TOOLS as STORAGE_TOOLS

ROOT = Path(__file__).parent
SITE = ROOT.parent
CASE14_CALLS = OperatorCallHandoff()
sys.path.insert(0, str(SITE.parent.resolve()))  # Grid2Op benchmark package when running server.py directly.
from benchmarks.power_grid import case14_compare

STATIC_FILES = {
    "/": (ROOT / "operations.html", "text/html; charset=utf-8"),
    "/case14/live": (ROOT / "live-case14.html", "text/html; charset=utf-8"),
    "/case14/resultats": (ROOT / "case14-resultats.html", "text/html; charset=utf-8"),
    "/case14/mesures-grid2op.json": (SITE.parent / "docs/demo-case14/grid2op-backtest-moyen.json", "application/json"),
    "/case14-resultats.css": (ROOT / "case14-resultats.css", "text/css"),
    "/case14-resultats.js": (ROOT / "case14-resultats.js", "text/javascript"),
    "/live-case14.css": (ROOT / "live-case14.css", "text/css"),
    "/live-case14.js": (ROOT / "live-case14.js", "text/javascript"),
    "/case14-scene.js": (ROOT / "case14-scene.js", "text/javascript"),
    "/case14": (ROOT / "case14.html", "text/html; charset=utf-8"),
    "/case14.css": (ROOT / "case14.css", "text/css"),
    "/case14.js": (ROOT / "case14.js", "text/javascript"),
    "/operations.js": (ROOT / "operations.js", "text/javascript"),
    "/style.css": (ROOT / "operations.css", "text/css"),
    "/hall.js": (ROOT / "hall.js", "text/javascript"),
    "/three.min.js": (SITE / "vendor/three.min.js", "text/javascript"),
    "/demos/": (SITE / "index.html", "text/html; charset=utf-8"),
    "/demos/index.html": (SITE / "index.html", "text/html; charset=utf-8"),
    "/demos/incidents.html": (SITE / "incidents.html", "text/html; charset=utf-8"),
    "/demos/style.css": (SITE / "style.css", "text/css"),
    "/demos/vendor/three.min.js": (SITE / "vendor/three.min.js", "text/javascript"),
    "/demos/simulation.js": (SITE / "simulation.js", "text/javascript"),
    "/demos/incidents.js": (SITE / "incidents.js", "text/javascript"),
    "/demos/incident-data.js": (SITE / "incident-data.js", "text/javascript"),
}
if find_spec("dotenv") is not None:
    from dotenv import load_dotenv

    load_dotenv(ROOT/".env")
    load_dotenv(SITE.parent / ".env.clickhouse.local")
DATA = json.loads((ROOT/"traces.json").read_text())
ROWS = DATA["rows"]
METER = json.loads((ROOT/"meter.json").read_text())
SIGNALS = {
    "electricity_15min": ("Power meter · Portugal","kW",.18),
    "ercot": ("Texas grid · COAST","MW",.15),
    "monash_temperature_rain": ("Weather station · Australia","°C",.12),
}
METER_TIMES={k:[entry[0] for entry in v["series"]] for k,v in METER.items()}

def electricity(index, nominal, active):
    # Independent archives are aligned by local month, day and time in a synthetic site.
    signals=[]
    reserve=next_reserve=0
    for key in active:
        data=METER[key]
        title,unit,weight=SIGNALS[key]
        clock=str(data["year"])+ROWS[index]["time"][4:19]
        i=bisect_right(METER_TIMES[key],clock)-1
        available,value,pred,source_time=data["series"][i]
        due=datetime.fromisoformat(available)+timedelta(minutes=data["minutes"])
        near=due<=datetime.fromisoformat(clock)+timedelta(minutes=15)
        def pressure(v):
            return max(0,min(1,(v-data["q50"])/max(.01,data["q90"]-data["q50"])))
        reserve+=weight*pressure(value)
        next_reserve+=weight*pressure(pred if near else value)
        signals.append(dict(key=key,title=title,unit=unit,id=data["id"],time=source_time,value=value,prediction=pred,
                            minutes=data["minutes"],mae=data["mae"],n=data["n"],
                            reserve=round(100*weight*pressure(value),1),
                            trend=[entry[1] for entry in data["series"][max(0,i-15):i+1]]))
    return dict(signals=signals,limit=round(nominal*(1-reserve)),next_limit=round(nominal*(1-next_reserve)),nominal=nominal)
SESSIONS = OrderedDict()
PENDING = {}  # approval token -> session, for the phone webhooks
CALL_ENDED = {"completed","busy","no-answer","failed","canceled"}
CALL_STATES = CALL_ENDED | {"queued","initiated","ringing","in-progress"}
POLL_SECONDS = 2
AUDIO = OrderedDict()  # unguessable id -> MP3 the agent speaks on a call
PHRASES = {}  # fixed sentence -> its audio URL, synthesized once
STOCK = {}  # unguessable id -> MP3 of a fixed sentence, kept for every call
TURNS = OrderedDict()  # unguessable id -> the reply being prepared for one operator turn
HOLD = "One moment."
UNCLEAR = "Sorry, I did not catch that. Please say it again, or use your keypad."

def spoken(base,text,timeout=8):
    """A public URL of `text` in the agent's Voxtral voice, or None to let Twilio's voice read it."""
    if not base or not voice.available(): return None
    try: audio=voice.speak(text,timeout)
    except voice.VoiceError: return None
    name=secrets.token_urlsafe(24)
    with LOCK:
        AUDIO[name]=audio
        if len(AUDIO)>32: AUDIO.popitem(last=False)
    return f"{base}/phone/audio/{name}.mp3"
LOCK = threading.Lock()
# The first two days provide empirical sizes; stress trials begin on or after July 28.
EARLY_COUNTS = sorted(r["arrivals"] for r in ROWS if r["time"][:10] <= "2021-07-26")
BURSTS = EARLY_COUNTS[int(.9*len(EARLY_COUNTS)):]
MODEL = os.getenv("SITE_RADIO_MODEL","mistral-large-4")

def mistral_available():
    return bool(os.getenv("MISTRAL_API_KEY")) and all(
        find_spec(package) is not None for package in ("langchain", "langchain_mistralai", "langfuse")
    )


_STORE = None
_STORE_LOCK = threading.Lock()

def live_store():
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            from forecast_store import ForecastStore
            _STORE = ForecastStore(ROWS)
    return _STORE


def live_agent():
    from agent import ActionAgent
    return ActionAgent(MODEL)


def phrase(base,text):
    """A fixed sentence in the agent's voice, synthesized the first time it is needed."""
    if text not in PHRASES and base and voice.available():
        try: audio=voice.speak(text)
        except voice.VoiceError: return None
        name=secrets.token_urlsafe(24)
        with LOCK: STOCK[name]=audio; PHRASES[text]=f"{base}/phone/audio/{name}.mp3"
    return PHRASES.get(text)


def take_turn(session,token,form,base,here,turn):
    """Work out the reply to what the operator said or pressed, away from Twilio's 15-second webhook limit."""
    try:
        with session.lock:
            a=session.approval
            if not a or a.token!=token: return
            mine=bool(a.call.get("audio"))  # keep the Voxtral voice for the whole call
            record=mine and voice.listens()
            choice,say=session.hear(a,form)
            if choice:
                done=session.resolve(choice,"phone")
                turn["twiml"]=phone.message_twiml(done,play=spoken(base,done) if mine else None)
            elif say:
                turn["twiml"]=phone.reply_twiml(say,a.options,here,play=spoken(base,say) if mine else None,record=record)
            else:
                turn["twiml"]=phone.prompt_twiml(session.phone_briefing(a),a.options,here,play=a.call.get("audio"),record=record)
    except Exception:
        turn["twiml"]=phone.message_twiml("Something went wrong on my side. Please decide on the dashboard. Goodbye.")
    finally:
        turn["done"].set()


class PhoneApproval:
    call_timeout = None
    case14_voice = False

    def phone_briefing(self, approval):
        return approvals.briefing(approval)

    def ask(self, approval):
        self.approval = approval
        with LOCK:
            PENDING[approval.token] = self
        line = phone.settings()
        if line:
            approval.call.update(status="queued", to=phone.masked(line["to"]))
            threading.Thread(target=self.ring, args=(approval, line["public_url"]), daemon=True).start()

    def ring(self, approval, base):
        briefing = self.phone_briefing(approval)

        def prepare():
            try:
                script = phone.script(briefing, approval.options, case14=self.case14_voice)
                approval.call["audio"] = spoken(base, " ".join(script), 45)
                if approval.call["audio"]:
                    for text in (HOLD, UNCLEAR):
                        phrase(base, text)
            finally:
                approval.call["ready"].set()

        try:
            # Dial at once and synthesize the briefing while the phone rings; the prompt waits for it.
            approval.call["ready"] = threading.Event()
            threading.Thread(target=prepare, daemon=True).start()
            url = (f"{base}/phone/prompt?approval={approval.token}" if base
                   else phone.notice_url(briefing, approval.options))
            approval.call["sid"] = phone.place_call(url)
            deadline = time.monotonic() + self.call_timeout if self.call_timeout else None
            while self.approval is approval:
                if deadline and time.monotonic() >= deadline:
                    approval.call["status"] = "completed"
                    break
                status = phone.call_status(approval.call["sid"])
                if self.approval is not approval:
                    break
                if status in CALL_STATES and (approval.call["status"] != "ending" or status in CALL_ENDED):
                    approval.call["status"] = status
                if status in CALL_ENDED:
                    break
                time.sleep(POLL_SECONDS)
        except phone.PhoneError as error:
            if self.approval is approval:
                approval.call.update(status="failed", error=str(error))


def phone_speech(form, language="en"):
    speech = form.get("SpeechResult", "").strip()[:500]
    if not speech and form.get("RecordingUrl") and not form.get("Digits", "").strip("hangup"):
        try:
            audio = phone.fetch_recording(form["RecordingUrl"])
            speech = (voice.transcribe(audio) if language == "en" else voice.transcribe(audio, language=language))[:500]
        except (voice.VoiceError, phone.PhoneError):
            return ""
    return speech


CASE14_CALL_PROMPT = (
    "You are the Case 14 maintenance advisor for a synthetic power grid in Grid2Op. "
    "Answer directly in one spoken English sentence of at most 15 words, using at most one number. "
    "Use the supplied forecast. If it cannot answer, say so briefly. Skip greetings and recaps. "
    "The operator can decide on this call. Set decision only for a clear approval or postponement. "
    "Leave decision null for questions, uncertainty, or an unclear answer. Never choose for the operator. "
    "When requested_horizon is provided, read the median and prudent peaks and their limiting line as supplied."
)
SPOKEN_HOURS = {
    "one": 1, "an": 1, "une": 1, "un": 1, "two": 2, "deux": 2,
    "three": 3, "trois": 3, "four": 4, "quatre": 4, "five": 5, "cinq": 5,
    "six": 6, "seven": 7, "sept": 7, "eight": 8, "huit": 8, "nine": 9, "neuf": 9,
    "ten": 10, "dix": 10, "eleven": 11, "onze": 11, "twelve": 12, "douze": 12,
}
HOUR_COUNT = rf"\d+|{'|'.join(SPOKEN_HOURS)}"
RELATIVE_HOUR = re.compile(rf"\b(?:[123] )?({HOUR_COUNT}) ?(?:hours?|heures?|h)\b")
DELAY_PREFIX = re.compile(
    r"\b(?:in|after|better(?: in)?|wait(?:ing)?(?: for)?|dans|attends?|attendre|décaler de|reporter de)$"
)
CLOCK_REQUEST = re.compile(
    rf"\b(?:at|à|pour)\s+({HOUR_COUNT})(?:\s*[:h]\s*(\d{{2}}))?"
    r"\s*(h(?:eures?)?|a\.?\s*m\.?|p\.?\s*m\.?|o['’]clock)?"
    r"\s*(?:instead|please|tonight)?[.?!]*$", re.IGNORECASE,
)
END_CALL = re.compile(
    r"(?:(?:ok|okay) )?(?:(?:c est bon )?c est fini|c est bon|(?:tu peux )?raccrocher?|"
    r"fin de l appel|(?:you can |please )?hang up|end (?:the |this )?call|"
    r"that s all|we re done|i m done|au revoir|goodbye)(?: merci| thanks| s il te plaît| please)?"
)


def requested_delay(speech, words, current_hour):
    for match in RELATIVE_HOUR.finditer(words):
        prefix = words[:match.start()].strip()
        suffix = words[match.end():].strip()
        if prefix in {"", "et"} or DELAY_PREFIX.search(prefix) or re.match(r"(?:later|from now|plus tard|better)\b", suffix):
            number = match[1]
            return int(number) if number.isdecimal() else SPOKEN_HOURS[number]
    clock = CLOCK_REQUEST.search(speech.strip())
    if clock is None:
        return None
    number, minute, suffix = clock.groups()
    hour = int(number) if number.isdecimal() else SPOKEN_HOURS[number.casefold()]
    period = re.sub(r"[.\s]", "", (suffix or "").lower())
    if period in {"am", "pm"}:
        if not 1 <= hour <= 12:
            return 0
        hour = hour % 12 + (12 if period == "pm" else 0)
    if hour > 23 or minute not in {None, "00"}:
        return 0
    return (hour - current_hour) % 24


def delay_briefing(current, later):
    if later["status"] == "running":
        return "Still checking. The result will appear on your dashboard."
    if later["status"] == "failed":
        return "I couldn't check that start time."
    risk_rank = {"go": 0, "caution": 1, "no_go": 2}
    risk_now, risk_later = risk_rank[current["verdict"]], risk_rank[later["verdict"]]
    fields = ("stressed_peak_pct", "peak_pct")
    pairs = ((current.get(field), later.get(field)) for field in fields)
    peak_now, peak_later = next(
        ((a, b) for a, b in pairs if a is not None and b is not None), (None, None)
    )
    if risk_now != risk_later:
        better = risk_later < risk_now
    elif peak_now is not None and peak_now != peak_later:
        better = peak_later < peak_now
    else:
        better = None
    if better:
        verdict = "Yes." if later["verdict"] == "go" else "Safer, but still risky."
    elif better is False:
        verdict = "No. Waiting increases risk."
    else:
        verdict = "No clear improvement."
    if peak_later is not None:
        return f"{verdict} Peak load goes from {peak_now:g} to {peak_later:g} percent."
    return verdict


@dataclass
class Case14VoiceTurn:
    next_id: str
    deadline: float
    ready: threading.Event = field(default_factory=threading.Event)
    reply: str | None = None
    end_call: bool = False
    choice: str | None = None


@dataclass
class Case14DelayComparison:
    delay_hours: int
    result: dict
    ready: threading.Event = field(default_factory=threading.Event)


HORIZON_WORDS = [  # checked in order: "an hour and a half" must not be heard as "an hour"
    (90, r"hour and a half|one and a half hours?|1\.5 hours?|\b90 minutes|ninety minutes"),
    (30, r"half an hour|half hour|\b30 minutes|thirty minutes"),
    (120, r"\b(two|2) hours?|\b120 minutes|whole window|full window|entire window"),
    (60, r"\b(one|1|an|next|first) hour\b|\b60 minutes|sixty minutes"),
]


def horizon_asked(speech):
    """Minutes of the window an operator's sentence asks about, or None."""
    text = speech.lower()
    return next((minutes for minutes, pattern in HORIZON_WORDS if re.search(pattern, text)), None)


def horizon_sentence(row):
    """The horizon's numbers as the agent says them when the model is unavailable."""
    span = {30: "thirty minutes", 60: "hour", 90: "ninety minutes", 120: "two hours"}[row["minutes"]]
    text = f"Over the next {span}, the median forecast peaks at {row['peak_pct']:.1f} percent on line {row['critical_line']}"
    if row.get("stressed_peak_pct") is not None:
        text += f", and the prudent scenario at {row['stressed_peak_pct']:.1f} percent"
    return text + ". Do you approve the outage or postpone the maintenance?"


CASE14_CHOICES = [
    ("proceed", "Approve the outage", {"proceed", "approve", "approve the outage", "go ahead", "proceed with the outage",
                                       "proceed with the simulated outage", "option one", "option 1", "one", "1"}),
    ("postpone", "Postpone the maintenance", {"postpone", "postpone it", "postpone the maintenance", "postpone maintenance",
                                              "option two", "option 2", "two", "2"}),
]
CASE14_ACCEPT = {"yes", "yes go ahead", "yes please", "follow your recommendation", "i agree", "agreed"}


class Case14Phone(PhoneApproval):
    call_timeout = 300
    answer_timeout = 30
    case14_voice = True

    def __init__(self, consultation):
        self.run = consultation
        self.lock = consultation.lock
        self.approval = self.caller = None
        self.call = None
        self.comparison: Case14DelayComparison | None = None
        self.comparisons: dict[int, Case14DelayComparison] = {}
        self.preview_revision = 0
        self.focus_requested = False
        self.answer_id = secrets.token_urlsafe(12)
        self.answers: dict[str, Case14VoiceTurn] = {}
        self.turn_lock = threading.Lock()

    def compare_later(self, comparison):
        delay_hours = comparison.delay_hours
        target_hour = comparison.result["hour"]
        forecast_ready = False
        args = {"line_id": self.run.line_id, "start": f"{target_hour:02d}:00", "delay_hours": delay_hours}

        def on_forecast(model):
            nonlocal forecast_ready
            with self.lock:
                forecast_ready = True
                self.run.record_activity(f"phone-forecast-{delay_hours}", "tool", "Timestral",
                                         f"Received the demand and generation forecast from {model}.", "done",
                                         tool="timestral.forecast", arguments=args)
                self.run.record_activity(f"phone-delay-{delay_hours}", "tool", "Grid2Op",
                                         "Simulating the two-hour outage.", "running",
                                         tool="grid2op.assess_outage", arguments=args)

        try:
            result = {"status": "ready", **case14_compare.assess_delayed_outage(
                self.run.line_id, self.run.hour, delay_hours, on_forecast=on_forecast,
            )}
        except Exception:
            result = {"status": "failed", "hour": target_hour}
        with self.lock:
            comparison.result = {**result, "delay_hours": delay_hours}
            if result["status"] == "ready":
                verdict = {"go": "Go", "caution": "Caution", "no_go": "No go"}[result["verdict"]]
                peak = result.get("stressed_peak_pct")
                content = verdict + (f" · Prudent peak {peak:g}%." if peak is not None else ".")
                self.run.record_activity(f"phone-delay-{delay_hours}", "tool", "Grid2Op", content, "done",
                                         tool="grid2op.assess_outage", arguments=args)
                if self.comparison is comparison:
                    self.record_preview(comparison)
            else:
                key, label, tool = (("phone-delay", "Grid2Op", "grid2op.assess_outage") if forecast_ready
                                    else ("phone-forecast", "Timestral", "timestral.forecast"))
                self.run.record_activity(f"{key}-{delay_hours}", "tool", label,
                                         f"Could not assess the outage at {target_hour:02d}:00.", "failed",
                                         tool=tool, arguments=args)
            comparison.ready.set()

    def record_preview(self, comparison):
        preview_hour = comparison.result["hour"]
        self.run.record_activity(f"phone-preview-{self.preview_revision}", "tool", "Dashboard",
                                 "Selected the outage preview.", "done", tool="dashboard.preview_outage",
                                 arguments={"line_id": self.run.line_id, "start": f"{preview_hour:02d}:00"})

    def focused_line(self):
        if not self.focus_requested or self.run.choice:
            return None
        evidence = self.run.assessment
        if self.comparison:
            if self.comparison.result["status"] != "ready":
                return None
            evidence = self.comparison.result
        field = "stressed_critical_line" if evidence["verdict"] == "caution" else "critical_line"
        return evidence.get(field)

    def start(self):
        line = phone.settings()
        if not line:
            raise Case14Error(503, "Configure the Twilio account and operator's number to request a briefing.", stage="phone")
        try:
            url = urlsplit(line["public_url"])
            valid = url.scheme == "https" and bool(url.hostname) and not url.query and not url.fragment
        except ValueError:
            valid = False
        if not valid:
            raise Case14Error(503, "Set a public HTTPS callback URL for the Case 14 briefing.", stage="phone")
        options = [dict(key=str(i), tool=choice, label=label, detail="", recommended=choice == self.run.recommendation)
                   for i, (choice, label, _) in enumerate(CASE14_CHOICES, 1)]
        approval = approvals.Approval(0, self.run.assessment.get("timestamp", ""), self.run.recommendation,
                                      self.run.chat[0]["content"], [], options, [])
        self.call = approval.call
        self.ask(approval)

    def view(self):
        return {**{key: self.call[key] for key in ("status", "to", "error")},
                "comparison": self.comparison.result if self.comparison else None, "focused_line": self.focused_line(),
                "comparison_pending": any(job.result["status"] == "running" for job in self.comparisons.values()),
                "preview_revision": self.preview_revision}

    def phone_briefing(self, approval):
        action = "Postpone" if self.run.recommendation == "postpone" else "Proceed"
        peak = self.run.assessment.get("stressed_peak_pct")
        if peak is None:
            peak = self.run.assessment.get("peak_pct")
        load = f" Peak load {peak:g} percent." if peak is not None else ""
        return f"Case 14 simulation, line {self.run.line_id} at {self.run.hour:02d}:00. {action}.{load}"

    def ring(self, approval, base):
        try:
            super().ring(approval, base)
        finally:
            with self.lock:
                if self.approval is approval:
                    self.close()

    def close(self, status=None):
        approval = self.approval
        if approval is not None:
            self.approval = None
            if status:
                approval.call["status"] = status
            with LOCK:
                PENDING.pop(approval.token, None)

    def answer_url(self, approval, base, turn_id):
        return f"{base}/phone/answer?approval={approval.token}&turn={turn_id}"

    def reply_recorded(self, approval):
        return bool(approval.call.get("audio")) and voice.listens()

    def prompt(self, approval, base, turn_id):
        return phone.prompt_twiml(self.phone_briefing(approval), approval.options,
                                  self.answer_url(approval, base, turn_id),
                                  play=approval.call.get("audio"), record=self.reply_recorded(approval), case14=True)

    def answer(self, approval, form, base, turn_id):
        with self.turn_lock:
            if self.approval is not approval:
                return phone.message_twiml("This request is already closed. Goodbye.")
            turn = self.answers.get(turn_id)
            first_request = turn is None
            if first_request:
                if turn_id != self.answer_id:
                    return phone.message_twiml("This request is already closed. Goodbye.")
                # Keep the previous reply so a retried webhook cannot repeat a voice command.
                if len(self.answers) == 2:
                    del self.answers[next(iter(self.answers))]
                turn = Case14VoiceTurn(secrets.token_urlsafe(12), time.monotonic() + self.answer_timeout)
                self.answers[turn_id] = turn
                threading.Thread(target=self.prepare_answer, args=(approval, form, base, turn), daemon=True).start()

        # Fast commands keep their immediate reply. Slow work runs outside the webhook deadline.
        turn.ready.wait(.25)
        with self.turn_lock:
            if self.approval is not approval:
                return phone.message_twiml("This request is already closed. Goodbye.")
            if turn.choice is not None and turn.reply is None and turn.ready.is_set():
                turn.reply = self.start_phone_decision(approval, base, turn)
            if turn.reply is None and time.monotonic() >= turn.deadline:
                say = "Goodbye." if turn.end_call else "That took too long. Try again."
                turn.reply = (phone.message_twiml(say) if turn.end_call else
                              phone.reply_twiml(say, approval.options, self.answer_url(approval, base, turn.next_id),
                                                record=self.reply_recorded(approval), case14=True))
                self.run.record_activity(f"phone-reply-{turn.next_id}", "assistant", "Site Radio · Phone", say)
            if turn.reply is not None:
                if turn_id == self.answer_id:
                    self.answer_id = turn.next_id
                    if turn.end_call:
                        self.call["status"] = "ending"
                        self.run.record_activity(f"phone-hangup-{turn.next_id}", "tool", "Twilio",
                                                 "Hangup sent to Twilio.", "done", tool="twilio.hangup")
                return turn.reply
        return phone.wait_twiml(self.answer_url(approval, base, turn_id), announce=first_request)

    def prepare_answer(self, approval, form, base, turn):
        url = self.answer_url(approval, base, turn.next_id)
        try:
            digit_choice = phone.parse_choice({"Digits": form.get("Digits")}, approval.options)
            if digit_choice == "repeat":
                say, author = "", "Site Radio · Phone"
            elif digit_choice:
                with self.lock:
                    if self.approval is approval and time.monotonic() < turn.deadline:
                        self.run.record_activity(f"phone-question-{turn.next_id}", "user", "You · Phone",
                                                 f"Keypad {digit_choice}")
                        turn.choice = digit_choice
                say, author = "", "Site Radio · Phone"
            else:
                speech = phone_speech(form, None)
                say, author = self.hear(approval, speech, turn)
            if turn.choice is not None:
                turn.ready.set()
                return
            if turn.end_call:
                reply = phone.message_twiml(say)
            elif say:
                timeout = min(8, turn.deadline - time.monotonic() - .25)
                audio = spoken(base, say, timeout) if timeout > 0 and approval.call.get("audio") else None
                reply = phone.reply_twiml(say, approval.options, url, play=audio,
                                          record=self.reply_recorded(approval), case14=True)
            else:
                reply = self.prompt(approval, base, turn.next_id)
        except Exception:
            say, author = "I didn't get an answer. Try again.", "Site Radio · Phone"
            reply = phone.reply_twiml(say, approval.options, url, record=self.reply_recorded(approval), case14=True)
        with self.turn_lock:
            if turn.reply is None and self.approval is approval and time.monotonic() < turn.deadline:
                turn.reply = reply
                self.run.record_activity(f"phone-reply-{turn.next_id}", "assistant", author,
                                         say or self.phone_briefing(approval))
        turn.ready.set()

    def start_phone_decision(self, approval, base, voice_turn):
        name = secrets.token_urlsafe(16)
        result = {"done": threading.Event(), "twiml": phone.message_twiml("Please check the dashboard."),
                  "call_sid": approval.call.get("sid")}
        with LOCK:
            TURNS[name] = result
            if len(TURNS) > 64:
                TURNS.popitem(last=False)
        threading.Thread(target=self.complete_phone_decision, args=(approval, voice_turn, result), daemon=True).start()
        return phone.hold_twiml("Simulating your choice.", f"{base}/phone/result?turn={name}")

    def complete_phone_decision(self, approval, voice_turn, result):
        try:
            with self.lock:
                if self.approval is not approval:
                    return
                choice = approval.tool(voice_turn.choice)
                key = f"phone-decision-{voice_turn.next_id}"
                args = {"line_id": self.run.line_id, "choice": choice}
                self.run.record_activity(key, "tool", "Grid2Op", "Simulating the phone decision.", "running",
                                         tool="grid2op.simulate_choice", arguments=args)
                say = self.resolve(voice_turn.choice, "phone")
                succeeded = self.run.choice == choice
                self.run.record_activity(key, "tool", "Grid2Op", say, "done" if succeeded else "failed",
                                         tool="grid2op.simulate_choice", arguments=args)
                self.run.record_activity(f"phone-reply-{voice_turn.next_id}", "assistant", "Site Radio · Phone", say)
                result["twiml"] = phone.message_twiml(say)
        finally:
            result["done"].set()

    def request_delay_comparison(self, delay_hours):
        comparison = self.comparisons.get(delay_hours)
        self.run.focus = None
        self.preview_revision += 1
        if comparison is None or comparison.result["status"] == "failed":
            target_hour = (self.run.hour + delay_hours) % 24
            comparison = Case14DelayComparison(delay_hours, {
                "status": "running", "delay_hours": delay_hours, "hour": target_hour,
            })
            self.comparisons[delay_hours] = comparison
            self.run.record_activity(f"phone-forecast-{delay_hours}", "tool", "Timestral",
                                     "Forecasting demand and generation.", "running", tool="timestral.forecast",
                                     arguments={"line_id": self.run.line_id, "start": f"{target_hour:02d}:00",
                                                "delay_hours": delay_hours})
            threading.Thread(target=self.compare_later, args=(comparison,), daemon=True).start()
        if self.comparison is not comparison:
            self.focus_requested = False
            self.comparison = comparison
        if comparison.result["status"] == "ready":
            self.record_preview(comparison)
        return comparison

    def voice_command(self, words, turn):
        if END_CALL.fullmatch(words):
            turn.end_call = True
            return "Goodbye."
        if re.fullmatch(r"(?:montre(?: moi| nous)?|affiche|surligne) la ligne(?: critique)?(?: s il te pla[iî]t)?"
                        r"|show me the (?:critical )?line", words):
            self.focus_requested = True
            focused = self.focused_line()
            if focused is not None:
                self.run.record_activity(f"phone-focus-{turn.next_id}", "tool", "Schematic",
                                         f"Highlighted line {focused}.", "done", tool="dashboard.highlight_line",
                                         arguments={"line_id": focused})
                return f"Line {focused} is highlighted."
            if self.comparison and self.comparison.result["status"] == "running":
                self.run.record_activity(f"phone-focus-{turn.next_id}", "tool", "Schematic",
                                         "Requested a highlight when the comparison is ready.", "done")
                return "I'll highlight it when ready."
            return "No limiting line found."
        if words in {"repeat", "repeat please"}:
            return ""
        return None

    def hear(self, approval, speech, turn):
        author = "Site Radio · Phone"
        words = " ".join(re.findall(r"\w+", speech.casefold()))
        is_question = "?" in speech or bool(re.match(r"^(?:why|what|when|where|how|should|could|would|is|est ce|pourquoi|comment)\b", words))
        delay_hours = requested_delay(speech, words, self.run.hour)
        comparison = None
        horizon = None
        with self.lock:
            if self.approval is not approval or time.monotonic() >= turn.deadline:
                return "", author
            if speech:
                self.run.record_activity(f"phone-question-{turn.next_id}", "user", "You · Phone", speech)
            if delay_hours is not None:
                if delay_hours not in case14_compare.DELAY_HOURS:
                    return "Choose a whole hour one to three hours later.", author
                comparison = self.request_delay_comparison(delay_hours)
            else:
                command = self.voice_command(words, turn)
                if command is not None:
                    return command, author
                if not is_question:
                    for option, (_, _, phrases) in zip(approval.options, CASE14_CHOICES):
                        if words in phrases or (words in CASE14_ACCEPT and option["recommended"]):
                            turn.choice = option["key"]
                            return "", author
            assessment = {**self.run.assessment, "delay_comparisons": [
                candidate.result for candidate in self.comparisons.values() if candidate.result["status"] == "ready"
            ]}
            if comparison is None:
                minutes = horizon_asked(speech)
                horizon = next((row for row in assessment.get("horizons", []) if row["minutes"] == minutes), None)
                if horizon is not None:
                    self.run.focus = minutes
                    self.comparison = None
                    self.focus_requested = False
                    assessment["requested_horizon"] = horizon
            dialogue = approval.dialogue[-8:]
            use_mistral = bool(speech and comparison is None and mistral_available())
            if use_mistral:
                self.run.record_activity(f"phone-reply-{turn.next_id}", "assistant", "Mistral Large 4 · Phone",
                                         "Preparing a reply…", "running")
        say = horizon_sentence(horizon) if horizon else "Ask about the outage."
        decision = None
        if comparison is not None:
            comparison.ready.wait(max(0, turn.deadline - time.monotonic() - 2))
            with self.lock:
                say = delay_briefing(self.run.assessment, comparison.result)
        elif use_mistral:
            try:
                if self.caller is None:
                    from call_agent import CallAgent

                    self.caller = CallAgent(MODEL, prompt=CASE14_CALL_PROMPT)
                with self.run.client.start_as_current_observation(
                    trace_context=self.run.trace_context, name="case14-phone-question", as_type="generation",
                    model=MODEL, input=speech,
                ) as span:
                    say, decision = self.caller.reply(self.phone_briefing(approval), assessment,
                                               approval.options, dialogue, speech)
                    span.update(output={"say": say, "decision": decision})
                self.run.client.flush()
                author = "Mistral Large 4 · Phone"
            except Exception:
                pass
        with self.lock:
            if speech and self.approval is approval and time.monotonic() < turn.deadline:
                approval.dialogue.append({"operator": speech, "agent": say})
                if not is_question and horizon is None and decision in {option["key"] for option in approval.options}:
                    turn.choice = decision
        return say, author

    def resolve(self, key, channel):
        """The operator decided on the call: simulate that choice at once, as a click on the dashboard would."""
        choice = self.approval.tool(key)
        try:
            if self.run.queue.status()["archive_status"] == "unavailable":
                self.run.queue.flush()
            self.run.decide(choice, channel=channel)
        except Case14Error:
            return "I could not run the simulation for this choice. Please check the dashboard. Goodbye."
        finally:
            self.run.client.flush()
        return ("Understood. The outage is approved and simulated. The result is on your dashboard. Goodbye."
                if choice == "proceed" else
                "Understood. The maintenance is postponed. The result is on your dashboard. Goodbye.")


def start_case14_phone(run):
    if run.phone is None:
        briefing = Case14Phone(run)
        briefing.start()
        run.phone = briefing


def call_on_recommendation(run):
    """A phone run dials the moment Mistral's recommendation exists, without waiting for the page to ask."""
    try:
        line = phone.settings()
        if not line or not tunnel_connected(line["public_url"]):
            return
        with run.lock:
            if run.phone is None and run.choice is None:
                start_case14_phone(run)
    except Exception:
        pass  # the console still offers the call request


class Session(PhoneApproval):
    def __init__(self,seed,incident,mode,stress=True,meter=(),disk_mode="off"):
        self.settings=dict(seed=seed,incident=incident,stress=stress,meter=meter,disk_mode=disk_mode)
        self.seed=seed
        self.mode=mode
        self.rover=Rover(seed) if mode=="manual" else None
        self.supervisor = Supervisor(self) if mode == "mistral" else None
        self.agent_session_id = secrets.token_hex(16)
        self.chat = []
        self.approval = None
        self.caller = None
        self.declined = {}
        self.stress=stress
        self.rng=random.Random(seed ^ 0xC1ECA)
        self.last_transfer=0
        self.w=new_world(ROWS,seed,incident,stress)
        self.reference=new_world(ROWS,seed,incident,stress)
        self.meter=meter
        self.nominal=self.w.capacity
        disk_rng = random.Random(seed ^ 0xD15C)
        self.disk_at = None
        if disk_mode == "on" or disk_mode == "random" and disk_rng.random() < .6:
            self.disk_at = self.w.index + disk_rng.randrange(3, 10)
        self.disk_rack = disk_rng.randint(1, 6)
        self.update_capacity()
        self.lock=threading.Lock()
        self.logs=[]
        self.latest=None
        self.temps=[]
        if self.rover:
            self.w.online=self.rover.online()
            self.w.busy=min(self.w.busy,self.w.online)
            self.w.peak_kw=self.snapshot()["power"]
            self.disk_at=None
        self.decide(force=True)

    def update_capacity(self):
        if self.meter:
            limit=electricity(self.w.index,self.nominal,self.meter)["limit"]
            self.w.capacity=self.reference.capacity=limit

    def snapshot(self):
        state=observe(self.w,ROWS[self.w.index])
        if self.rover:
            state["manual"]=self.rover.state()
            state["temperatures"]=[round(t+h,2) for t,h in zip(state["temperatures"],self.rover.heat)]
            state["power"]=round(state["power"]-.3*self.rover.fans.count(False),2)
            state["installed"]=sum(rack.installed for rack in self.rover.racks)
        if self.meter: state["meter"]=electricity(self.w.index,self.nominal,self.meter)
        if self.w.disk: state["storage"] = self.w.disk.observe(self.w.index)
        if self.supervisor:
            self.supervisor.fields(state)
        return state

    def decide(self,force=False):
        w=self.w
        s=self.snapshot()
        self.temps.append(max(s["temperatures"]))
        if self.supervisor:
            self.supervisor.new_tick()
            return
        if self.rover:
            self.latest=dict(name="Manual control",reason=self.rover.message,choices=[],events=[self.rover.message],time=s["time"])
            return
        events=triggers(s)
        if self.last_transfer: events.add(f"batch added to queue (+{self.last_transfer} jobs)")
        if force or events!=w.previous or ((events or w.plan.away!=-1 or w.plan.rate!=1) and w.index-w.last_decision>=3):
            # An action the operator declined stays off the table for a while.
            choices=sorted((c for c in options(s) if self.declined.get(c["tool"],-1)<w.index),key=lambda c:c["score"])
            names={c["tool"] for c in choices}
            gated=approvals.required()
            why=sorted(events)
            if not why:
                why=["shift started" if force else "normal operation resumed"]
            best,runner=choices[:2]
            name=best["tool"]
            context=STORAGE_TOOLS.get(name, f"15-minute projection: {best['peak']:.1f} °C and {best['queue']} jobs queued.")
            reason=f"{context} Simulated cost {best['score']:.2f} versus {runner['score']:.2f} for {runner['tool']}."
            if name in gated: self.propose(name,reason,why,choices,s["time"])
            else: execute(w,name,names)
            self.latest=dict(name=name,reason=reason,choices=choices,events=why,time=s["time"])
            waiting="approval requested · " if self.approval else ""
            self.logs.append(f"{s['time'][11:16]} · {name} · {waiting}"+", ".join(why))
            w.last_decision=w.index
        w.previous=events

    def propose(self,name,reason,why,choices,time):
        """Hold a gated action and ask the operator, by phone when a line is configured."""
        self.ask(approvals.build(self.w.index,time,name,reason,why,choices))

    def hear(self,a,form):
        """One turn of the call. Returns (option key or None, what the agent says back)."""
        choice=phone.parse_choice(form,a.options)
        speech=form.get("SpeechResult","").strip()[:500]
        if choice is None and not speech and form.get("RecordingUrl") and not form.get("Digits","").strip("hangup"):
            speech=phone_speech(form)
            choice=phone.parse_choice(dict(SpeechResult=speech),a.options)
        if choice=="repeat": return None,None
        say=None
        if choice is None and speech and mistral_available():
            # The model tells a question from a decision; keywords cannot.
            try:
                if self.caller is None:
                    from call_agent import CallAgent

                    self.caller=CallAgent(MODEL)
                say,choice=self.caller.reply(approvals.briefing(a),self.snapshot(),a.options,a.dialogue[-8:],speech)
            except Exception:
                choice=approvals.understand(speech,a)
        elif choice is None:
            choice=approvals.understand(speech,a)
        if choice is None and say is None:
            say="Sorry, I did not understand your answer. Say yes to approve, no to keep the current policy, or an option number."
        if speech: a.dialogue.append(dict(operator=speech,agent=say or approvals.confirmation(a,a.tool(choice))))
        return choice,say

    def reconcile(self):
        """Keep the phone request in step with the supervisor: one call per pending proposal."""
        if not self.supervisor: return
        p,a=self.supervisor.proposal,self.approval
        if a and (not p or p["id"]!=a.proposal or p["status"]!="pending"):
            self.approval=a=None  # decided on the dashboard, superseded or expired
            with LOCK:
                for token in [t for t,s in PENDING.items() if s is self]: del PENDING[token]
        if p and p["status"]=="pending" and a is None:
            state=self.snapshot()
            choices=sorted(options(state),key=lambda c:c["score"])
            latest=self.latest or {}
            if any(tool in {c["tool"] for c in choices} for tool in p["actions"]):
                self.ask(approvals.from_proposal(p["tick"],state["time"],p,latest.get("reason",""),latest.get("events",[]),choices))

    def resolve(self,key,channel):
        """Apply the operator's choice. Returns the sentence that confirms it."""
        a=self.approval
        if a is None: raise ValueError("No pending approval")
        tool=a.tool(key)
        how="by phone" if channel=="phone" else "on the dashboard"
        if a.proposal:
            # A supervised shift keeps its own record: the supervisor consumes the approval.
            self.approval=None
            with LOCK: PENDING.pop(a.token,None)
            try: self.supervisor.resolve(a.proposal,tool)
            except Conflict: return "This proposal has expired. Nothing was changed. Goodbye."
            if tool!="dismiss" and self.supervisor.status!="Action applied":
                return "I could not confirm the execution. Please review the dashboard. Goodbye."
            self.logs.append(f"{a.time[11:16]} · operator answered {how}")
            return approvals.confirmation(a,tool)
        execute(self.w,tool,a.permitted)
        approved=tool==a.proposed
        if not approved: self.declined[a.proposed]=self.w.index+approvals.COOLDOWN
        self.approval=None
        with LOCK: PENDING.pop(a.token,None)
        verdict=f"approved {a.proposed}" if approved else f"declined {a.proposed} and chose {tool}"
        self.latest=dict(name=tool,reason=f"The operator {verdict} {how}. Agent briefing: {a.reason}",
                         choices=a.choices,events=a.events+[f"operator decision {how}"],time=a.time)
        self.logs.append(f"{a.time[11:16]} · {tool} · operator {'approved' if approved else 'chose instead'} {how}")
        self.w.last_decision=self.w.index
        return approvals.confirmation(a,tool)

    def step(self):
        # A local-planner approval holds the shift; a supervised proposal expires as the shift moves on.
        if self.w.index>=self.w.end or self.approval and not self.approval.proposal: return
        # One independent draw every five minutes. An incoming transfer adds work to
        # the simulated queue. The original sensor and Slurm series remain intact.
        self.last_transfer = self.rng.choice(BURSTS) if self.stress and self.rng.random()<.08 else 0
        for w in (self.w,self.reference):
            w.index+=1
        self.update_capacity()
        for w in (self.w,self.reference):
            w.queue += self.last_transfer
            prior_peak=w.peak_kw
            report=advance(w,ROWS[w.index])
            if w is self.w and self.rover:
                self.rover.advance_heat()
                state=self.snapshot()
                w.peak_kw=max(prior_peak,state["power"])
                w.energy-=.3*self.rover.fans.count(False)/12
                w.exposure+=5*sum(max(0,t-30)-max(0,t-h-30) for t,h in zip(state["temperatures"],self.rover.heat))
            if report: self.logs.append(f"{ROWS[w.index]['time'][11:16]} · {report}")
        if self.w.index == self.disk_at:
            self.w.disk = Storage(self.disk_rack)
            self.logs.append(f"{ROWS[self.w.index]['time'][11:16]} · Rack S{self.disk_rack} · Backblaze drive failure injected.")
        if self.w.disk:
            report = self.w.disk.advance(self.w.index)
            if report: self.logs.append(f"{ROWS[self.w.index]['time'][11:16]} · {report}")
        self.decide()

    def view(self):
        w=self.w
        self.reconcile()
        return dict(seed=self.seed,mode=self.mode,stress=self.stress,transfer=self.last_transfer,state=self.snapshot(),remaining=w.end-w.index,
                    supervision=self.supervisor.view() if self.supervisor else None, latest=self.latest, chat=self.chat, approval=approvals.view(self.approval) if self.approval else None, logs=self.logs[-15:],history=self.temps[-48:], backtest=DATA["backtest"],
                    impacts=[[v.served,v.queue_minutes,round(v.exposure,2),round(v.energy,2)] for v in (w,self.reference)])

class Handler(BaseHTTPRequestHandler):
    def send(self,data,status=200,kind="application/json"):
        body=data if isinstance(data,bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def live_case14(self, action, data=None):
        streaming = action in {"start", "chat"} and "application/x-ndjson" in self.headers.get("Accept", "")
        connected = True

        def emit(event):
            nonlocal connected
            if connected:
                try:
                    self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    connected = False

        if streaming:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        try:
            import case14_live
            if action == "topology":
                result = case14_live.topology()
            elif streaming:
                result = case14_live.handle(
                    action, data,
                    on_text=lambda text: emit({"type": "text", "text": text}),
                    on_assessment=lambda run: emit({"type": "assessment", "data": run}),
                    on_recommended=(call_on_recommendation if action == "start" and data.get("mode") == "timestral"
                                    and data.get("call") is True else None),
                    on_activity=lambda activity: emit({"type": "activity", "data": activity}),
                )
            else:
                result = case14_live.handle(action, data)
            status = 200
        except Case14Error as exc:
            status, result = exc.status, {"error": str(exc)}
            if exc.stage:
                result["stage"] = exc.stage
            if exc.partial:
                result["partial"] = exc.partial
        except ImportError:
            status, result = 503, {"error": "Install the server's Grid2Op and Langfuse dependencies."}
        except Exception as exc:
            self.log_error("case14 %s error: %s", action, type(exc).__name__)
            status, result = 502, {"error": "Case14 consultation unavailable. Check server services."}

        if streaming:
            emit({"type": "result", "status": status, "data": result})
        else:
            return self.send(result, status)

    def log_request(self, code="-", size="-"):
        # Never put phone callback tokens into the console log.
        if self.path.startswith("/phone/"):
            self.log_message("%s /phone/… %s %s", self.command, code, size)
        else:
            super().log_request(code, size)

    def do_GET(self):
        if self.path == "/phone/health":
            return self.send(HEALTH)
        if self.path == "/api/case14/resultats-ercot":
            from ercot_backtest import backtest as ercot_backtest
            return self.send(ercot_backtest(METER["ercot"]))
        if self.path == "/api/case14/topology":
            if not self.local_console():
                return self.send({}, 403)
            return self.live_case14("topology")
        if self.path == "/api/case14/runs":
            if not self.local_console():
                return self.send({}, 403)
            try:
                return self.send(read_runs())
            except Case14Error as exc:
                return self.send({"error": str(exc)}, exc.status)
        if self.path=="/config": return self.send({"mistral":mistral_available(),"model":MODEL,"phone":phone.configured()})
        if self.path.startswith("/phone/audio/"):
            with LOCK:
                name=self.path[13:].removesuffix(".mp3")
                audio=AUDIO.get(name) or STOCK.get(name)
            return self.send(audio,kind="audio/mpeg") if audio else self.send({},404)
        if self.path not in STATIC_FILES: return self.send({},404)
        path, kind = STATIC_FILES[self.path]
        self.send(path.read_bytes(), kind=kind)

    def phone_hook(self,path,query):
        """Twilio webhooks arrive through the public tunnel; the signature replaces the local-origin check."""
        try: n=int(self.headers.get("Content-Length",0))
        except ValueError: return self.send({},400)
        if not 0<=n<=8192: return self.send({},400)
        form={k:v[0] for k,v in parse_qs(self.rfile.read(n).decode("utf-8","replace"),keep_blank_values=True).items()}
        line=phone.settings()
        signature=self.headers.get("X-Twilio-Signature")
        if not line or not line["public_url"]: return self.send({},403)
        # Twilio trial calls arrive unsigned. They are then admitted on the account id and on the
        # unguessable approval token in the URL, which only Twilio was given.
        if signature is None and form.get("AccountSid")!=line["sid"]: return self.send({},403)
        if signature is not None and not phone.valid_signature(line["public_url"]+self.path,form,signature):
            return self.send({},403)
        params = parse_qs(query)
        if "case14" in params:
            reply = CASE14_CALLS.briefing_webhook(params["case14"][0], form, line["public_url"], spoken,
                                         signed=signature is not None)
            return self.send(reply.encode(), kind="text/xml; charset=utf-8")
        token=params.get("approval",[""])[0]
        base=line["public_url"]
        closed=phone.message_twiml("This request is already closed. Goodbye.")
        if path=="/phone/result":
            # The reply to an operator turn, prepared in the background since /phone/answer.
            name=params.get("turn",[""])[0]
            with LOCK: turn=TURNS.get(name)
            if turn is not None and "call_sid" in turn:
                sid = turn["call_sid"]
                callback_sid = form.get("CallSid")
                if (signature is None and (not sid or callback_sid != sid)) or (sid and callback_sid and callback_sid != sid):
                    return self.send({}, 403)
            tries=int(params["n"][0]) if params.get("n",[""])[0].isdigit() else 0
            if turn is None: reply=closed
            elif turn["done"].wait(10): reply=turn["twiml"]
            elif tries<2: reply=phone.hold_twiml("",f"{base}/phone/result?turn={name}&n={tries+1}")
            else: reply=phone.message_twiml("I could not prepare an answer in time. Please decide on the dashboard. Goodbye.")
            return self.send(reply.encode(),kind="text/xml; charset=utf-8")
        with LOCK: session=PENDING.get(token)
        reply=closed
        if session and path=="/phone/prompt":
            # The operator picked up: give the voice a few more seconds before falling back to Twilio's.
            waiting=session.approval
            if waiting and waiting.token==token and waiting.call.get("ready"): waiting.call["ready"].wait(9)
        if isinstance(session, Case14Phone):
            approval = session.approval
            if not approval or approval.token != token:
                return self.send(closed.encode(), kind="text/xml; charset=utf-8")
            # Trial callbacks must match the specific outgoing call as well as the account and token.
            sid = approval.call["sid"]
            callback_sid = form.get("CallSid")
            if (signature is None and (not sid or callback_sid != sid)) or (sid and callback_sid and callback_sid != sid):
                return self.send({}, 403)
            if path == "/phone/prompt":
                with session.lock:
                    if session.approval is approval:
                        reply = session.prompt(approval, line["public_url"], session.answer_id)
                        session.run.record_activity("phone-briefing", "assistant", "Case 14 briefing · Phone",
                                                    session.phone_briefing(approval))
            if path == "/phone/answer":
                if phone.confidence(form) < .5 and not form.get("Digits"):
                    mine = bool(approval.call.get("audio"))
                    reply = phone.reply_twiml(UNCLEAR, approval.options, base + self.path,
                                              play=phrase(base, UNCLEAR) if mine else None,
                                              record=session.reply_recorded(approval), case14=True)
                else:
                    reply = session.answer(approval, form, base, params.get("turn", [""])[0])
        elif session:
            with session.lock:
                a=session.approval
                if a and a.token==token and path=="/phone/prompt":
                    reply=phone.prompt_twiml(session.phone_briefing(a),a.options,f"{line['public_url']}/phone/answer?approval={token}",play=a.call.get("audio"),record=bool(a.call.get("audio")) and voice.listens())
                elif a and a.token==token:
                    here=base+self.path
                    mine=bool(a.call.get("audio"))  # keep the Voxtral voice for the whole call
                    if phone.confidence(form)<.5 and not form.get("Digits"):
                        # A doubtful transcription must not decide anything: ask again.
                        reply=phone.reply_twiml(UNCLEAR,a.options,here,play=phrase(base,UNCLEAR) if mine else None,record=mine and voice.listens())
                    else:
                        # Acknowledge at once; the model and the voice answer through /phone/result.
                        name=secrets.token_urlsafe(16)
                        turn=dict(done=threading.Event(),twiml=closed)
                        with LOCK:
                            TURNS[name]=turn
                            if len(TURNS)>64: TURNS.popitem(last=False)
                        threading.Thread(target=take_turn,args=(session,token,form,base,here,turn),daemon=True).start()
                        reply=phone.hold_twiml(HOLD,f"{base}/phone/result?turn={name}",play=phrase(base,HOLD) if mine else None)
        self.send(reply.encode(),kind="text/xml; charset=utf-8")

    def local_console(self):
        host = self.headers.get("Host", "")
        local = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        return host in local and self.headers.get("Origin") in {None, f"http://{host}"}

    def send_advisory(self, session, work):
        streaming = "application/x-ndjson" in self.headers.get("Accept", "")
        connected = True

        def emit(event):
            nonlocal connected
            if connected:
                try:
                    self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    connected = False

        if streaming:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        try:
            work((lambda text: emit({"type": "text", "text": text})) if streaming else None)
            status, data = 200, session.view()
        except Conflict:
            status, data = 409, session.view()
        except Exception as exc:
            status = 503
            data = {"error": f"Request interrupted ({type(exc).__name__}). Review the current state.",
                    "view": session.view()}
        if streaming:
            emit({"type": "result", "status": status, "data": data})
        else:
            return self.send(data, status)

    def do_POST(self):
        path,_,query=self.path.partition("?")
        if path in {"/phone/answer","/phone/prompt","/phone/result"}: return self.phone_hook(path,query)
        # Only the local, same-origin console may create/change a simulation.
        if not self.local_console():
            return self.send({},403)
        if self.headers.get_content_type()!="application/json": return self.send({},415)
        try:
            n=int(self.headers.get("Content-Length",0))
            if not 0<n<=4096: return self.send({},400)
            data=json.loads(self.rfile.read(n))
            if self.path == "/api/case14/call-request":
                status, result = CASE14_CALLS.request(data, start_call=start_case14_phone)
                return self.send(result, status)
            if self.path in {"/api/case14/start", "/api/case14/chat", "/api/case14/decision", "/api/case14/archive", "/api/case14/status"}:
                return self.live_case14(self.path.rsplit("/", 1)[1], data)
            if self.path=="/start":
                seed=int(data.get("seed") if data.get("seed") is not None else secrets.randbits(32))
                mode=data.get("mode","local")
                if mode not in {"local","mistral","manual"} or (mode=="mistral" and not mistral_available()): return self.send({},400)
                disk_mode = data.get("disk","off")
                if disk_mode not in {"on","off","random"}: return self.send({},400)
                sources = data.get("sources", ["electricity_15min"] if data.get("meter") else [])
                if not isinstance(sources, list) or any(not isinstance(key, str) or key not in SIGNALS for key in sources):
                    return self.send({},400)
                session = Session(seed, bool(data.get("incident")), mode, bool(data.get("stress", True)),
                                  tuple(dict.fromkeys(sources)), disk_mode)
                sid=secrets.token_urlsafe(16)
                with LOCK:
                    SESSIONS[sid]=session
                    if len(SESSIONS)>64:
                        old=SESSIONS.popitem(last=False)[1]
                        if old.approval: PENDING.pop(old.approval.token,None)
                return self.send(dict(id=sid,**session.view()))
            if self.path in {"/state","/report","/step","/rover","/agent","/monitor","/decision","/approve"}:
                with LOCK: session=SESSIONS.get(data["id"])
                if session is None: return self.send({},404)
                with session.lock:
                    if self.path == "/report":
                        if not session.supervisor: return self.send({"error":"Supervised shift required."},400)
                        return self.send(dict(version=1, session=session.agent_session_id, settings=session.settings,
                                              tick=session.w.index, approvals=session.supervisor.applied,
                                              impacts=session.view()["impacts"], forecasts=session.supervisor.scores))
                    if self.path == "/state": return self.send(session.view())
                    if self.path == "/approve":
                        if session.approval is None: return self.send({"error":"No approval is pending."},400)
                        if data.get("tick")!=session.w.index: return self.send(session.view(),409)
                        if not isinstance(data.get("key"),str): return self.send({"error":"Choose one of the options."},400)
                        session.resolve(data["key"],"dashboard")
                        return self.send(session.view())
                    if self.path in {"/monitor","/decision","/agent"}:
                        supervisor = session.supervisor
                        if supervisor is None:
                            return self.send({"error": "Select the supervised Mistral shift in Settings."},400)
                        if data.get("tick") != session.w.index:
                            return self.send(session.view(),409)
                        if self.path == "/monitor":
                            return self.send_advisory(session, lambda on_text: supervisor.monitor(
                                live_store, live_agent, on_text))
                        elif session.w.index >= session.w.end:
                            return self.send({"error":"Shift ended."},400)
                        else:
                            try:
                                if self.path == "/decision":
                                    supervisor.resolve(data.get("proposal"),data.get("action"))
                                else:
                                    msg = data.get("message")
                                    if not isinstance(msg,str) or not 1<=len(msg.strip())<=500:
                                        return self.send({"error":"Enter 1 to 500 characters."},400)
                                    msg = msg.strip()
                                    approval = re.fullmatch(r"approve(?: option)? ([12])", msg, re.I)
                                    if approval or msg.lower() == "dismiss":
                                        proposal = supervisor.proposal
                                        if not proposal or proposal["id"] != data.get("proposal"):
                                            raise Conflict("Proposal changed.")
                                        index = int(approval[1])-1 if approval else None
                                        if index is not None and index >= len(proposal["actions"]):
                                            raise Conflict("Option unavailable.")
                                        supervisor.resolve(proposal["id"], proposal["actions"][index] if approval else "dismiss")
                                    else:
                                        return self.send_advisory(session, lambda on_text: supervisor.advice(
                                            msg, on_text=on_text))
                            except Conflict:
                                return self.send(session.view(),409)
                            except Exception as exc:
                                return self.send({"error":f"Request interrupted ({type(exc).__name__}). Review the current state.", "view":session.view()},503)
                    elif self.path=="/rover":
                        rover=session.rover
                        if not rover: return self.send({"error":"Manual shift required."},400)
                        if data.get("tick")!=session.w.index or data.get("rev")!=rover.rev:
                            return self.send(session.view(),409)
                        if session.w.index>=session.w.end: return self.send({"error":"Shift ended."},400)
                        try: service=rover.command(data.get("command"))
                        except ValueError as exc: return self.send({"error":str(exc)},400)
                        if service:
                            session.w.online=rover.online()
                            session.step()
                            if data["command"] == "inspect":
                                zone = rover.zone
                                supply = ROWS[session.w.index]["supply"][zone]
                                rack = rover.racks[rover.target]
                                session.w.samples[zone] = (session.w.index, supply)
                                status = {"ok":"operational", "failed":"failed", "empty":"missing"}[rack.condition]
                                rover.message = f"Inspection CDZ{zone+1} · supply air {supply:.1f} °C · rack {status}."
                            session.logs.append(ROWS[session.w.index]["time"][11:16]+" · "+rover.message)
                    elif data.get("tick")==session.w.index:
                        if session.supervisor and session.supervisor.evaluated_tick != session.w.index:
                            return self.send({"error":"Complete or retry the current forecast first."},409)
                        session.step()
                    return self.send(session.view())
            self.send({},404)
        except (ValueError,KeyError,TypeError):
            self.send({},400)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",default=8765,type=int)
    args=parser.parse_args()
    ThreadingHTTPServer(("127.0.0.1",args.port),Handler).serve_forever()
