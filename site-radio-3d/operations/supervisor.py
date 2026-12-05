"""The operator shift uses forecasts, proposals and single-use approvals."""
import secrets

from engine import LABELS, LIMIT, options, triggers


class Conflict(ValueError):
    pass


class Supervisor:
    def __init__(self, shift):
        self.shift = shift
        self.store = None
        self.agent = None
        self.trace = None
        self.forecast = None
        self.proposal = None
        self.watch = None
        self.status = "Waiting for forecast"
        self.error = None
        self.due = {}
        self.scores = []
        self.applied = []
        self.started = False
        self.evaluated_tick = None
        self.last_alert = set()

    def span(self, name, inputs=None):
        return self.agent.span(name, self.shift.agent_session_id, self.trace, inputs)

    def event(self, kind, payload):
        self.store.event(self.shift.agent_session_id, self.trace, self.shift.w.index, kind, payload, self.span)

    def chat(self, speaker, message, **extra):
        self.shift.chat.append(dict(speaker=speaker, text=message, time=self.shift.snapshot()["time"], **extra))

    def describe(self, name, reason, choices=(), events=()):
        self.shift.latest = dict(name=name, reason=reason, choices=choices, events=events,
                                 time=self.shift.snapshot()["time"],
                                 trace_id=self.trace if self.agent and self.agent.client else None)

    def new_tick(self):
        if self.proposal:
            self.proposal["status"] = "expired"
        self.proposal = self.forecast = self.error = None
        self.trace = secrets.token_hex(16)
        self.status = "Waiting for forecast"
        self.describe(self.status, "Reading the current CINECA interval.")

    def fields(self, state):
        """Suppress archived medians in the live path. Use persistence until live data arrives."""
        state["forecast"] = state["background"][:]
        state["forecast_arrivals"] = state["arrivals"]
        state["live_forecast"] = self.forecast
        online = state["online"]
        state["offline_racks"] = sorted(self.shift.w.offline_racks)
        hosts = []
        for i in range(12):
            count = 0 if i in self.shift.w.offline_racks else min(9, online)
            hosts.append(count)
            online -= count
        state["rack_hosts"] = hosts
        if self.forecast:
            zone = self.forecast["zone"]
            series = self.forecast["signals"]
            state["forecast"][zone-1] = series[f"CDZ{zone}"][-1]["q50"]
            state["forecast_arrivals"] = max(0, round(series["arrivals"][-1]["q50"]))

    def evaluate_due(self, state):
        due = self.due.get(state["tick"])
        if not due:
            return
        fc, baseline, trace = due
        z = fc["zone"]-1
        scores = {}
        for label, series, actual, prior in [
            ("temperature", f"CDZ{z+1}", state["background"][z], baseline[0]),
            ("arrivals", "arrivals", state["arrivals"], baseline[1])
        ]:
            point = fc["signals"][series][-1]
            scores[label] = dict(actual=actual, median=point["q50"], previous=prior,
                                 error=abs(point["q50"]-actual), persistence=abs(prior-actual),
                                 covered=point["q10"] <= actual <= point["q90"])
        # A prospective warning is evaluated at +15 min only on cutoffs below threshold.
        if baseline[0] < LIMIT:
            alarm = fc["signals"][f"CDZ{z+1}"][-1]["q90"] >= LIMIT
            actual = state["background"][z] >= LIMIT
            scores["warning"] = ("hit" if actual else "false_alarm") if alarm else ("miss" if actual else "quiet")
        with self.agent.span("held-out-evaluation", self.shift.agent_session_id, trace):
            self.store.event(self.shift.agent_session_id, trace, state["tick"], "forecast_scored", scores,
                             lambda name, data: self.agent.span(name, self.shift.agent_session_id, trace, data))
            for key in ("temperature", "arrivals"):
                self.agent.score(trace, key+"_absolute_error", scores[key]["error"])
        self.scores.append(scores)
        del self.due[state["tick"]]

    def monitor(self, store_factory, agent_factory, on_text=None):
        if self.evaluated_tick == self.shift.w.index:
            return
        self.error = None
        stage = "ClickHouse"
        try:
            self.store = self.store or store_factory()
            stage = "Mistral configuration"
            self.agent = self.agent or agent_factory()
            state = self.shift.snapshot()
            if not self.started:
                self.event("shift_started", self.shift.settings)
                self.started = True
            stage = "Forecast evaluation"
            self.evaluate_due(state)
            if self.shift.w.index == self.shift.w.end:
                self.status = "Shift complete"
                self.describe(self.status, "Review the paired outcomes in Operations.")
                self.evaluated_tick = state["tick"]
                return
            stage = "Timestral via ClickHouse"
            if self.forecast is None:
                zone = self.watch or 1 + state["temperatures"].index(max(state["temperatures"]))
                self.forecast = self.store.forecast(self.shift.agent_session_id, self.trace, state["tick"],
                                                   state["time"], zone, self.span)
                self.due[state["tick"]+3] = (self.forecast, (state["background"][zone-1], state["arrivals"]), self.trace)
            state = self.shift.snapshot()
            events = triggers(state)
            zone = self.forecast["zone"]
            interval = self.forecast["signals"][f"CDZ{zone}"][-1]
            if interval["q90"] >= LIMIT:
                events.add(f"CDZ{zone} upper forecast reaches {LIMIT:g} °C at +15 min")
            if self.shift.last_transfer:
                events.add("incoming batch transfer")
            if events and (events != self.last_alert or state["tick"]-self.shift.w.last_decision >= 3):
                stage = "Mistral advisory"
                self.advice(None, sorted(events), on_text)
            else:
                self.status = "Monitoring"
                self.describe(self.status, "Forecast updated. Monitoring the current operating policy.", events=sorted(events))
            self.last_alert = events
            self.evaluated_tick = state["tick"]
        except Exception as exc:
            self.status = "Monitor interrupted"
            self.error = f"{stage} unavailable ({type(exc).__name__}). Retry this interval."
            self.describe(self.status, self.error)

    def advice(self, message, events=None, on_text=None):
        if not self.forecast:
            raise Conflict("Wait for the current forecast.")
        state = self.shift.snapshot()
        choices = sorted(options(state), key=lambda c: c["score"])
        events = events if events is not None else sorted(triggers(state))
        with self.span("operator-question" if message else "forecast-advisory",
                       {"events": events, "exposed_tools": []}):
            args = (state, choices, events, message, self.shift.chat)
            if on_text is None:
                reply, actions, watch = self.agent.advise(*args)
            else:
                reply, actions, watch = self.agent.advise(*args, on_text=on_text)
            # A follow-up question keeps the existing approval unless it proposes new options.
            proposal = None
            if actions:
                proposal = dict(id=secrets.token_urlsafe(12), tick=state["tick"], actions=actions, status="pending")
            self.event("reply" if message else "notification",
                       dict(question=message, message=reply, proposal=proposal, watch_zone=watch,
                            observation=state, current_options=choices, triggers=events,
                            exposed_tools=[], usage=self.agent.tokens, estimated_cost_usd=self.agent.cost_usd))
            if proposal:
                if self.proposal:
                    self.proposal["status"] = "superseded"
                self.proposal = proposal
            if message:
                self.chat("You", message)
            self.chat("Mistral", reply, proposal=proposal, notification=not message)
            self.watch = watch
            self.status = "Awaiting operator" if self.proposal else "Advisory"
            self.describe(self.status, reply, choices, events)
            self.shift.w.last_decision = state["tick"]
            self.shift.logs.append(f"{state['time'][11:16]} · {self.status}")

    def resolve(self, proposal_id, action):
        p = self.proposal
        if not p or p["id"] != proposal_id or p["tick"] != self.shift.w.index or p["status"] != "pending":
            raise Conflict("This proposal is closed or has expired.")
        if action != "dismiss" and action not in p["actions"]:
            raise Conflict("Choose one of the proposed actions.")
        choices = options(self.shift.snapshot())
        permitted = {c["tool"] for c in choices}
        if action != "dismiss" and action not in permitted:
            raise Conflict("The selected action is no longer available.")
        with self.span("operator-decision", {"proposal_id": proposal_id, "selection": action}):
            self.event("operator_decision", {"proposal_id": proposal_id, "selection": action})
            if action == "dismiss":
                p["status"] = "dismissed"
                self.proposal = None
                self.chat("You", "Dismiss")
                text = "Dismissed. The current policy continues."
                self.status = "Dismissed"
            else:
                # The handler holds the session lock. Consume approval before invoking the model.
                p["status"] = "approved"
                self.proposal = None
                self.chat("You", "Approve · " + LABELS[action])
                try:
                    outcome = self.agent.approved(self.shift.w, action, permitted)
                except Exception as exc:
                    p["status"] = "failed"
                    self.status = "Execution failed"
                    self.chat("System", "Execution could not be confirmed. Review the current hall state.")
                    self.describe(self.status, "Request a fresh proposal before retrying.")
                    self.event("execution_failed", {"error": type(exc).__name__, "proposal_id": proposal_id})
                    return
                p["status"] = "executed"
                text = "Applied · " + LABELS[action]
                self.status = "Action applied"
                self.chat("System", text)
                self.describe(action, text, choices, ["Operator approved"])
                self.shift.logs.append(text)
                self.applied.append(dict(tick=p["tick"], action=action, proposal_id=proposal_id))
                self.event("action_applied", dict(proposal_id=proposal_id, result=outcome, usage=self.agent.tokens, estimated_cost_usd=self.agent.cost_usd))
                self.agent.score(self.trace, "matched_approved_action", int(outcome["action"] == action))
                return
            self.chat("System", text)
            self.describe(self.status, text)
            self.event("dismissed", {"proposal_id": proposal_id})

    def view(self):
        return dict(status=self.status, error=self.error, forecast=self.forecast, proposal=self.proposal,
                    session=self.shift.agent_session_id, scores=self.scores, usage=self.agent.tokens if self.agent else {},
                    cost_usd=self.agent.cost_usd if self.agent else None, traced=bool(self.agent and self.agent.client))
