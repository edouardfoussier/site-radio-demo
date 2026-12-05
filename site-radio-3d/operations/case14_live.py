"""Interactive case14 maintenance consultations. All switching is confined to Grid2Op."""
from collections import OrderedDict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import UUID, uuid4

import requests

from case14 import Case14Error
from benchmarks.power_grid import case14_compare as engine
from benchmarks.power_grid.clickhouse import ClickHouseError, Store


MODEL = "mistral-large-4"
RUNS = OrderedDict()
RUNS_LOCK = Lock()
RECOVERY_LOCK = Lock()
SNAPSHOTS = Path(__file__).resolve().parents[2] / "runs" / "power-grid" / "clickhouse"
ARCHIVE_ERRORS = (ValueError, RuntimeError, OSError, requests.RequestException)
SYSTEM = """You are the maintenance advisor for the synthetic case14 grid in Grid2Op.
Write two or three concise sentences in English using only the supplied measurements and forecast mode.
Persistence carries the last reading forward. In Timestral mode, distinguish the median forecast from
the prudent scenario. An overload is possible above 100% of the thermal limit.
Recommend proceeding only for a go verdict. For caution or no_go, recommend postponing.
The outcome is unknown before the operator's decision. You can advise and explain. Only the operator
can start or postpone a simulated outage. A different duration or time requires another assessment."""
OUTPUT = 'Return a JSON object with "recommendation" ("postpone" or "proceed") and "message" (your reasoned advice).'
MISTRAL_CHAT_URL = "https://api.mistral.ai/v1/chat/completions"
ASSESSMENT_STEPS = {
    "snapshot": ("Grid2Op", "Load the network and the measurements at the selected hour."),
    "forecast": ("Timestral", "Forecast demand and generation for the two-hour maintenance window."),
    "outage": ("Grid2Op", "Test the proposed outage against the median and prudent forecasts."),
    "recommendation": ("Mistral Large 4", "Write a recommendation from the forecast and outage assessment."),
    "archive": ("ClickHouse", "Save the assessment and recommendation."),
}


def now():
    return datetime.now(timezone.utc).isoformat()


