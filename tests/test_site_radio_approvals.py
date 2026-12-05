"""Site Radio: gated actions wait for the operator, on the dashboard or by phone."""
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "site-radio-3d/operations"))

import approvals  # noqa: E402
import phone  # noqa: E402
import server  # noqa: E402
import voice  # noqa: E402

LINE = dict(sid="AC1", token="secret", caller="+15550000001", to="+33612345678",
            public_url="https://tunnel.example")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """A developer's .env must not send these tests to Mistral."""
    monkeypatch.setattr(voice, "available", lambda: False)
    monkeypatch.setattr(server, "mistral_available", lambda: False)


@pytest.fixture
def no_phone(monkeypatch):
    monkeypatch.setattr(phone, "settings", lambda: None)


@pytest.fixture
def calls(monkeypatch):
    placed = []
    monkeypatch.setattr(phone, "settings", lambda: LINE)
    monkeypatch.setattr(phone, "valid_signature", lambda url, form, signature: signature == "good")
    monkeypatch.setattr(phone, "place_call", lambda url: placed.append(url) or "CA1")
    monkeypatch.setattr(phone, "call_status", lambda sid: "ringing")
    monkeypatch.setattr(server, "POLL_SECONDS", .01)
    return placed


def pending_session():
    """Seed 7 opens on an idle hall: the local planner wants to suspend servers, which is gated."""
    session = server.Session(7, False, "local")
    for _ in range(30):
        if session.approval:
            return session
        session.step()
    raise AssertionError("no approval was requested")


def wait_for(condition):
    deadline = time.time() + 2
    while not condition() and time.time() < deadline:
        time.sleep(.01)
    assert condition()


def test_gated_action_is_held_until_the_operator_approves(no_phone):
    session = pending_session()
    a, tick = session.approval, session.w.index
    assert a.proposed == "mettre_en_veille" and session.w.pending == 0
    assert [o["key"] for o in a.options] == [str(n + 1) for n in range(len(a.options))]
    assert a.options[-1]["tool"] == "maintenir" and "admission_normale" not in {o["tool"] for o in a.options}
    assert a.options[0]["recommended"] and "Forecast over 15 minutes" in a.options[0]["detail"]
    view = session.view()["approval"]
    assert view["call"] == dict(status="off", to=None, error=None) and "token" not in view

    session.step()
    assert session.w.index == tick  # the shift waits

    session.resolve("1", "dashboard")
    assert session.w.pending == -18 and session.approval is None and not server.PENDING
    assert session.latest["name"] == "mettre_en_veille" and "approved" in session.latest["reason"]
    session.step()
    assert session.w.index == tick + 1


def test_declined_action_is_not_proposed_again_for_an_hour(no_phone):
    session = pending_session()
    tick = session.w.index
    spoken = session.resolve(session.approval.options[-1]["key"], "dashboard")
    assert spoken.startswith("Understood") and session.w.pending == 0 and session.w.online == 108
    for _ in range(approvals.COOLDOWN):
        session.step()
        assert session.approval is None
    assert session.w.index == tick + approvals.COOLDOWN
    with pytest.raises(ValueError):
        session.resolve("1", "dashboard")


def test_briefing_explains_the_situation_and_the_model(no_phone):
    a = pending_session().approval
    text = approvals.briefing(a)
    assert "Suspend 18 idle servers" in text and "maintenir" in a.reason
    assert "versus 1.90 for keep the current policy" in text and "maintenir" not in text
    assert "hall model" in text and a.time[11:16] in text


@pytest.mark.parametrize("speech, tool", [
    ("Yes, go ahead.", "mettre_en_veille"),
    ("Okay, approved", "mettre_en_veille"),
    ("Suspend them", "mettre_en_veille"),
    ("No, leave it as it is", "maintenir"),
    ("Don't suspend anything", "maintenir"),
    ("I do not approve", "maintenir"),
    ("Keep the current policy", "maintenir"),
    ("Limit admissions instead", "limiter_50"),
    ("No, limit admissions", "limiter_50"),
    ("What is the weather like", None),
    ("", None),
])
def test_spoken_answers_are_understood(no_phone, speech, tool):
    a = pending_session().approval
    key = approvals.understand(speech, a)
    assert (a.tool(key) if key else None) == tool


@pytest.fixture
def site():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()
    server.SESSIONS.clear()
    server.PENDING.clear()


