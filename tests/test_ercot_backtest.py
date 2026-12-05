"""Verify the displayed six-day result and the fallback during a partial cloud import."""
import json
import importlib
from pathlib import Path
from unittest.mock import Mock

import pytest


OPERATIONS = Path(__file__).resolve().parents[1] / "site-radio-3d" / "operations"


def test_result_matches_archived_targets_and_ignores_partial_cloud_copy(monkeypatch):
    monkeypatch.syspath_prepend(str(OPERATIONS))
    ercot_backtest = importlib.import_module("ercot_backtest")
    meter = json.loads((OPERATIONS / "meter.json").read_text())["ercot"]
    points = ercot_backtest.local_points(meter)
    rows = [dict(p, threshold_mw=meter["q90"]) for p in points]
    client = Mock()
    monkeypatch.setattr("benchmarks.power_grid.clickhouse.Store.from_env", lambda: client)
    for data, source in ((rows[:-1], "local"), (rows, "clickhouse")):
        client._query.return_value = b"\n".join(json.dumps(r).encode() for r in data)
        result = ercot_backtest.backtest(meter)
        assert result["source"] == source
        assert len(result["points"]) == 144
        assert result["points"][0]["time"] == "2021-07-25T00:00:00"
        assert result["points"][-1]["time"] == "2021-07-30T23:00:00"
        assert result["hours_above"] == 44
        assert result["scores"]["timestral"] == {"mae": pytest.approx(112.04, abs=.01),
                                                 "detected": 43, "false_alarms": 0}
        assert result["scores"]["persistence"] == {"mae": pytest.approx(627.58, abs=.01),
                                                   "detected": 38, "false_alarms": 6}