def configured_services(mode):
    required = ["MISTRAL_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "CLICKHOUSE_HOST"]
    if mode == "timestral":
        required.append("TIMESTRAL_URL")
    if any(not os.getenv(key) for key in required) or os.getenv("LANGFUSE_TRACING_ENABLED", "").lower() == "false":
        raise Case14Error(503, "Configure Mistral, Langfuse, ClickHouse and the selected forecast service.", stage="configuration")
    from langfuse import get_client
    try:
        return get_client(), Store.from_env()
    except ValueError as exc:
        raise Case14Error(503, "Check the Case 14 server configuration.", stage="configuration") from exc


def stream_completion(headers, body, recommendation, on_text):
    chunks = []
    usage = {}
    preview = ""
    finished = False
    with requests.post(MISTRAL_CHAT_URL, headers=headers, json={**body, "stream": True},
                       timeout=(10, 90), allow_redirects=False, stream=True) as response:
        response.raise_for_status()
        for line in response.iter_lines(chunk_size=64):
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                finished = True
                break
            event = json.loads(data)
            usage = event.get("usage") or usage
            choices = event.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason") not in (None, "stop"):
                raise ValueError("incomplete completion")
            delta = choice.get("delta", {}).get("content")
            if isinstance(delta, list):
                delta = "".join(part["text"] for part in delta if part.get("type") == "text")
            if not delta:
                continue
            chunks.append(delta)
            text = "".join(chunks)
            if recommendation:
                # The recommendation is structured JSON. Show only the message text as it arrives.
                match = re.search(r'(?:\{|,)\s*"message"\s*:\s*"((?:[^"\\]|\\.)*)', text)
                if not match:
                    continue
                try:
                    text = json.loads('"' + match[1] + '"')
                except ValueError:
                    continue  # An escape sequence can span two deltas.
            if text != preview:
                preview = text
                on_text(text)
    if not finished:
        raise ValueError("completion stream ended early")
    return "".join(chunks), usage


def mistral_answer(client, evidence, history, *, recommendation=False, on_text=None):
    """No executable tools, held-out observations or operator-action endpoint reach this model."""
    messages = [{"role": "system", "content": SYSTEM + ("\n" + OUTPUT if recommendation else "")},
                {"role": "user", "content": "Maintenance assessment: " + json.dumps(evidence, ensure_ascii=False)},
                *history[-12:]]
    if recommendation:
        messages.append({"role": "user", "content": "What do you recommend for this request?"})
    body = {"model": MODEL, "messages": messages, "temperature": 0}
    if recommendation:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": "Bearer " + os.environ["MISTRAL_API_KEY"]}
    with client.start_as_current_observation(name="mistral-maintenance-advice" if recommendation else "mistral-operator-chat",
                                            as_type="generation", model=MODEL, input=messages) as span:
        try:
            if on_text is not None:
                content, usage = stream_completion(headers, body, recommendation, on_text)
            else:
                response = requests.post(MISTRAL_CHAT_URL, headers=headers, json=body,
                                         timeout=(10, 90), allow_redirects=False)
                response.raise_for_status()
                result = response.json()
                content = result["choices"][0]["message"]["content"]
                if isinstance(content, list):
                    content = "".join(p["text"] for p in content if p.get("type") == "text")
                usage = result.get("usage") or {}
            if not isinstance(content, str) or not content.strip():
                raise ValueError("empty response")
            counts = {key: usage[field] for key, field in (("input", "prompt_tokens"), ("output", "completion_tokens"))
                      if isinstance(usage.get(field), int)}
            span.update(output=content, usage_details=counts)
            if not recommendation:
                return None, content.strip(), counts
            draft = json.loads(content)
            expected = "proceed" if evidence["verdict"] == "go" else "postpone"
            if (draft.get("recommendation") != expected or not isinstance(draft.get("message"), str)
                    or not draft["message"].strip()):
                raise ValueError("invalid or conflicting recommendation")
            return draft["recommendation"], draft["message"].strip(), counts
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            raise Case14Error(502, "Mistral did not return a usable response.", stage="recommendation") from exc


def archive_reason(exc):
    if isinstance(exc, ClickHouseError):
        if exc.status == 401 or exc.code in ("194", "516"):
            return "authentication"
        if exc.status == 403 or exc.code == "497":
            return "permissions"
    return "unavailable"


class ArchiveQueue:
    """Replay immutable event IDs without running the grid, model or operator action."""
    def __init__(self, consultation_id, store):
        self.id, self.store = consultation_id, store
        self.events = {}
        self.local_files = {}
        self.reason = None

    def status(self):
        state = "clickhouse"
        if self.events:
            state = "local_pending" if self.events.keys() <= self.local_files.keys() else "unavailable"
        return {"archive_status": state, "pending_events": len(self.events), "archive_reason": self.reason}

    def save_local(self, event):
        directory = SNAPSHOTS / "pending" / self.id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (event["run_id"] + ".json")
        with NamedTemporaryFile(mode="w", dir=directory, delete=False, encoding="utf-8") as file:
            temp = Path(file.name)
            try:
                json.dump(event, file, ensure_ascii=False, allow_nan=False)
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temp.replace(path)
                directory_fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            finally:
                temp.unlink(missing_ok=True)
        self.local_files[event["run_id"]] = path

    def flush(self):
        for key, event in tuple(self.events.items()):
            if key not in self.local_files:
                try:
                    self.save_local(event)
                except (OSError, ValueError):
                    pass  # A verified ClickHouse write is sufficient if the disk is unavailable.
        for key, event in tuple(self.events.items()):
            try:
                self.store.write(**event)
            except ARCHIVE_ERRORS as exc:
                self.reason = archive_reason(exc)
                if self.status()["archive_status"] == "unavailable":
                    raise Case14Error(503, "Local storage and ClickHouse are unavailable. Retry archiving.", stage="archive") from exc
                break
            del self.events[key]
            path = self.local_files.pop(key, None)
            if path:
                try:
                    path.unlink(missing_ok=True)
                    if path.parent != SNAPSHOTS:
                        path.parent.rmdir()  # May still contain another queued event.
                except OSError:
                    pass  # An already-confirmed copy is safe to replay with the same event ID.
        if not self.events:
            self.reason = None
        return {"id": self.id, **self.status()}

    def recover(self):
        directory = SNAPSHOTS / "pending" / self.id
        queued = []
        # Older versions left flat backup files. Only import events of this exact consultation.
        for path in [*directory.glob("*.json"), *SNAPSHOTS.glob("*.json")]:
            event = json.loads(path.read_text(encoding="utf-8"))
            if not event.get("kind", "").startswith("case14-live-") or event.get("payload", {}).get("live_run_id") != self.id:
                continue
            queued.append((event["payload"]["recorded_at"], path, event))
        for _, path, event in sorted(queued, key=lambda row: row[0]):
            self.events[event["run_id"]] = event
            self.local_files[event["run_id"]] = path
        if not queued:
            record = self.store.read(self.id)
            if record["kind"] != "case14-live-start" or record["payload"].get("live_run_id") != self.id:
                raise KeyError(self.id)
        return self.flush()


class Consultation:
    def __init__(self, line_id, mode, client, store, hour=None):
        self.id = str(uuid4())
        self.line_id, self.mode = line_id, mode
        self.hour = engine.maintenance_hour(line_id, hour)
        self.hour_args = () if hour is None else (hour,)
        self.client, self.store = client, store
        self.lock = Lock()
        self.trace_context = None
        self.trace_url = None
        self.assessment = self.recommendation = self.choice = self.outcome = None
        self.phone = None
        self.focus = None  # minutes of the window the operator last asked about on the call
        self.decision_channel = None
        self.chat = []
        self.activity = {}
        self.queue = ArchiveQueue(self.id, store)

    def record_activity(self, key, role, label, content, status=None, **details):
        after = self.activity[key]["after"] if key in self.activity else len(self.chat)
        self.activity[key] = {"role": role, "label": label, "content": content, "status": status, "after": after, **details}

    def view(self):
        return {"id": self.id, "line_id": self.line_id, "hour": self.hour, "mode": self.mode,
                "status": "completed" if self.outcome is not None else "pending" if self.recommendation else "failed",
                "assessment": self.assessment, "recommendation": self.recommendation, "choice": self.choice,
                "outcome": self.outcome, "chat": list(self.chat), "activity": list(self.activity.values()),
                "trace_url": self.trace_url,
                "phone": self.phone.view() if self.phone else None, "decision_channel": self.decision_channel,
                "focus": self.focus, "session_active": True, **self.queue.status()}

    def archive(self, step, payload):
        """One immutable event per interaction. Keep the same event for retries after a database failure."""
        event = {
            "run_id": self.id if step == "start" else str(uuid4()), "kind": f"case14-live-{step}",
            "trace_id": self.trace_context["trace_id"],
            "payload": {"recorded_at": now(), "live_run_id": self.id, "line_id": self.line_id, "hour": self.hour, "mode": self.mode,
                        "agent_model": MODEL, "dataset": "l2rpn_case14_sandbox", "synthetic": True, **payload},
        }
        self.queue.events[event["run_id"]] = event
        self.queue.flush()

    def start(self, on_text=None, on_assessment=None, on_recommended=None, on_activity=None):
        request = {"line_id": self.line_id, "hour": self.hour, "mode": self.mode, "live_run_id": self.id}
        active_step = None

        def phase(step=None, *, failed=False):
            nonlocal active_step
            if self.mode != "timestral":
                return
            with self.lock:
                if active_step is not None:
                    label, content = ASSESSMENT_STEPS[active_step]
                    self.record_activity(active_step, "tool", label, content, "failed" if failed else "done")
                active_step = step
                if step is not None:
                    label, content = ASSESSMENT_STEPS[step]
                    self.record_activity(step, "tool", label, content, "running")
                activity = list(self.activity.values())
            if on_activity is not None:
                on_activity(activity)

        with self.client.start_as_current_observation(name="case14-live-maintenance", as_type="agent",
                                                      input=request) as root:
            self.trace_context = {"trace_id": root.trace_id, "parent_span_id": root.id}
            self.trace_url = self.client.get_trace_url(trace_id=root.trace_id)
            archive = {}
            try:
                with self.client.start_as_current_observation(name="assess-outage-" + self.mode, as_type="tool",
                                                              input=request) as span:
                    phase("snapshot")
                    progress = {"on_stage": phase} if self.mode == "timestral" else {}
                    self.assessment, archive = engine.assess_request(self.line_id, self.mode, *self.hour_args, **progress)
                    span.update(output=self.assessment)
                phase("recommendation")
                if on_assessment is not None:
                    on_assessment(self.view())
                stream = {"on_text": on_text} if on_text is not None else {}
                self.recommendation, text, usage = mistral_answer(
                    self.client, self.assessment, [], recommendation=True, **stream,
                )
            except Exception as exc:
                phase(failed=True)
                self.archive("start", {"status": "failed", "error_type": type(exc).__name__, "assessment": self.assessment,
                                       "simulation": archive})
                if isinstance(exc, Case14Error):
                    raise
                raise Case14Error(502, "Grid2Op or the forecast service could not assess the outage.", stage="forecast") from exc
            self.chat.append({"role": "assistant", "content": text})
            phase("archive")
            if on_recommended is not None:
                on_recommended(self)  # before archiving: a phone run dials the moment the advice exists
            root.update(output={"recommendation": self.recommendation, "human_decision": "pending"})
            try:
                self.archive("start", {"assessment": self.assessment, "simulation": archive,
                                       "recommendation": self.recommendation, "chat": self.chat.copy(),
                                       "usage": usage, "status": "pending"})
            except Case14Error:
                phase(failed=True)
                raise
            phase()

    def answer(self, message, on_text=None):
        if self.outcome is not None:
            raise Case14Error(409, "This simulation has ended. Start a new consultation.")
        history = [*self.chat, {"role": "user", "content": message}]
        with self.client.start_as_current_observation(trace_context=self.trace_context, name="operator-question",
                                                      as_type="agent", input=message) as root:
            try:
                stream = {"on_text": on_text} if on_text is not None else {}
                _, text, usage = mistral_answer(self.client, self.assessment, history, **stream)
            except Case14Error as exc:
                self.archive("chat", {"question": message, "status": "failed", "error_type": type(exc).__name__})
                raise
            self.chat = history + [{"role": "assistant", "content": text}]
            root.update(output=text)
            self.archive("chat", {"question": message, "answer": text, "usage": usage})

    def decide(self, choice, channel="dashboard"):
        if self.choice is not None:
            if self.choice != choice:
                raise Case14Error(409, "A different choice was already simulated for this consultation.")
            return
        with self.client.start_as_current_observation(trace_context=self.trace_context, name="human-simulation-choice",
                                                      as_type="tool", input={"choice": choice, "channel": channel}) as span:
            try:
                with self.client.start_as_current_observation(name="simulate-operator-choice", as_type="tool",
                                                              input={"line_id": self.line_id, "hour": self.hour, "choice": choice}) as step:
                    self.outcome, archive = engine.simulate_choice(self.line_id, choice, *self.hour_args)
                    step.update(output=self.outcome)
            except Exception as exc:
                raise Case14Error(502, "The simulator could not evaluate this choice.", stage="simulation") from exc
            self.choice = choice
            self.decision_channel = channel
            if self.phone:
                self.phone.close("answered" if channel == "phone" else "decided")
            span.update(output=self.outcome)
            self.archive("decision", {"choice": choice, "channel": channel, "approved_simulated_outage": choice == "proceed",
                                      "recommendation": self.recommendation, "outcome": self.outcome,
                                      "simulation": archive, "status": "completed"})


def topology():
    return engine.get_topology()


def remember(run):
    with RUNS_LOCK:
        RUNS[run.id] = run
        if len(RUNS) > 128:
            for key, candidate in RUNS.items():
                if key == run.id or not candidate.lock.acquire(blocking=False):
                    continue
                try:
                    if candidate.queue.status()["archive_status"] != "unavailable":
                        if candidate.phone:
                            candidate.phone.close()
                        del RUNS[key]
                        break
                finally:
                    candidate.lock.release()


def retry_detached(run_id):
    try:
        run_id = str(UUID(run_id))
    except ValueError as exc:
        raise Case14Error(400, "Invalid consultation ID.", stage="archive") from exc
    try:
        with RECOVERY_LOCK:
            return {**ArchiveQueue(run_id, Store.from_env()).recover(), "session_active": False}
    except KeyError as exc:
        raise Case14Error(404, "No archive exists for this consultation.", stage="archive") from exc
    except Case14Error:
        raise
    except ARCHIVE_ERRORS as exc:
        raise Case14Error(503, "Could not verify the archive. Check the ClickHouse connection.", stage="archive") from exc


def find_run(run_id):
    with RUNS_LOCK:
        return RUNS.get(run_id)


def handle(action, data, on_text=None, on_assessment=None, on_recommended=None, on_activity=None):
    if not isinstance(data, dict):
        raise Case14Error(400, "Invalid JSON request.")
    if action == "start":
        line_id, mode = data.get("line_id"), data.get("mode")
        hour = data.get("hour")
        try:
            engine.maintenance_hour(line_id, hour)
        except ValueError as exc:
            raise Case14Error(400, str(exc)) from exc
        if mode not in ("persistence", "timestral"):
            raise Case14Error(400, "Choose a forecast mode.")
        client, store = configured_services(mode)
        run = Consultation(line_id, mode, client, store, hour)
        try:
            run.start(on_text, on_assessment, on_recommended, on_activity)
        except Case14Error as exc:
            if run.assessment is not None or run.queue.events:
                exc.partial = {**run.view(), "session_active": bool(run.queue.events)}
            if run.queue.events:
                remember(run)
            raise
        finally:
            client.flush()
        remember(run)
        with run.lock:
            return run.view()
    if action not in ("chat", "decision", "archive", "status") or not isinstance(data.get("id"), str):
        raise Case14Error(400, "Consultation ID is required.")
    run = find_run(data["id"])
    if run is None:
        if action == "archive":
            return retry_detached(data["id"])
        raise Case14Error(404, "Consultation not found. Start a new simulation.")
    with run.lock:
        if action == "status":
            return run.view()
        try:
            if action == "archive":
                result = run.queue.flush()
                return {**result, "session_active": True, "phone": run.phone.view() if run.phone else None}
            if not run.recommendation:
                raise Case14Error(409, "This consultation has no usable recommendation.", stage="recommendation")
            if run.queue.status()["archive_status"] == "unavailable":
                latest = next(reversed(run.queue.events.values()))
                run.queue.flush()
                if (action == "chat" and latest["kind"] == "case14-live-chat"
                        and latest["payload"].get("answer") and isinstance(data.get("message"), str)
                        and latest["payload"]["question"] == data["message"].strip()):
                    return run.view()
            if action == "decision":
                if data.get("choice") not in ("proceed", "postpone"):
                    raise Case14Error(400, "Choose whether to postpone or proceed with the simulated outage.")
                if data["choice"] == run.choice:
                    run.queue.flush()
                run.decide(data["choice"])
            else:
                message = data.get("message")
                if not isinstance(message, str) or not 1 <= len(message.strip()) <= 500:
                    raise Case14Error(400, "Enter a question of 1 to 500 characters.")
                run.answer(message.strip(), on_text)
            return run.view()
        except Case14Error as exc:
            if run.queue.status()["archive_status"] == "unavailable":
                remember(run)
            exc.partial = run.view()
            raise
        finally:
            run.client.flush()