def post(url, body, headers):
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def post_json(site, path, data):
    status, body = post(site + path, json.dumps(data).encode(), {"Content-Type": "application/json"})
    return status, json.loads(body)


def hook(site, path, form, signature="good", follow=True):
    """Post a Twilio webhook. Like Twilio, follow the redirect from the hold message to the real reply."""
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if signature is not None:
        headers["X-Twilio-Signature"] = signature
    status, body = post(site + path, urllib.parse.urlencode(form).encode(), headers)
    while follow and status == 200 and "<Redirect" in body:
        target = urllib.parse.urlsplit(ET.fromstring(body).find("Redirect").text)
        keep = {k: v for k, v in form.items() if k in ("AccountSid", "CallSid")}
        status, body = post(f"{site}{target.path}?{target.query}", urllib.parse.urlencode(keep).encode(), headers)
    return status, body


def start(site):
    status, view = post_json(site, "/start", dict(seed=7, mode="local", disk="off"))
    assert status == 200
    while not view["approval"]:
        status, view = post_json(site, "/step", dict(id=view_id(view, site), tick=view["state"]["tick"]))
    return view


def view_id(view, site):
    view.setdefault("id", next(reversed(server.SESSIONS)))
    return view["id"]


def test_dashboard_can_poll_and_answer(site, no_phone):
    view = start(site)
    sid, tick = view_id(view, site), view["state"]["tick"]
    assert post_json(site, "/step", dict(id=sid, tick=tick))[1]["state"]["tick"] == tick
    assert post_json(site, "/state", dict(id=sid))[1]["approval"]["proposed"] == "mettre_en_veille"
    assert post_json(site, "/approve", dict(id=sid, tick=tick, key="9"))[0] == 400
    status, after = post_json(site, "/approve", dict(id=sid, tick=tick, key="1"))
    assert status == 200 and after["approval"] is None and after["state"]["pending"] == -18
    assert post_json(site, "/approve", dict(id=sid, tick=tick, key="1"))[0] == 400


def test_phone_call_briefs_the_operator_and_applies_the_answer(site, calls):
    view = start(site)
    assert view["approval"]["call"]["to"] == phone.masked(LINE["to"])
    wait_for(lambda: calls)
    token = next(iter(server.PENDING))
    assert calls == [f"https://tunnel.example/phone/prompt?approval={token}"]
    assert hook(site, f"/phone/prompt?approval={token}", {}, signature="forged")[0] == 403
    status, twiml = hook(site, f"/phone/prompt?approval={token}", dict(CallStatus="in-progress"))
    gather = ET.fromstring(twiml).find("Gather")
    assert status == 200 and gather.get("action") == f"https://tunnel.example/phone/answer?approval={token}"
    said = " ".join(node.text for node in ET.fromstring(twiml).iter("Say"))
    assert "I need your approval" in said and "Option 1" in said and "Keep the current policy" in said

    answer = f"/phone/answer?approval={token}"
    assert hook(site, answer, dict(Digits="1"), signature="forged")[0] == 403
    # Trial accounts send unsigned webhooks: the account id and the approval token admit them.
    assert hook(site, answer, dict(Digits="1"), signature=None)[0] == 403
    assert hook(site, answer, dict(Digits="1", AccountSid="AC-other"), signature=None)[0] == 403
    assert "already closed" in hook(site, "/phone/answer?approval=guess", dict(Digits="1", AccountSid="AC1"), signature=None)[1]
    status, again = hook(site, answer, dict(Digits="9", AccountSid="AC1"), signature=None)
    assert status == 200 and ET.fromstring(again).find("Gather") is not None
    assert server.PENDING

    sid = view_id(view, site)
    wait_for(lambda: post_json(site, "/state", dict(id=sid))[1]["approval"]["call"]["status"] == "ringing")
    assert post_json(site, "/state", dict(id=sid))[1]["approval"]["call"]["status"] == "ringing"

    status, again = hook(site, answer, dict(Digits="9"))
    assert status == 200 and ET.fromstring(again).find("Gather") is not None

    status, again = hook(site, answer, dict(SpeechResult="Hmm, what time is it?"))
    assert "did not understand" in again and server.PENDING

    status, reply = hook(site, answer, dict(SpeechResult="Yes, go ahead.", Confidence="0.9"))
    assert status == 200 and "Approved" in ET.fromstring(reply).find("Say").text
    after = post_json(site, "/state", dict(id=sid))[1]
    assert after["approval"] is None and after["state"]["pending"] == -18
    assert "by phone" in after["latest"]["reason"]
    assert "already closed" in hook(site, answer, dict(Digits="1"))[1]


