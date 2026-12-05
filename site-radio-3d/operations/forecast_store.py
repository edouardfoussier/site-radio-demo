"""Embedded ClickHouse for observations, Timestral SQL calls and the decision ledger."""
import json
import math
import os
from pathlib import Path
import threading
from contextlib import nullcontext
from urllib.parse import urlencode

from chdb.session import Session as ClickHouse

DB_PATH = Path(__file__).resolve().parents[2] / "runs/site-radio/clickhouse"
CONTEXT = 96
HORIZON = 3
FORECAST_SQL = """
WITH (SELECT arrayStringConcat(groupArray(toString(v)), ',') FROM
       (SELECT values[{column:UInt8}] AS v FROM site_observations FINAL
        WHERE tick BETWEEN {first:UInt32} AND {cut:UInt32} ORDER BY tick)) AS history
SELECT step, q10, q50, q90 FROM url(concat({url:String}, history), CSVWithNames,
    'step UInt32, q10 Float64, q50 Float64, q90 Float64' AUTH) ORDER BY step
SETTINGS http_connection_timeout=3, http_receive_timeout=35, http_max_tries=1
"""


class ForecastStore:
    def __init__(self, rows, path=DB_PATH):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = ClickHouse(str(path))
        self.lock = threading.Lock()
        self.endpoint = os.getenv("TIMESTRAL_URL", "http://127.0.0.1:8766").rstrip("/")
        self.model = os.getenv("TIMESTRAL_MODEL", "timestral-5m")
        self.key = os.getenv("TIMESTRAL_API_KEY", "")
        self.query("CREATE TABLE IF NOT EXISTS site_observations (tick UInt32, observed_at String, values Array(Float64)) ENGINE=ReplacingMergeTree ORDER BY tick")
        self.query("CREATE TABLE IF NOT EXISTS site_forecasts (session String, trace String, cutoff UInt32, observed_at String, model String, signal String, horizon_min UInt8, q10 Float64, q50 Float64, q90 Float64, issued_at DateTime64(3) DEFAULT now64(3)) ENGINE=MergeTree ORDER BY (session, cutoff, signal, horizon_min)")
        self.query("CREATE TABLE IF NOT EXISTS site_events (session String, trace String, tick UInt32, event String, payload String, recorded_at DateTime64(3) DEFAULT now64(3)) ENGINE=MergeTree ORDER BY (session,tick,recorded_at)")
        if int(self.query("SELECT count() AS n FROM site_observations FINAL")[0]["n"]) != len(rows):
            records = [dict(tick=i, observed_at=r["time"], values=r["ret"]+[r["arrivals"]]) for i,r in enumerate(rows)]
            self.insert("site_observations", records)

    def query(self, sql, params=None, span=None):
        with span("clickhouse.query", {"sql": sql}) if span else nullcontext():
            with self.lock:
                try:
                    result = self.db.query(sql, "JSONEachRow", params=params or {})
                except Exception:
                    if params and "token" in params:
                        raise RuntimeError("Authenticated Timestral SQL request failed") from None
                    raise
                return [json.loads(line) for line in str(result).splitlines() if line]

    def insert(self, table, records, span=None):
        with span("clickhouse.insert", {"table": table, "rows": len(records)}) if span else nullcontext():
            data = "\n".join(json.dumps(r, allow_nan=False) for r in records)
            self.query(f"INSERT INTO {table} FORMAT JSONEachRow\n" + data)

    def forecast(self, session, trace, tick, timestamp, zone, span=None):
        params = dict(first=tick-CONTEXT+1, cut=tick, url=self.endpoint+"/v1/forecast.csv?"+
                      urlencode(dict(model=self.model, horizon=HORIZON, quantiles="0.1,0.5,0.9"))+"&values=")
        auth = ""
        if self.key:
            auth = ", headers('Authorization' = {token:String})"
            params["token"] = "Bearer " + self.key
        result = {}
        records = []
        for signal, column in [(f"CDZ{zone}", zone), ("arrivals", 7)]:
            points = self.query(FORECAST_SQL.replace(" AUTH", auth), dict(**params, column=column), span)
            if [r["step"] for r in points] != [1, 2, 3] or any(
                not all(math.isfinite(r[q]) for q in ("q10","q50","q90")) or
                not r["q10"] <= r["q50"] <= r["q90"] for r in points
            ):
                raise ValueError("Invalid Timestral forecast")
            result[signal] = points
            records.extend(dict(session=session, trace=trace, cutoff=tick, observed_at=timestamp,
                                model=self.model, signal=signal, horizon_min=p["step"]*5,
                                q10=p["q10"], q50=p["q50"], q90=p["q90"]) for p in points)
        self.insert("site_forecasts", records, span)
        return dict(model=self.model, cutoff=tick, zone=zone, time=timestamp, signals=result)

    def event(self, session, trace, tick, kind, payload, span=None):
        self.insert("site_events", [dict(session=session, trace=trace, tick=tick,
                    event=kind, payload=json.dumps(payload, ensure_ascii=False))], span)
