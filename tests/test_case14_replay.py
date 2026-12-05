"""The recorded Site Radio demo must keep each decision paired with its evidence."""
from importlib import import_module
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest


case14 = import_module("site-radio-3d.operations.case14")

LINE_19 = "f013ac95-974b-41db-b610-5b534cabf732"
LINE_12 = "cef5637d-3303-46bc-a4d3-965611301a96"
TRACE_19 = "0509e7b02aff33a4c2dfdf367bdc5616"
TRACE_12 = "fafe003acad9bb2c3f7c912301e9c189"
TRACE_BASE = "https://cloud.langfuse.com/project/cmxacur390aqxad0j545yb8p0/traces/"


def archived_row(line, run_id, trace_id, executed, peaks):
    """Use the archive schema, including fields that should stay on the server."""
    decision = "go" if executed else "no_go"
    intervals = 24
    timestamp = "2019-01-07T06:00:00" if executed else "2019-01-07T18:00:00"
    views = {name: {"max_loading_ratio": ratio} for name, ratio in zip(
        ("unchanged", "median", "stressed"), peaks[:3], strict=True)}
    assessment = {"line_id": line, "intervals": intervals, "verdict": decision, "views": views,
                  "forecast": {"model": "timestral-209m"}}
    payload = {
        "source": {"provider": "Grid2Op", "dataset": "l2rpn_case14_sandbox", "synthetic": True},
        "settings": {"grid": "case14", "line_id": line, "intervals": intervals},
        "request": {"line_id": line, "intervals": intervals, "step_minutes": 5, "timestamp": timestamp},
        "models": {"orchestrator": "mistral-large-4", "reviewer": "mistral-small-latest"},
        "forecasts": [{"model": "timestral-209m", "cutoff": timestamp, "horizon": intervals,
                       "series": [{"history": [7]}] * 17}],
        "tool_results": [{"tool": "assess_outage", "result": assessment}],
        "decision": {"line_id": line, "intervals": intervals, "decision": decision},
        "approval": "approved" if executed else "not_requested",
        "review": {"approved": True, "issues": []},
        "run_status": "simulated" if executed else "no_switch_recommended",
        "what_followed": {"line_id": line, "intervals": intervals, "max_loading_ratio": peaks[3],
                          "safe": executed, "intervals_survived": 24 if executed else 7, "most_loaded_line": 9},
        "score": {"switch_actions": int(executed), "steps_played": 24 if executed else 0, "overloaded_line_steps": 0},
        "transitions": [{"observation": {"lines": [{"loading_ratio": .935}]}}] if executed else [],
        "trace_url": TRACE_BASE + trace_id,
        "internal_note": "fixture-private-field",
    }
    return {"run_id": run_id, "trace_id": trace_id, "payload": payload}


@pytest.fixture
def rows():
    return [
        archived_row(12, LINE_12, TRACE_12, True, (.76, .81, .85, .92)),
        archived_row(19, LINE_19, TRACE_19, False, (.95, 1.39, 1.41, 1.38)),
    ]


def test_recorded_decisions_keep_clickhouse_ids_and_langfuse_evidence_paired(monkeypatch, rows):
    monkeypatch.setattr(case14, "query_runs", lambda: rows)

    response = case14.read_runs()

    assert response["source"] == "ClickHouse"
    line19, line12 = response["runs"]
    assert [(r["line_id"], r["run_id"], r["trace_id"], r["trace_url"]) for r in response["runs"]] == [
        (19, LINE_19, TRACE_19, TRACE_BASE + TRACE_19),
        (12, LINE_12, TRACE_12, TRACE_BASE + TRACE_12),
    ]
    assert line19["peaks_pct"] == pytest.approx({"persistence": 95, "median": 139, "stressed": 141, "replay": 138})
    assert (line19["decision"], line19["approval"], line19["switch_actions"], line19["replay_safe"]) == (
        "no_go", "not_requested", 0, False)
    assert (line12["decision"], line12["approval"], line12["switch_actions"], line12["steps_played"]) == (
        "go", "approved", 1, 24)
    assert line19["executed_peak_pct"] is None
    assert line12["executed_peak_pct"] == pytest.approx(93.5)
    assert "fixture-private-field" not in json.dumps(response)
    assert all("payload" not in run and "tool_results" not in run for run in response["runs"])


