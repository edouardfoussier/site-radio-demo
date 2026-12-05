"""Score the saved one-hour forecasts against the next measurement from ERCOT."""
from datetime import datetime, timedelta
import json
from math import isfinite
from statistics import mean

QUERY = """
SELECT target_time AS time, observed_mw AS observed, timestral_mw AS timestral,
       persistence_mw AS persistence, threshold_mw
FROM ercot_coast_backtest FINAL
WHERE backtest_id = 'coast-2021-07-25-30' AND zone = 'COAST'
ORDER BY target_time
LIMIT 145
FORMAT JSONEachRow
"""


def local_points(meter):
    start = datetime(meter["year"], 7, 25)
    stop = start + timedelta(days=6)
    horizon = timedelta(minutes=meter["minutes"])
    points = []
    for row, following in zip(meter["series"], meter["series"][1:]):
        available, last_load, prediction, source_time = row
        target_time = datetime.fromisoformat(following[3])
        if (start <= datetime.fromisoformat(available) < stop
                and target_time == datetime.fromisoformat(source_time) + horizon
                and all(isfinite(v) for v in (last_load, prediction, following[1]))):
            points.append({"time": following[3], "observed": following[1],
                           "timestral": prediction, "persistence": last_load})
    return points


def backtest(meter):
    threshold = meter["q90"]
    points = local_points(meter)
    if not points:
        raise ValueError("No matching hourly forecasts in the ERCOT evaluation window")
    source = "local"
    try:
        from benchmarks.power_grid.clickhouse import Store

        rows = [json.loads(row) for row in Store.from_env()._query(QUERY).splitlines()]
        # A partial upload must never be scored or shown as a full six-day test.
        if ([r["time"] for r in rows] == [p["time"] for p in points]
                and all(abs(r["threshold_mw"] - threshold) < 0.001 for r in rows)
                and all(isfinite(r[key]) for r in rows for key in ("observed", "timestral", "persistence"))):
            points = [{k: row[k] for k in ("time", "observed", "timestral", "persistence")} for row in rows]
            source = "clickhouse"
    except ModuleNotFoundError as exc:
        if exc.name != "requests":
            raise
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        pass  # The response exposes the provenance of the complete local fallback.

    scores = {}
    for mode in ("timestral", "persistence"):
        scores[mode] = {
            "mae": mean(abs(point[mode] - point["observed"]) for point in points),
            "detected": sum(point[mode] > threshold and point["observed"] > threshold for point in points),
            "false_alarms": sum(point[mode] > threshold and point["observed"] <= threshold for point in points),
        }
    return {"source": source, "zone": meter["id"], "threshold": threshold, "points": points, "scores": scores,
            "hours_above": sum(point["observed"] > threshold for point in points)}
