"""Rebuild traces.json from the local CINECA excerpt, July job_table, and Timestral weights.
Run export with pyarrow available, then forecast with timestral installed.
"""
import argparse
from bisect import bisect_left
from collections import defaultdict
from datetime import timedelta
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).parent
ZONES = [f"cdz{i}" for i in range(1, 7)]

def export(cooling, jobs, intermediate):
    import pyarrow.parquet as pq
    bins = defaultdict(dict)
    for row in pq.read_table(cooling).to_pylist():
        # A five-minute bin is first visible at its closing timestamp.
        bins[row["timestamp"] + timedelta(minutes=5)][row["device"]] = row
    ends = sorted(bins)
    starts = [0] * len(ends)
    unique = set()
    for job in pq.read_table(jobs, columns=["job_id", "submit_time"]).to_pylist():
        t = job["submit_time"]
        key = (job["job_id"], t)
        if t and ends[0] - timedelta(minutes=5) < t <= ends[-1] and key not in unique:
            starts[bisect_left(ends, t)] += 1
            unique.add(key)
    rows = []
    for end, count in zip(ends, starts):
        zones = [bins[end][key] for key in ZONES]
        rows.append(dict(time=end.isoformat(), arrivals=count,
                         outside=round(median(z["outside_air_c"] for z in zones), 2),
                         ret=[round(z["return_air_c"], 2) for z in zones],
                         supply=[round(z["supply_air_c"], 2) for z in zones],
                         compressor=[round(z["compressor_pct"], 1) for z in zones]))
    intermediate.write_text(json.dumps(rows, allow_nan=False))

def forecast(intermediate, weights):
    import numpy as np
    import torch
    from timestral import TimestralForecaster
    torch.set_num_threads(2)
    model = TimestralForecaster.from_pretrained(weights)
    rows = json.loads(intermediate.read_text())
    values = np.asarray([r["ret"] + [r["arrivals"]] for r in rows], dtype=np.float32)
    context, horizon = 96, 3
    for start in range(context - 1, len(values), 32):
        cuts = list(range(start, min(start + 32, len(values))))
        history = np.stack([values[i-context+1:i+1].T for i in cuts])
        result = model.forecast(history, prediction_length=horizon)
        med = np.asarray(result.median)
        for i, prediction in zip(cuts, med):
            rows[i]["pred"] = np.round(prediction[:, -1], 2).tolist()
    test = [i for i in range(context, len(rows)-horizon) if rows[i]["time"][:10] >= "2021-07-28"]
    score = {}
    for name, dimensions in [("temperature", slice(0,6)), ("arrivals", slice(6,7))]:
        target = values[np.array(test)+horizon, dimensions]
        pred = np.array([rows[i]["pred"] for i in test])[:, dimensions]
        score[name] = dict(model=float(np.abs(pred-target).mean()),
                           persistence=float(np.abs(values[test,dimensions]-target).mean()), n=target.size)
    data = {"rows": rows, "backtest": score}
    (ROOT/"traces.json").write_text(json.dumps(data, separators=(",", ":"), allow_nan=False))
    print(score)

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["export", "forecast"])
    p.add_argument("intermediate", type=Path)
    p.add_argument("--cooling", type=Path)
    p.add_argument("--jobs", type=Path)
    p.add_argument("--weights")
    a = p.parse_args()
    if a.step == "export":
        export(a.cooling, a.jobs, a.intermediate)
    else:
        forecast(a.intermediate, a.weights)
