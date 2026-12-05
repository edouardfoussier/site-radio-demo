"""Paired simulations and deterministic replay of an exported operator shift."""
import argparse
from collections import Counter
import json
from pathlib import Path

from engine import execute, options
from server import DATA, Session


def replay(report):
    if report["version"] != 1:
        raise ValueError("Unsupported replay version")
    sim = Session(mode="mistral", **report["settings"])
    terminal = report["tick"]
    if not sim.w.index <= terminal <= sim.w.end:
        raise ValueError("Cutoff outside this shift")
    approvals = iter(report["approvals"])
    action = next(approvals, None)
    while True:
        while action and action["tick"] == sim.w.index:
            execute(sim.w, action["action"], {c["tool"] for c in options(sim.snapshot())})
            action = next(approvals, None)
        if sim.w.index == terminal:
            break
        sim.step()
    actual = sim.view()["impacts"]
    if action or actual != report["impacts"]:
        raise ValueError("Replay diverged from the recorded shift")
    return actual


def benchmark():
    print("Archived held-out forecasting errors", json.dumps(DATA["backtest"]))
    for label, runs in (("100 stress windows", [(s, False) for s in range(100)]),
                        ("28 July 15:00", [(0, True)])):
        totals = [[0, 0., 0.] for _ in range(2)]
        actions = Counter()
        for seed, incident in runs:
            shift = Session(seed, incident, "local")
            while shift.w.index < shift.w.end:
                if shift.w.last_decision == shift.w.index:
                    actions[shift.latest["name"]] += 1
                shift.step()
            for aggregate, world in zip(totals, (shift.w, shift.reference)):
                for i, value in enumerate((world.served, world.queue_minutes, world.exposure)):
                    aggregate[i] += value
        print(label, "[served, queued job-min, thermal excess degree-min] local planner / neutral", totals, dict(actions))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--replay", type=Path, help="Decision replay downloaded from the HUD")
    args = cli.parse_args()
    if args.replay:
        report = json.loads(args.replay.read_text())
        print("Verified operator / neutral [jobs, job-min, degree-min, kWh]", replay(report))
    else:
        benchmark()