def test_failed_call_falls_back_to_the_dashboard(site, calls, monkeypatch):
    def refuse(url):
        raise phone.PhoneError("Twilio refused the call (HTTP 401).")
    monkeypatch.setattr(phone, "place_call", refuse)
    view = start(site)
    sid = view_id(view, site)
    wait_for(lambda: post_json(site, "/state", dict(id=sid))[1]["approval"]["call"]["status"] == "failed")
    call = post_json(site, "/state", dict(id=sid))[1]["approval"]["call"]
    assert "401" in call["error"]
    assert post_json(site, "/approve", dict(id=sid, tick=view["state"]["tick"], key="1"))[1]["approval"] is None


def test_without_a_public_url_the_call_only_briefs(site, calls, monkeypatch):
    monkeypatch.setattr(phone, "settings", lambda: dict(LINE, public_url=""))
    monkeypatch.setattr(phone, "call_status", lambda sid: "completed")
    view = start(site)
    sid = view_id(view, site)
    wait_for(lambda: post_json(site, "/state", dict(id=sid))[1]["approval"]["call"]["status"] == "completed")
    assert calls[0].startswith("https://twimlets.com/echo?Twiml=") and "decide%20on%20the%20dashboard" in calls[0]
    token = next(iter(server.PENDING))
    assert hook(site, f"/phone/answer?approval={token}", dict(Digits="1"))[0] == 403
    assert post_json(site, "/approve", dict(id=sid, tick=view["state"]["tick"], key="1"))[1]["approval"] is None


def test_operator_can_question_the_agent_before_deciding(site, calls, monkeypatch):
    heard = []

    class Caller:
        def reply(self, briefing, state, options, dialogue, speech):
            heard.append((speech, list(dialogue)))
            if "why" in speech.lower():
                return "Because the hall is half idle. How do you want to proceed?", None
            return "Approved.", "1"

    monkeypatch.setattr(server, "mistral_available", lambda: True)
    view = start(site)
    sid = view_id(view, site)
    server.SESSIONS[sid].caller = Caller()
    answer = f"/phone/answer?approval={next(iter(server.PENDING))}"

    status, reply = hook(site, answer, dict(SpeechResult="Why not wait ten minutes?"))
    root = ET.fromstring(reply)
    # The agent speaks first and listens afterwards, so its own voice is never taken for an answer.
    assert status == 200 and root.find("Say").text.startswith("Because the hall is half idle")
    assert [n.tag for n in root][:2] == ["Say", "Gather"] and not list(root.find("Gather"))
    assert server.PENDING  # a question is not a refusal
    talk = post_json(site, "/state", dict(id=sid))[1]["approval"]["dialogue"]
    assert talk == [dict(operator="Why not wait ten minutes?", agent="Because the hall is half idle. How do you want to proceed?")]

    status, reply = hook(site, answer, dict(SpeechResult="Fine, do it."))
    assert "Approved" in ET.fromstring(reply).find("Say").text and heard[1][1] == talk
    assert post_json(site, "/state", dict(id=sid))[1]["state"]["pending"] == -18

    # A model failure falls back to keywords; a keypad digit never reaches the model.
    view = start(site)
    sid = view_id(view, site)

    class Broken:
        def reply(self, *args):
            raise TimeoutError

    server.SESSIONS[sid].caller = Broken()
    answer = f"/phone/answer?approval={next(iter(server.PENDING))}"
    assert "Understood" in hook(site, answer, dict(SpeechResult="No, leave it."))[1]