@pytest.mark.parametrize("defect", ["missing_record", "swapped_trace", "missing_peak"])
def test_incomplete_or_mismatched_archives_never_become_replay_data(monkeypatch, rows, defect):
    if defect == "missing_record":
        rows.pop()
    elif defect == "swapped_trace":
        rows[0]["trace_id"] = TRACE_19
        rows[0]["payload"]["trace_url"] = TRACE_BASE + TRACE_19
    else:
        del rows[0]["payload"]["tool_results"][0]["result"]["views"]["median"]["max_loading_ratio"]
    monkeypatch.setattr(case14, "query_runs", lambda: rows)

    with pytest.raises(case14.Case14Error) as error:
        case14.read_runs()

    assert error.value.status == 502


def test_fresh_clone_only_returns_the_two_public_pitch_paragraphs(monkeypatch):
    monkeypatch.delenv("CLICKHOUSE_HOST", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-only-private-marker")

    result = case14.read_runs()
    pitch_lines = case14.DEMO_GUIDE.read_text(encoding="utf-8").splitlines()
    expected = [next(text for text in pitch_lines if text.startswith(prefix))
                for prefix in ("Look at line nineteen.", "Now take line twelve.")]
    assert result == {"source": "demo-guide", "examples": [
        {"line_id": 19, "summary": expected[0]}, {"line_id": 12, "summary": expected[1]}]}
    assert "test-only-private-marker" not in json.dumps(result)


def test_empty_clickhouse_archive_returns_public_guide(monkeypatch):
    monkeypatch.setattr(case14, "query_runs", lambda: [])
    assert case14.read_runs()["source"] == "demo-guide"


def test_read_only_request_decodes_clickhouse_wire_format_without_exposing_credentials(monkeypatch, rows):
    transport = Mock()
    connection = transport.return_value
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.return_value = None
    response.read.return_value = b"\n".join(
        json.dumps({**row, "payload": json.dumps(row["payload"])}).encode() for row in rows
    )
    monkeypatch.setattr(case14, "HTTPSConnection", transport)
    monkeypatch.setenv("CLICKHOUSE_HOST", "db.example.invalid")
    monkeypatch.setenv("CLICKHOUSE_PORT", "443")
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-only-private-marker")

    result = case14.read_runs()

    method, path = connection.request.call_args.args
    assert method == "POST"
    assert parse_qs(urlsplit(path).query)["readonly"] == ["1"]
    sql = connection.request.call_args.kwargs["body"].decode()
    assert "SELECT" in sql and LINE_12 in sql and LINE_19 in sql
    assert [r["series_count"] for r in result["runs"]] == [17, 17]
    assert "test-only-private-marker" not in json.dumps(result)
    connection.close.assert_called_once_with()


@pytest.mark.parametrize("failure", ["denied", "unreachable"])
def test_unavailable_clickhouse_shows_public_guide_without_exposing_errors(monkeypatch, failure):
    transport = Mock()
    connection = transport.return_value
    response = connection.getresponse.return_value
    response.status = 403
    response.read.return_value = b"private-upstream-error-with-connection-details"
    if failure == "unreachable":
        connection.request.side_effect = TimeoutError("private-upstream-error")
    monkeypatch.setattr(case14, "HTTPSConnection", transport)
    monkeypatch.setenv("CLICKHOUSE_HOST", "db.example.invalid")
    monkeypatch.setenv("CLICKHOUSE_PORT", "443")
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-only-private-marker")

    result = case14.read_runs()
    assert result["source"] == "demo-guide"
    assert "private-upstream-error" not in json.dumps(result)
    assert "test-only-private-marker" not in json.dumps(result)
    connection.close.assert_called_once_with()
