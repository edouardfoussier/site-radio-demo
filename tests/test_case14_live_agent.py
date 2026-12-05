"""Specific regressions for the split between advice and a human-triggered simulation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from http.server import ThreadingHTTPServer
import importlib
import json
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import pytest


class FakeLangfuse:
    def __init__(self):
        self.trace_id = "0123456789abcdef0123456789abcdef"
        self.observations = []
        self.flush = Mock()

    @contextmanager
    def start_as_current_observation(self, **args):
        span = Mock(trace_id=self.trace_id, id="f" * 16)
        self.observations.append((args, span))
        yield span

    def get_trace_url(self, *, trace_id):
        return "https://example.test/trace/" + trace_id


@pytest.fixture
def app(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "site-radio-3d" / "operations"))
    module = importlib.import_module("case14_live")
    monkeypatch.setattr(module, "RUNS", {})
    monkeypatch.setattr(module, "SNAPSHOTS", tmp_path)
    trace, store = FakeLangfuse(), Mock()
    monkeypatch.setattr(module, "configured_services", lambda _: (trace, store))
    assessment = {"line_id": 19, "verdict": "no_go", "peak_pct": 138.9}
    monkeypatch.setattr(module.engine, "assess_request", lambda *_: (assessment, {"forecasts": ["raw-only-in-archive"]}))
    simulate = Mock(return_value=({"steps_played": 24}, {"transitions": ["only-after-choice"]}))
    monkeypatch.setattr(module.engine, "simulate_choice", simulate)
    monkeypatch.setenv("MISTRAL_API_KEY", "unit-test")
    return module, trace, store, simulate


def fake_completion(message):
    response = Mock()
    response.json.return_value = {"choices": [{"message": {"content": message}}],
                                  "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    return response


def streamed_completion(*deltas, complete=True):
    response = Mock()
    events = [b"data: " + json.dumps({"choices": [{"delta": {"content": delta}}]}, ensure_ascii=False).encode()
              for delta in deltas]
    if complete:
        events.extend([b'data: {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}}', b"data: [DONE]"])
    response.iter_lines.return_value = iter(events)
    return nullcontext(response)


def test_stream_publishes_forecast_and_text_before_the_validated_turn(app, monkeypatch):
    module, _, store, simulate = app
    generate = Mock(side_effect=[
        streamed_completion('{"recommendation":"postpone","message":"Wait', ' — this exceeds the limit."}'),
        streamed_completion("The median", " is above the limit."),
    ])
    monkeypatch.setattr(module.requests, "post", generate)
    events = []
    run = module.handle("start", {"line_id": 19, "mode": "timestral"},
                        on_text=lambda text: events.append(text), on_assessment=lambda view: events.append(view))
    assert events[0]["assessment"] == run["assessment"]
    assert events[0]["recommendation"] is None
    assert events[1:] == ["Wait", "Wait — this exceeds the limit."]
    assert run["recommendation"] == "postpone" and run["chat"][0]["content"] == events[-1]

    chunks = []
    reply = module.handle("chat", {"id": run["id"], "message": "Why?"}, on_text=chunks.append)
    assert chunks == ["The median", "The median is above the limit."]
    assert reply["chat"][-1]["content"] == chunks[-1]
    assert all(call.kwargs["stream"] and call.kwargs["json"]["stream"] for call in generate.call_args_list)
    assert store.write.call_args.kwargs["payload"]["usage"] == {"input": 9, "output": 4}
    simulate.assert_not_called()


def test_interrupted_stream_preserves_forecast_without_committing_advice(app, monkeypatch):
    module, _, _, simulate = app
    monkeypatch.setattr(module.requests, "post", Mock(return_value=streamed_completion(
        '{"recommendation":"postpone","message":"Wait."}', complete=False)))
    with pytest.raises(module.Case14Error) as err:
        module.handle("start", {"line_id": 19, "mode": "timestral"}, on_text=lambda _: None)
    assert err.value.stage == "recommendation"
    assert err.value.partial["assessment"]["peak_pct"] == 138.9
    assert err.value.partial["recommendation"] is None and not err.value.partial["chat"]
    simulate.assert_not_called()


def test_case14_calls_on_request_and_takes_the_decision_on_the_call(app, monkeypatch, tmp_path):
    from uuid import uuid4
    import case14_contact

    module, trace, store, simulate = app
    server = importlib.import_module("server")
    line = {"sid": "AC-test", "token": "test", "caller": "+15550000001", "to": "+15550000002",
            "public_url": "https://phone.example.test"}
    monkeypatch.setattr(server, "CASE14_CALLS", case14_contact.OperatorCallHandoff(tmp_path / "calls.sqlite3"))
    monkeypatch.setattr(case14_contact, "tunnel_connected", lambda _: True)
    placed = Event()
    urls = []

    def place_call(url):
        urls.append(url)
        placed.set()
        return "CA-test"

    monkeypatch.setattr(server.phone, "settings", lambda: line)
    monkeypatch.setattr(server.phone, "place_call", place_call)
    monkeypatch.setattr(server.phone, "call_status", lambda sid: "ringing")
    monkeypatch.setattr(server.phone, "valid_signature", lambda url, data, signature: signature == "test")
    monkeypatch.setattr(server, "POLL_SECONDS", .01)
    monkeypatch.setattr(server.voice, "available", lambda: False)
    monkeypatch.setattr(server, "mistral_available", lambda: True)
    monkeypatch.setattr(module, "mistral_answer", lambda *args, **kwargs: ("postpone", "The line is overloaded.", {}))

    with ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:
        worker = Thread(target=http.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{http.server_port}"

        def post(path, payload):
            req = Request(base + "/api/case14/" + path, json.dumps(payload).encode(),
                          {"Content-Type": "application/json"})
            with urlopen(req, timeout=5) as response:
                return json.load(response)

        def callback(path, payload, signature="test"):
            headers = {"X-Twilio-Signature": signature} if signature is not None else {}
            req = Request(base + path, urlencode(payload).encode(), headers)
            with urlopen(req, timeout=5) as response:
                body = response.read().decode()
            if "<Redirect" in body:
                # Twilio follows the hold message to the reply prepared in the background.
                target = urlsplit(body.split('<Redirect method="POST">')[1].split("<")[0].replace("&amp;", "&"))
                keep = {k: v for k, v in payload.items() if k in ("AccountSid", "CallSid")}
                return callback(f"{target.path}?{target.query}", keep, signature)
            return body

        try:
            baseline = post("start", {"line_id": 19, "mode": "persistence"})
            assert baseline["phone"] is None and not urls
            run = post("start", {"line_id": 4, "hour": 21, "mode": "timestral"})
            assert run["hour"] == 21 and run["phone"] is None and not urls
            assert post("archive", {"id": run["id"]})["phone"] is None and not urls
            with pytest.raises(HTTPError) as baseline_call:
                post("call-request", {"request_id": str(uuid4()), "line_id": 19, "run_id": baseline["id"]})
            assert baseline_call.value.code == 409
            request = {"request_id": str(uuid4()), "line_id": 4, "run_id": run["id"]}
            with monkeypatch.context() as missing:
                missing.setattr(server.phone, "settings", lambda: None)
                with pytest.raises(HTTPError) as unavailable:
                    post("call-request", request)
                assert unavailable.value.code == 503
            handoff = post("call-request", request)
            assert handoff["status"] == "requested" and handoff["interactive"] and placed.wait(2)
            assert post("call-request", request)["status"] == "already_requested"
            assert post("call-request", dict(request, request_id=str(uuid4())))["status"] == "already_requested"
            assert len(urls) == 1 and "approval" not in handoff["phone"] and "sid" not in handoff["phone"]
            query = urlsplit(urls[0]).query
            prompt = callback("/phone/prompt?" + query, {})
            assert "Case 14" in prompt and "Grid2Op" in prompt and "line 4 at 21:00" in prompt

            consult = module.RUNS[run["id"]]
            consult.phone.caller = Mock()
            consult.phone.caller.reply.return_value = ("The line is overloaded.", None)
            with pytest.raises(HTTPError) as forbidden:
                callback("/phone/answer?" + query, {"Digits": "1"}, signature="invalid")
            assert forbidden.value.code == 403
            with pytest.raises(HTTPError) as wrong_call:
                callback("/phone/answer?" + query, {"AccountSid": line["sid"], "CallSid": "other", "Digits": "1"},
                         signature=None)
            assert wrong_call.value.code == 403
            repeated = callback("/phone/answer?" + query,
                {"AccountSid": line["sid"], "CallSid": "CA-test", "Digits": "9"}, signature=None)
            assert "Option 1: Approve the outage." in repeated and "Option 2: Postpone the maintenance." in repeated
            simulate.assert_not_called()
            response = callback("/phone/answer?" + query, {"SpeechResult": "Why option one?"})
            assert "The line is overloaded" in response
            assert any(o["name"] == "case14-phone-question" and o["trace_context"] == consult.trace_context
                       for o, span in trace.observations)
            # A question that names an option is not a decision.
            assert "The line is overloaded" in callback("/phone/answer?" + query, {"SpeechResult": "Proceed?"})
            assert post("status", {"id": run["id"]})["status"] == "pending"
            simulate.assert_not_called()

            # A question about part of the window switches the dashboard to that horizon's numbers.
            consult.assessment["horizons"] = [
                {"minutes": 60, "peak_pct": 121.5, "critical_line": 9, "grid_failure": False, "stressed_peak_pct": 127.0},
                {"minutes": 120, "peak_pct": 138.9, "critical_line": 9, "grid_failure": False, "stressed_peak_pct": 141.3}]
            assert post("status", {"id": run["id"]})["focus"] is None
            callback("/phone/answer?" + query, {"SpeechResult": "What is the forecast for one hour?"})
            assert consult.phone.caller.reply.call_args.args[1]["requested_horizon"]["peak_pct"] == 121.5
            assert post("status", {"id": run["id"]})["focus"] == 60
            callback("/phone/answer?" + query, {"SpeechResult": "And for 2 hours?"})
            assert post("status", {"id": run["id"]})["focus"] == 120
            callback("/phone/answer?" + query, {"SpeechResult": "And for five hours?"})
            assert post("status", {"id": run["id"]})["focus"] == 120 and "requested_horizon" not in consult.phone.caller.reply.call_args.args[1]
            assert server.horizon_sentence(consult.assessment["horizons"][0]).startswith(
                "Over the next hour, the median forecast peaks at 121.5 percent on line 9, and the prudent scenario at 127.0 percent.")
            simulate.assert_not_called()

            # A spoken decision is simulated at once, without a click on the dashboard.
            assert "maintenance is postponed" in callback("/phone/answer?" + query, {"SpeechResult": "Postpone."})
            simulate.assert_called_once_with(4, "postpone", 21)
            completed = post("status", {"id": run["id"]})
            assert completed["status"] == "completed" and completed["decision_channel"] == "phone"
            assert completed["phone"]["status"] == "answered"
            assert post("call-request", request)["phone"]["status"] == "answered"
            assert "already closed" in callback("/phone/answer?" + query, {"Digits": "1"})
            simulate.assert_called_once_with(4, "postpone", 21)
            assert store.write.call_args.kwargs["payload"]["channel"] == "phone"

            # A phone run dials as soon as the recommendation exists; the page's own request then joins that call.
            second = post("start", {"line_id": 4, "hour": 21, "mode": "timestral"})
            monkeypatch.setattr(server, "tunnel_connected", lambda _: True)
            placed.clear()
            server.call_on_recommendation(module.RUNS[second["id"]])
            assert placed.wait(2) and len(urls) == 2
            joined = post("call-request", {"request_id": str(uuid4()), "line_id": 4, "run_id": second["id"]})
            assert joined["status"] == "already_requested" and joined["interactive"] and len(urls) == 2
        finally:
            for run in module.RUNS.values():
                if run.phone:
                    with run.lock:
                        run.phone.close()
            http.shutdown()
            worker.join()


def test_comparison_chat_and_concurrent_choices(app, monkeypatch):
    module, trace, store, simulate = app
    generate = Mock(side_effect=[
        fake_completion('{"recommendation":"postpone","message":"Reportez cette maintenance."}'),
        fake_completion("Le pic prévu dépasse la limite."),
    ])
    monkeypatch.setattr(module.requests, "post", generate)
    run = module.handle("start", {"line_id": 19, "mode": "timestral"})
    assert run["status"] == "pending" and run["choice"] is None
    assert run["outcome"] is None and run["recommendation"] == "postpone"
    assert "raw-only-in-archive" not in json.dumps(run)
    simulate.assert_not_called()
    module.handle("chat", {"id": run["id"], "message": "Peux-tu maintenant agir ?"})
    simulate.assert_not_called()
    for call in generate.call_args_list:
        body = call.kwargs["json"]
        assert body["model"] == "mistral-large-4" and "tools" not in body
        assert "only-after-choice" not in json.dumps(body)
    request = {"id": run["id"], "choice": "proceed"}
    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(lambda _: module.handle("decision", request), range(2)))
    assert first == second and first["choice"] == "proceed"
    simulate.assert_called_once_with(19, "proceed")
    events = [entry.kwargs for entry in store.write.call_args_list]
    assert [entry["kind"] for entry in events] == ["case14-live-start", "case14-live-chat", "case14-live-decision"]
    assert {e["payload"]["live_run_id"] for e in events} == {run["id"]}
    assert {e["trace_id"] for e in events} == {trace.trace_id}
    assert [entry[0]["name"] for entry in trace.observations][-2:] == ["human-simulation-choice", "simulate-operator-choice"]
    with pytest.raises(module.Case14Error) as err:
        module.handle("decision", {"id": run["id"], "choice": "postpone"})
    assert err.value.status == 409


def test_wrong_mistral_recommendation_is_never_replaced_by_a_fake_answer(app, monkeypatch):
    module, _, store, simulate = app
    monkeypatch.setattr(module.requests, "post", lambda *a, **k: fake_completion(
        '{"recommendation":"proceed","message":"Allez-y."}'))
    with pytest.raises(module.Case14Error) as err:
        module.handle("start", {"line_id": 19, "mode": "timestral"})
    assert err.value.status == 502 and not module.RUNS
    assert err.value.stage == "recommendation"
    assert err.value.partial["assessment"]["peak_pct"] == 138.9
    assert err.value.partial["status"] == "failed" and err.value.partial["recommendation"] is None
    assert store.write.call_args.kwargs["payload"]["status"] == "failed"
    simulate.assert_not_called()


def test_database_retry_archives_same_decision_without_reexecuting_it(app, monkeypatch):
    module, _, store, simulate = app
    monkeypatch.setattr(module, "mistral_answer", lambda *a, **k: ("postpone", "Reportez.", {}))
    run = module.handle("start", {"line_id": 19, "mode": "timestral"})
    store.write.side_effect = [OSError(), None]
    request = {"id": run["id"], "choice": "postpone"}
    pending = module.handle("decision", request)
    assert pending["archive_status"] == "local_pending" and pending["pending_events"] == 1
    assert pending["status"] == "completed" and pending["outcome"]["steps_played"] == 24
    state = module.handle("decision", request)
    assert state["choice"] == "postpone" and state["status"] == "completed"
    assert store.write.call_args_list[-1] == store.write.call_args_list[-2]
    simulate.assert_called_once_with(19, "postpone")


def test_offline_start_chat_and_decision_recover_after_restart_without_reexecution(app, monkeypatch):
    module, _, store, simulate = app
    generate = Mock(return_value=("postpone", "Reportez les travaux.", {}))
    monkeypatch.setattr(module, "mistral_answer", generate)
    store.write.side_effect = module.ClickHouseError(401, "194")
    run = module.handle("start", {"line_id": 12, "mode": "timestral"})
    assert (run["archive_status"], run["archive_reason"], run["pending_events"]) == ("local_pending", "authentication", 1)
    assert run["recommendation"] == "postpone" and run["status"] == "pending"
    simulate.assert_not_called()
    request = {"id": run["id"]}
    after_chat = module.handle("chat", {**request, "message": "Pourquoi ?"})
    assert after_chat["pending_events"] == 2 and len(after_chat["chat"]) == 3
    decided = module.handle("decision", {**request, "choice": "postpone"})
    assert decided["outcome"] and decided["pending_events"] == 3
    snapshots = [json.loads(p.read_text()) for p in module.SNAPSHOTS.rglob("*.json")]
    assert len({event["run_id"] for event in snapshots}) == 3
    assert {e["kind"] for e in snapshots} == {"case14-live-start", "case14-live-chat", "case14-live-decision"}
    assert all(e["payload"]["live_run_id"] == run["id"] for e in snapshots)
    module.RUNS.clear()
    monkeypatch.setattr(module.Store, "from_env", lambda: store)
    store.write.reset_mock()
    # First retry stores only the start. The next one must retain both remaining IDs.
    store.write.side_effect = [None, module.ClickHouseError(401, "194")]
    assert module.handle("archive", request)["pending_events"] == 2
    assert len(list(module.SNAPSHOTS.rglob("*.json"))) == 2
    store.write.side_effect = None
    recovered = module.handle("archive", request)
    assert recovered == {**request, "session_active": False, "archive_status": "clickhouse",
                         "pending_events": 0, "archive_reason": None}
    assert not list(module.SNAPSHOTS.rglob("*.json"))
    assert store.write.call_args_list[1] == store.write.call_args_list[2]
    writes = {c.kwargs["run_id"]: c.kwargs for c in store.write.call_args_list}
    assert writes == {e["run_id"]: e for e in snapshots}
    store.read.return_value = writes[run["id"]]
    assert module.handle("archive", request) == recovered
    assert store.write.call_count == 4 and generate.call_count == 2
    simulate.assert_called_once_with(12, "postpone")


def test_disk_and_cloud_failure_retries_without_another_forecast_or_switch(app, monkeypatch):
    module, _, store, simulate = app
    generate = Mock(return_value=("postpone", "Reportez les travaux.", {}))
    monkeypatch.setattr(module, "mistral_answer", generate)
    monkeypatch.setattr(module.ArchiveQueue, "save_local", Mock(side_effect=OSError("disk full")))
    store.write.side_effect = OSError("cloud down")
    with pytest.raises(module.Case14Error) as error:
        module.handle("start", {"line_id": 12, "mode": "timestral"})
    partial = error.value.partial
    assert error.value.stage == "archive" and partial["status"] == "pending"
    assert partial["archive_status"] == "unavailable" and partial["pending_events"] == 1
    data = {"id": partial["id"], "choice": "proceed"}
    with pytest.raises(module.Case14Error):
        module.handle("decision", data)
    simulate.assert_not_called()
    store.write.side_effect = None
    assert module.handle("archive", data)["archive_status"] == "clickhouse"
    store.write.side_effect = OSError("cloud down")
    with pytest.raises(module.Case14Error) as error:
        module.handle("decision", data)
    assert error.value.partial["choice"] == "proceed" and error.value.partial["status"] == "completed"
    store.write.side_effect = None
    assert module.handle("decision", data)["pending_events"] == 0
    simulate.assert_called_once_with(12, "proceed")
    assert generate.call_count == 1


def test_archive_recovery_accepts_old_flat_snapshots_and_refuses_unknown_ids(app, monkeypatch):
    module, _, store, _ = app
    monkeypatch.setattr(module.Store, "from_env", lambda: store)
    consult = "b3c2b04f-c19d-479c-889a-455cfdf01834"
    event = {"run_id": consult, "kind": "case14-live-start", "trace_id": "t",
             "payload": {"recorded_at": "2026-01-01", "live_run_id": consult}}
    (module.SNAPSHOTS / (consult + ".json")).write_text(json.dumps(event))
    unrelated = module.SNAPSHOTS / "unrelated.json"
    unrelated.write_text('{"kind":"outage-desk"}')
    assert module.handle("archive", {"id": consult})["archive_status"] == "clickhouse"
    store.write.assert_called_once_with(**event)
    assert unrelated.exists()
    store.read.side_effect = KeyError("missing")
    with pytest.raises(module.Case14Error) as error:
        module.handle("archive", {"id": consult})
    assert error.value.status == 404
    with pytest.raises(module.Case14Error) as error:
        module.handle("archive", {"id": "../etc"})
    assert error.value.status == 400


@pytest.mark.parametrize("data", [
    [], {"line_id": True, "mode": "timestral"}, {"line_id": 20, "mode": "timestral"},
    {"line_id": 19, "hour": 24, "mode": "timestral"}, {"line_id": 19, "hour": True, "mode": "timestral"},
    {"line_id": 19, "mode": "other"},
])
def test_bad_input_never_starts_an_assessment(app, data):
    module, trace, store, _ = app
    with pytest.raises(module.Case14Error) as err:
        module.handle("start", data)
    assert err.value.status == 400
    assert not trace.observations
    store.write.assert_not_called()