def test_with_voxtral_the_agent_speaks_and_listens_in_its_own_voice(site, calls, monkeypatch):
    said = []
    monkeypatch.delenv("SITE_RADIO_LISTEN", raising=False)
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setattr(voice, "speak", lambda text, timeout=8: said.append(text) or f"mp3:{len(said)}".encode())
    monkeypatch.setattr(phone, "fetch_recording", lambda url: url.encode())
    monkeypatch.setattr(voice, "transcribe", lambda audio: {b"https://api.twilio.com/r1": "Hmm, what was that?",
                                                           b"https://api.twilio.com/r2": "Yes, go ahead."}[audio])
    view = start(site)
    sid = view_id(view, site)
    wait_for(lambda: calls)
    assert "I need your approval" in said[0] and "Option 1" in said[0] and "ask me a question" in said[0]
    token = next(iter(server.PENDING))

    root = ET.fromstring(hook(site, f"/phone/prompt?approval={token}", {})[1])
    play, record = root.find("Play").text, root.find("Record")
    assert play.startswith("https://tunnel.example/phone/audio/") and root.find("Gather") is None
    assert record.get("action") == f"https://tunnel.example/phone/answer?approval={token}"
    with urllib.request.urlopen(site + play.removeprefix("https://tunnel.example"), timeout=5) as audio:
        assert audio.read() == b"mp3:1" and audio.headers["Content-Type"] == "audio/mpeg"
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(site + "/phone/audio/unknown.mp3", timeout=5)

    answer = f"/phone/answer?approval={token}"
    root = ET.fromstring(hook(site, answer, dict(RecordingUrl="https://api.twilio.com/r1", Digits="hangup"))[1])
    assert server.PENDING  # a hang-up is not an answer and is not transcribed
    root = ET.fromstring(hook(site, answer, dict(RecordingUrl="https://api.twilio.com/r1"))[1])
    assert "did not understand" in said[-1] and root.find("Play") is not None and root.find("Record") is not None

    root = ET.fromstring(hook(site, answer, dict(RecordingUrl="https://api.twilio.com/r2"))[1])
    assert said[-1].startswith("Approved") and root.find("Play") is not None and root.find("Record") is None
    after = post_json(site, "/state", dict(id=sid))[1]
    assert after["approval"] is None and after["state"]["pending"] == -18

    # The keypad still works while recording, and a synthesis failure falls back to Twilio's voice.
    def mute(text, timeout=8):
        raise voice.VoiceError("down")
    monkeypatch.setattr(voice, "speak", mute)
    calls.clear()
    view = start(site)
    wait_for(lambda: calls)
    token = next(iter(server.PENDING))
    assert ET.fromstring(hook(site, f"/phone/prompt?approval={token}", {})[1]).find("Gather") is not None
    reply = hook(site, f"/phone/answer?approval={token}", dict(RecordingUrl="https://api.twilio.com/r1", Digits="1"))[1]
    assert "Approved" in ET.fromstring(reply).find("Say").text


def test_twilio_can_listen_while_voxtral_speaks(site, calls, monkeypatch):
    monkeypatch.setenv("SITE_RADIO_LISTEN", "twilio")
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setattr(voice, "speak", lambda text, timeout=8: b"mp3")
    start(site)
    wait_for(lambda: calls)
    token = next(iter(server.PENDING))
    root = ET.fromstring(hook(site, f"/phone/prompt?approval={token}", {})[1])
    assert root.find("Play") is not None and root.find("Gather") is not None and root.find("Record") is None
    root = ET.fromstring(hook(site, f"/phone/answer?approval={token}", dict(SpeechResult="Yes, go ahead."))[1])
    assert root.find("Play") is not None and not server.PENDING


class Store:
    def forecast(self, session, trace, tick, timestamp, zone, span):
        row = server.ROWS[tick]
        series = {tag: [dict(step=i, q10=value - 1, q50=value, q90=value + 1) for i in (1, 2, 3)]
                  for tag, value in [(f"CDZ{zone}", row["ret"][zone - 1]), ("arrivals", row["arrivals"])]}
        return dict(model="test", time=timestamp, cutoff=tick, zone=zone, signals=series)

    def event(self, *args):
        pass


class Advisor:
    tokens, client, cost_usd = {}, None, None

    def __init__(self):
        self.executed = []

    def span(self, *args):
        return nullcontext()

    def score(self, *args):
        pass

    def advise(self, state, choices, events, message, history):
        return "CDZ2 is warming. Inspect the cooling unit.", ["inspecter_cdz2", "devier_cdz2"], 2

    def approved(self, world, action, permitted):
        self.executed.append(action)
        server.execute(world, action, permitted)
        return dict(action=action)


def supervised():
    session, agent = server.Session(0, True, "mistral", False), Advisor()
    monitor = lambda: session.supervisor.monitor(Store, lambda: agent)
    monitor()
    assert not session.supervisor.error and session.supervisor.proposal
    return session, agent, monitor


