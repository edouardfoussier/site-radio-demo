from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "site-radio-3d/operations"))
    import case14_contact as contact
    import case14_live as live

    monkeypatch.setattr(live, "RUNS", {})
    dial = Mock(return_value="mock-call")
    cfg = {"public_url": "https://phone.example"}
    monkeypatch.setattr(contact.phone, "settings", lambda: cfg)
    monkeypatch.setattr(contact.phone, "place_call", dial)
    monkeypatch.setattr(contact, "tunnel_connected", Mock(return_value=True))
    calls = contact.OperatorCallHandoff(tmp_path / "calls.sqlite3")
    return contact, live, calls, cfg, dial


def test_call_idempotency_after_timeout_and_restart(app, monkeypatch):
    contact, _, calls, cfg, dial = app
    data = {"request_id": str(uuid4()), "line_id": 12, "run_id": None}
    dial.side_effect = contact.phone.PhoneError("timeout")
    for _ in range(2):
        status, reply = calls.request(data)
        assert (status, reply["status"]) == (502, "unconfirmed")
        calls = contact.OperatorCallHandoff(calls.journal)
    dial.assert_called_once()
    assert calls.request(dict(data, line_id=19))[0] == 409
    assert calls.request(dict(data, run_id="wrong"))[0] == 400
    assert calls.request(dict(data, phone="unexpected"))[0] == 400
    monkeypatch.setattr(contact.phone, "settings", lambda: None)
    assert calls.request(data)[1]["status"] == "not_connected"


def test_two_simultaneous_briefings_make_one_call_and_no_decision(app):
    _, live, calls, cfg, dial = app
    data = {"request_id": str(uuid4()), "line_id": 12, "run_id": None}
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(calls.request, [data, data]))
    assert calls.request(data)[1] == {"request_id": data["request_id"], "status": "already_requested", "interactive": False}
    dial.assert_called_once()
    token = parse_qs(urlsplit(dial.call_args.args[0]).query)["case14"][0]
    xml = ET.fromstring(calls.briefing_webhook(token, {"CallSid": "mock-call", "Digits": "2"},
                                               cfg["public_url"], Mock(return_value=None), signed=True))
    assert xml.find("Gather") is None and "line 12" in xml.findtext("Say")
    assert not live.RUNS


def test_tunnel_mismatch_can_be_fixed_before_dial(app):
    contact, _, calls, _, dial = app
    contact.tunnel_connected.side_effect = [False, True]
    data = {"request_id": str(uuid4()), "line_id": 12}
    assert calls.request(data)[1]["status"] == "tunnel_unavailable"
    dial.assert_not_called()
    assert calls.request(data)[1]["status"] == "requested"
    dial.assert_called_once()


def test_tunnel_probe_matches_only_this_instances_public_marker(monkeypatch):
    from io import BytesIO
    import json

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "site-radio-3d/operations"))
    import case14_contact as contact

    probe = Mock(side_effect=[BytesIO(b"<html>other service</html>"), BytesIO(b'{}'),
                              OSError("offline"), BytesIO(json.dumps(contact.HEALTH).encode())])
    monkeypatch.setattr(contact, "urlopen", probe)
    assert [contact.tunnel_connected("https://phone.example") for _ in range(4)] == [False, False, False, True]
    assert probe.call_args.args[0].full_url == "https://phone.example/phone/health"


def test_only_a_pending_run_on_the_requested_line_can_ring(app):
    _, live, calls, cfg, dial = app
    run = live.Consultation(19, "timestral", Mock(), Mock())
    run.recommendation = "postpone"
    live.remember(run)
    data = {"request_id": str(uuid4()), "line_id": 19, "run_id": run.id}
    start = Mock()
    assert calls.request(dict(data, line_id=12), start_call=start)[0] == 409
    assert calls.request(dict(data, run_id=str(uuid4())), start_call=start)[0] == 404
    run.mode = "persistence"
    assert calls.request(data, start_call=start)[0] == 409
    run.mode = "timestral"
    cfg["public_url"] = ""
    assert calls.request(data, start_call=start)[1]["status"] == "tunnel_unavailable"
    run.choice = "postpone"
    assert calls.request(data, start_call=start)[0] == 409
    start.assert_not_called()
    dial.assert_not_called()


def test_no_tunnel_delivers_briefing_without_enabling_phone_approval(app):
    _, _, calls, cfg, dial = app
    cfg["public_url"] = ""
    assert calls.request({"request_id": str(uuid4()), "line_id": 19})[1]["interactive"] is False
    assert dial.call_args.args[0].startswith("https://twimlets.com/")
