"""Approval boundaries and forecast scoring on the same recorded CINECA interval."""
import importlib.util
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1] / "site-radio-3d/operations"
# Load the stand-alone application's entry point without shadowing another server module.
sys.path.insert(0, str(OPS))
spec = importlib.util.spec_from_file_location("site_radio_console", OPS / "server.py")
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)
sys.path.remove(str(OPS))
from engine import execute, options
from supervisor import Conflict


class Store:
    def __init__(self):
        self.events = []
        self.cutoffs = []

    def forecast(self, session, trace, tick, timestamp, zone, span):
        self.cutoffs.append(tick)
        row = console.ROWS[tick]
        series = {}
        for tag, value in [(f"CDZ{zone}", row["ret"][zone-1]), ("arrivals", row["arrivals"])]:
            series[tag] = [dict(step=i, q10=value-1, q50=value, q90=value+1) for i in (1, 2, 3)]
        return dict(model="test", time=timestamp, cutoff=tick, zone=zone, signals=series)

    def event(self, session, trace, tick, kind, payload, span):
        self.events.append((tick, kind, payload))


class Advisor:
    tokens = {}
    client = None
    cost_usd = None

    def __init__(self):
        self.calls = []
        self.scores = []

    def span(self, *args):
        return nullcontext()

    def score(self, trace, name, value):
        self.scores.append((name, value))

    def advise(self, state, choices, events, message, history):
        self.calls.append(("question" if message else "alert", state["live_forecast"]["cutoff"]))
        if message:
            return "The rover can inspect supply air.", [], 2
        return "Inspect the cooling unit.", ["inspecter_cdz2","devier_cdz2"], 2

    def approved(self, world, action, permitted):
        self.calls.append(("execute", action))
        execute(world, action, permitted)
        return dict(action=action)


def monitored_shift():
    sim = console.Session(0, True, "mistral", False)
    store, agent = Store(), Advisor()
    def monitor():
        sim.supervisor.monitor(lambda:store, lambda:agent)
        assert not sim.supervisor.error
    monitor()
    return sim, store, agent, monitor


def test_alert_question_and_approval():
    sim, store, agent, monitor = monitored_shift()
    gate = sim.supervisor
    monitor()
    p = gate.proposal
    assert len(agent.calls) == len(store.cutoffs) == 1
    gate.advice("Why inspect?")
    assert gate.proposal is p and sim.w.mission is None
    with pytest.raises(Conflict):
        gate.resolve(p["id"], "inspecter_cdz1")
    gate.resolve(p["id"], "inspecter_cdz2")
    with pytest.raises(Conflict):
        gate.resolve(p["id"], "inspecter_cdz2")
    assert sim.w.mission == (1, sim.w.index+2)
    assert [c for c in agent.calls if c[0] == "execute"] == [("execute","inspecter_cdz2")]
    assert "action_applied" in [e[1] for e in store.events]
    assert ("matched_approved_action",1) in agent.scores
    sim.step()
    sim.step()
    assert sim.w.mission is None
    assert sim.w.samples[1][1] == console.ROWS[sim.w.index]["supply"][1]


def test_dismiss_stale_and_held_out_scores():
    sim, store, agent, monitor = monitored_shift()
    gate = sim.supervisor
    p = gate.proposal
    gate.resolve(p["id"], "dismiss")
    with pytest.raises(Conflict):
        gate.resolve(p["id"], p["actions"][0])
    for _ in range(3):
        sim.step()
        monitor()
    assert len(gate.scores) == 1
    assert gate.scores[0]["temperature"]["error"] == gate.scores[0]["temperature"]["persistence"]
    assert sim.w.served == sim.reference.served and sim.w.exposure == sim.reference.exposure
    gate.advice(None, ["test"])
    new = gate.proposal
    sim.step()
    with pytest.raises(Conflict):
        gate.resolve(new["id"],new["actions"][0])


def test_rack_specific_shutdown_and_restore():
    sim = console.Session(0, True, "mistral", False)
    sim.w.busy = 0
    selectable = lambda: {c["tool"] for c in options(sim.snapshot())}
    execute(sim.w,"shutdown_rack_2",selectable())
    assert sim.snapshot()["rack_hosts"][:3] == [9,0,9]
    assert sim.w.online == 99 and "shutdown_rack_2" not in selectable()
    execute(sim.w,"start_rack_2",selectable())
    assert sim.snapshot()["rack_hosts"] == [9]*12
    sim.w.busy = 108
    assert all(not a.startswith("shutdown_rack") for a in selectable())