def test_supervised_proposal_phones_the_operator_and_the_answer_goes_through_the_supervisor(site, calls):
    session, agent, monitor = supervised()
    a = session.view()["approval"]
    assert [o["tool"] for o in a["options"]] == ["inspecter_cdz2", "devier_cdz2", "dismiss"]
    assert a["reason"].startswith("CDZ2 is warming") and not a["blocking"]
    wait_for(lambda: calls)
    token = next(iter(server.PENDING))
    said = " ".join(n.text for n in ET.fromstring(hook(site, f"/phone/prompt?approval={token}", {})[1]).iter("Say"))
    assert "CDZ2 is warming" in said and "Option 3: Dismiss the proposal" in said

    reply = hook(site, f"/phone/answer?approval={token}", dict(SpeechResult="Yes, go ahead."))[1]
    assert "Approved" in reply and agent.executed == ["inspecter_cdz2"]
    assert session.supervisor.status == "Action applied" and session.view()["approval"] is None
    assert session.supervisor.applied[0]["action"] == "inspecter_cdz2" and not server.PENDING


def test_supervised_phone_request_follows_the_proposal(site, calls):
    # Decided on the dashboard: the phone request closes.
    session, agent, monitor = supervised()
    session.view()
    token = next(iter(server.PENDING))
    session.supervisor.resolve(session.supervisor.proposal["id"], "dismiss")
    assert session.view()["approval"] is None and not server.PENDING
    assert "already closed" in hook(site, f"/phone/answer?approval={token}", dict(Digits="1"))[1] and not agent.executed

    # A refusal by phone dismisses the proposal.
    session, agent, monitor = supervised()
    session.view()
    token = next(iter(server.PENDING))
    assert "Understood" in hook(site, f"/phone/answer?approval={token}", dict(SpeechResult="No, leave it."))[1]
    assert session.supervisor.status == "Dismissed" and not agent.executed

    # The shift moves on: the proposal expires and so does the phone request.
    session, agent, monitor = supervised()
    tick = session.view()["state"]["tick"]
    session.step()
    assert session.w.index == tick + 1 and session.view()["approval"] is None and not server.PENDING


def test_case14_public_health_and_authenticated_briefing(site, monkeypatch, tmp_path):
    import base64
    import hashlib
    import hmac
    from uuid import uuid4
    from case14_contact import OperatorCallHandoff

    monkeypatch.setattr(server, "CASE14_CALLS", OperatorCallHandoff(tmp_path / "calls.sqlite3"))
    monkeypatch.setattr(phone, "settings", lambda: {**LINE, "public_url": site})
    urls = []
    monkeypatch.setattr(phone, "place_call", lambda url: urls.append(url) or "CA1")
    with urllib.request.urlopen(site + "/phone/health") as response:
        assert json.load(response) == server.HEALTH
    request = {"line_id": 12, "request_id": str(uuid4())}
    assert post_json(site, "/api/case14/call-request", request)[1]["status"] == "requested"
    path = urls[0][len(site):]
    form = {"AccountSid": LINE["sid"], "CallSid": "CA1"}
    payload = urls[0] + "".join(key + form[key] for key in sorted(form))
    signature = base64.b64encode(hmac.new(LINE["token"].encode(), payload.encode(), hashlib.sha1).digest()).decode()
    assert hook(site, path, form, signature="invalid")[0] == 403
    assert hook(site, path, {**form, "AccountSid": "other"}, signature=None)[0] == 403
    status, reply = hook(site, path, form, signature=signature)
    assert status == 200 and "line 12" in ET.fromstring(reply).findtext("Say")
    assert "line 12" in hook(site, path, form, signature=None)[1]


def test_operator_turn_is_acknowledged_at_once_and_answered_after_a_redirect(site, calls):
    start(site)
    wait_for(lambda: calls)
    token = next(iter(server.PENDING))
    status, held = hook(site, f"/phone/answer?approval={token}", dict(Digits="1"), follow=False)
    root = ET.fromstring(held)
    assert status == 200 and root.find("Say").text == server.HOLD and "/phone/result?turn=" in root.find("Redirect").text
    assert root.find("Gather") is None


def test_doubtful_transcription_decides_nothing(site, calls):
    start(site)
    wait_for(lambda: calls)
    token = next(iter(server.PENDING))
    status, reply = hook(site, f"/phone/answer?approval={token}", dict(SpeechResult="Yes.", Confidence="0.2"))
    assert status == 200 and "did not catch that" in reply and server.PENDING
