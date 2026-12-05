"""Show the archived Case 14 runs, or the public demo guide when they are unavailable."""
from base64 import b64encode
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from ipaddress import ip_address
import json
from math import isfinite
import os
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit

DEMO_GUIDE = Path(__file__).resolve().parents[2] / "docs/demo-case14/pitch-3-min.md"

# These runs belong to one Langfuse project. Bind each trace to its archived run.
PROJECT_URL = "https://cloud.langfuse.com/project/cmxacur390aqxad0j545yb8p0"
RUNS = {
    "f013ac95-974b-41db-b610-5b534cabf732": (19, "0509e7b02aff33a4c2dfdf367bdc5616"),
    "cef5637d-3303-46bc-a4d3-965611301a96": (12, "fafe003acad9bb2c3f7c912301e9c189"),
}
RUN_QUERY = f"""
SELECT run_id, trace_id, payload
FROM grid_runs FINAL
WHERE kind = 'outage-desk' AND run_id IN ({", ".join(repr(run_id) for run_id in RUNS)})
FORMAT JSONEachRow
"""


class Case14Error(RuntimeError):
    def __init__(self, status, message, *, stage=None, partial=None):
        super().__init__(message)
        self.status = status
        self.stage = stage
        self.partial = partial


def query_runs():
    host = os.getenv("CLICKHOUSE_HOST", "").strip()
    if not host:
        raise Case14Error(503, "Configure ClickHouse on the Site Radio server to read the case14 runs.")
    try:
        endpoint = urlsplit(host if "://" in host else "https://" + host)
        if (endpoint.scheme not in ("http", "https") or not endpoint.hostname or endpoint.username is not None
                or endpoint.password is not None or endpoint.path not in ("", "/") or endpoint.query or endpoint.fragment):
            raise ValueError
        try:
            local = ip_address(endpoint.hostname).is_loopback
        except ValueError:
            local = endpoint.hostname.lower() == "localhost"
        if endpoint.scheme == "http" and not local:
            raise ValueError
        configured_port = os.getenv("CLICKHOUSE_PORT")
        default_port = 8443 if endpoint.scheme == "https" else 8123
        port = int(configured_port) if configured_port else endpoint.port or default_port
        if not 1 <= port <= 65535 or (endpoint.port and endpoint.port != port):
            raise ValueError
        user = os.getenv("CLICKHOUSE_USER") or "default"
        password = os.getenv("CLICKHOUSE_PASSWORD", "")
        if not password and not local:
            raise ValueError
    except ValueError:
        raise Case14Error(503, "Check the ClickHouse connection settings on the Site Radio server.") from None

    credentials = b64encode(f"{user}:{password}".encode()).decode("ascii")
    params = urlencode({"database": os.getenv("CLICKHOUSE_DATABASE") or "default", "readonly": 1, "wait_end_of_query": 1})
    transport = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
    conn = transport(endpoint.hostname, port, timeout=10)
    try:
        conn.request("POST", "/?" + params, body=RUN_QUERY.encode(),
                     headers={"Authorization": "Basic " + credentials, "Content-Type": "text/plain; charset=utf-8"})
        response = conn.getresponse()
        if response.status != 200 or response.getheader("X-ClickHouse-Exception-Code"):
            raise Case14Error(502, "ClickHouse could not return the case14 runs. Check database access and retry.")
        rows = [json.loads(line) for line in response.read().splitlines() if line.strip()]
        for row in rows:
            row["payload"] = json.loads(row["payload"])
        return rows
    except (OSError, HTTPException) as exc:
        raise Case14Error(502, "ClickHouse is unreachable. Retry after checking the server connection.") from exc
    finally:
        conn.close()


def percent(ratio):
    if not isinstance(ratio, (float, int)) or not isfinite(ratio) or ratio < 0:
        raise ValueError("Invalid archived loading ratio")
    return round(ratio * 100, 1)


def summarize(row):
    run_id = row["run_id"]
    line_id, trace_id = RUNS[run_id]
    data = row["payload"]
    request = data["request"]
    trace_url = f"{PROJECT_URL}/traces/{trace_id}"
    if (request["line_id"] != line_id or data["settings"]["grid"] != "case14"
            or row["trace_id"] != trace_id or data["trace_url"] != trace_url):
        raise ValueError("Archived run identity mismatch")
    assessment = next(entry["result"] for entry in data["tool_results"] if entry["tool"] == "assess_outage"
                      and entry["result"].get("line_id") == line_id
                      and entry["result"].get("intervals") == request["intervals"] and "views" in entry["result"])
    forecast = next(f for f in data["forecasts"] if f["model"] == assessment["forecast"]["model"]
                    and f["cutoff"] == request["timestamp"] and f["horizon"] == request["intervals"])
    views = assessment["views"]
    replay = data["what_followed"]
    score = data["score"]
    ratios = (line["loading_ratio"] for step in data["transitions"] for line in step["observation"]["lines"]
              if line["loading_ratio"] is not None)
    executed_peak = max(ratios, default=None)
    return {
        "run_id": run_id, "line_id": line_id, "timestamp": request["timestamp"],
        "intervals": request["intervals"], "step_minutes": request["step_minutes"], "dataset": data["source"]["dataset"],
        "forecast_model": forecast["model"], "series_count": len(forecast["series"]),
        "agent_model": data["models"]["orchestrator"], "reviewer_model": data["models"]["reviewer"],
        "decision": data["decision"]["decision"], "approval": data["approval"], "review_approved": data["review"]["approved"],
        "status": data["run_status"],
        "peaks_pct": {"persistence": percent(views["unchanged"]["max_loading_ratio"]),
                      "median": percent(views["median"]["max_loading_ratio"]),
                      "stressed": percent(views["stressed"]["max_loading_ratio"]),
                      "replay": percent(replay["max_loading_ratio"])},
        "replay_safe": replay["safe"], "replay_steps_survived": replay["intervals_survived"],
        "replay_critical_line": replay["most_loaded_line"],
        "switch_actions": score["switch_actions"], "steps_played": score["steps_played"],
        "overloaded_line_steps": score["overloaded_line_steps"],
        "executed_peak_pct": percent(executed_peak) if executed_peak is not None else None,
        "trace_id": trace_id, "trace_url": trace_url,
    }


def read_demo_guide():
    try:
        pitch = DEMO_GUIDE.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise Case14Error(500, "The public demo guide could not be read.") from exc
    examples = []
    for line_id in (19, 12):
        paragraph = re.search(
            rf"^<!-- case14-line-{line_id} -->\n([^\n]+)\n<!-- /case14-line -->$", pitch, re.MULTILINE)
        if paragraph is None:
            raise Case14Error(500, "A scenario is missing from the public demo guide.")
        examples.append({"line_id": line_id, "summary": paragraph[1]})
    return {"source": "demo-guide", "examples": examples}


def read_runs():
    try:
        rows = query_runs()
        if rows:
            by_id = {row["run_id"]: row for row in rows}
            if len(rows) != len(RUNS) or by_id.keys() != RUNS.keys():
                raise ValueError("Unexpected ClickHouse run identities")
            return {"source": "ClickHouse", "runs": [summarize(by_id[run_id]) for run_id in RUNS]}
    except Case14Error:
        # Connection errors and missing credentials leave the public guide available.
        return read_demo_guide()
    except (KeyError, TypeError, ValueError, StopIteration, AttributeError) as exc:
        raise Case14Error(502, "ClickHouse returned an incomplete or inconsistent case14 archive.") from exc
    return read_demo_guide()
