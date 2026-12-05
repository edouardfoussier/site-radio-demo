"""Timestral forecasting server with an OpenAI-style HTTP API.

Run:  uv run uvicorn server:app --host 0.0.0.0 --port 8000

Env:
  TIMESTRAL_MODEL    default model id (timestral-5m | 28m | 123m | 209m). Default: timestral-209m
  TIMESTRAL_API_KEY  if set, every /v1 call needs `Authorization: Bearer <key>`
  TIMESTRAL_DEVICE   cpu | cuda | mps. Default: cuda when available, else cpu
  TIMESTRAL_BATCH    max series per forward pass. Default: 64
"""

import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # xet transfers stall on some networks

import numpy as np
import torch
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from timestral import TimestralForecaster

MODELS = {
    "timestral-5m": "mistralai/Timestral-5M",
    "timestral-28m": "mistralai/Timestral-28M",
    "timestral-123m": "mistralai/Timestral-123M",
    "timestral-209m": "mistralai/Timestral-209M",
}
DEFAULT_MODEL = os.environ.get("TIMESTRAL_MODEL", "timestral-209m")
API_KEY = os.environ.get("TIMESTRAL_API_KEY")
DEVICE = os.environ.get("TIMESTRAL_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
BATCH = int(os.environ.get("TIMESTRAL_BATCH", "64"))
MAX_HORIZON = 4096

Number = float | None  # null = missing value
Row = list[Number]

_forecasters: dict[str, TimestralForecaster] = {}
_load_lock = threading.Lock()
_infer_lock = threading.Lock()


def get_forecaster(model: str) -> TimestralForecaster:
    if model not in MODELS:
        raise HTTPException(404, f"unknown model '{model}', available: {list(MODELS)}")
    with _load_lock:
        if model not in _forecasters:
            cache = os.environ.get("TIMESTRAL_WEIGHTS_DIR")
            local = Path(cache) / MODELS[model].split("/")[-1] if cache else None
            source = str(local) if local and local.is_dir() else MODELS[model]
            _forecasters[model] = TimestralForecaster.from_pretrained(source, device=DEVICE)
        return _forecasters[model]


def check_key(authorization: str | None = Header(default=None)) -> None:
    if API_KEY and authorization != f"Bearer {API_KEY}":
        raise HTTPException(401, "invalid or missing API key (Authorization: Bearer <key>)")


class Series(BaseModel):
    id: str | None = None
    values: Row | list[Row] = Field(description="(T,) for one variate, or (V, T) for variates forecast jointly")
    past_covariates: list[Row] | None = Field(None, description="(C, T): known over the context only")
    known_covariates: list[Row] | None = Field(None, description="(C, T + horizon): known over context and horizon")
    actuals: Row | list[Row] | None = Field(None, description="(horizon,) or (V, horizon): what really happened, to score a backtest")


class ForecastRequest(BaseModel):
    model: str = DEFAULT_MODEL
    series: list[Series | Row]
    horizon: int = Field(ge=1, le=MAX_HORIZON)
    quantiles: list[float] = Field([0.1, 0.5, 0.9], description="empty list = all 21 levels")


def _arr(x: Any, ndim: int, name: str) -> np.ndarray:
    a = np.array(x, dtype=np.float64)  # None -> nan
    if a.ndim == ndim - 1:
        a = a[None]
    if a.ndim != ndim or a.shape[-1] == 0:
        raise HTTPException(422, f"{name}: expected a non-empty {ndim - 1}D or {ndim}D array, got shape {a.shape}")
    return a


def _left_pad(a: np.ndarray, length: int) -> np.ndarray:
    pad = length - a.shape[-1]
    return a if pad == 0 else np.concatenate([np.full((*a.shape[:-1], pad), np.nan), a], axis=-1)


def _clean(a: np.ndarray) -> Any:
    if a.ndim > 1:
        return [_clean(x) for x in a]
    return [float(v) if np.isfinite(v) else None for v in a]  # JSON has no NaN


def _scores(q: np.ndarray, levels: np.ndarray, actual: np.ndarray) -> dict[str, Any]:
    """q: (V, H, Q) forecast, actual: (V, H). NaN actuals are skipped."""
    ok = np.isfinite(actual)
    if not ok.any():
        return {}
    err = actual[..., None] - q
    pinball = np.maximum(levels * err, (levels - 1) * err)[ok]
    med = q[..., list(levels).index(0.5)]
    lo, hi = q[..., list(levels).index(0.1)], q[..., list(levels).index(0.9)]
    pit = np.full(actual.shape, np.nan)
    for v, h in zip(*np.nonzero(ok)):
        pit[v, h] = np.interp(actual[v, h], q[v, h], levels, left=0.0, right=1.0)
    return {
        "mae": float(np.abs(actual - med)[ok].mean()),
        "pinball": float(pinball.mean()),
        "wql": float(2 * pinball.mean(axis=-1).sum() / max(np.abs(actual[ok]).sum(), 1e-9)),
        "coverage_80": float(((actual >= lo) & (actual <= hi))[ok].mean()),
        "pit": [None if not np.isfinite(p) else round(float(p), 4) for p in pit.ravel()] if pit.shape[0] == 1
        else [[None if not np.isfinite(p) else round(float(p), 4) for p in row] for row in pit],
    }


def run_forecast(req: ForecastRequest) -> dict[str, Any]:
    fc = get_forecaster(req.model)
    levels = np.array(fc.quantile_levels)
    wanted = req.quantiles or list(fc.quantile_levels)
    for lv in wanted:
        if lv not in fc.quantile_levels:
            raise HTTPException(422, f"quantile {lv} not available, choose from {list(fc.quantile_levels)}")
    q_idx = [fc.quantile_levels.index(lv) for lv in wanted]
    if not req.series:
        raise HTTPException(422, "series is empty")

    items = []
    for i, s in enumerate(req.series):
        if not isinstance(s, Series):
            s = Series(values=s)
        ctx = _arr(s.values, 2, f"series[{i}].values")
        t = ctx.shape[-1]
        past = None if s.past_covariates is None else _arr(s.past_covariates, 2, f"series[{i}].past_covariates")
        known = None if s.known_covariates is None else _arr(s.known_covariates, 2, f"series[{i}].known_covariates")
        if past is not None and past.shape[-1] != t:
            raise HTTPException(422, f"series[{i}].past_covariates must have {t} steps, got {past.shape[-1]}")
        if known is not None and known.shape[-1] != t + req.horizon:
            raise HTTPException(422, f"series[{i}].known_covariates must have {t + req.horizon} steps (context + horizon), got {known.shape[-1]}")
        actual = None if s.actuals is None else _arr(s.actuals, 2, f"series[{i}].actuals")
        if actual is not None and actual.shape != (ctx.shape[0], req.horizon):
            raise HTTPException(422, f"series[{i}].actuals must have shape ({ctx.shape[0]}, {req.horizon}), got {actual.shape}")
        items.append({"i": i, "id": s.id, "ctx": ctx, "past": past, "known": known, "actual": actual})

    # Series are batched by layout (variates, covariate counts) and left-padded with NaN (= missing).
    groups: dict[tuple, list[dict]] = {}
    for it in items:
        key = (it["ctx"].shape[0], None if it["past"] is None else it["past"].shape[0], None if it["known"] is None else it["known"].shape[0])
        groups.setdefault(key, []).append(it)

    t0 = time.perf_counter()
    out: list[dict | None] = [None] * len(items)
    with _infer_lock:
        for group in groups.values():
            for start in range(0, len(group), BATCH):
                chunk = group[start:start + BATCH]
                tmax = max(it["ctx"].shape[-1] for it in chunk)
                kwargs = {}
                if chunk[0]["past"] is not None:
                    kwargs["past_covariates"] = np.stack([_left_pad(it["past"], tmax) for it in chunk])
                if chunk[0]["known"] is not None:
                    kwargs["known_covariates"] = np.stack([_left_pad(it["known"], tmax + req.horizon) for it in chunk])
                res = fc.forecast(np.stack([_left_pad(it["ctx"], tmax) for it in chunk]), prediction_length=req.horizon, **kwargs)
                quant = res.quantiles.float().cpu().numpy().astype(np.float64)  # (B, V, H, Q)
                for it, q in zip(chunk, quant):
                    uni = q.shape[0] == 1
                    entry = {
                        "id": it["id"],
                        "index": it["i"],
                        "quantiles": {str(lv): _clean(q[0, :, k] if uni else q[:, :, k]) for lv, k in zip(wanted, q_idx)},
                    }
                    if it["actual"] is not None:
                        entry["scores"] = _scores(q, levels, it["actual"])
                    out[it["i"]] = entry
    return {
        "object": "forecast",
        "id": f"fc-{uuid.uuid4().hex[:12]}",
        "created": int(time.time()),
        "model": req.model,
        "horizon": req.horizon,
        "quantile_levels": wanted,
        "data": out,
        "usage": {
            "series": len(items),
            "context_points": int(sum(it["ctx"].size for it in items)),
            "latency_ms": round((time.perf_counter() - t0) * 1000),
            "device": DEVICE,
        },
    }


app = FastAPI(title="Timestral API", version="1.0")


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "device": DEVICE, "default_model": DEFAULT_MODEL, "loaded": list(_forecasters)}


@app.get("/v1/models", dependencies=[Depends(check_key)])
def list_models() -> dict[str, Any]:
    return {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "mistralai", "hf_repo": r} for m, r in MODELS.items()]}


@app.post("/v1/forecast", dependencies=[Depends(check_key)])
def forecast(req: ForecastRequest) -> dict[str, Any]:
    return run_forecast(req)


@app.get("/v1/forecast.csv", dependencies=[Depends(check_key)], response_class=PlainTextResponse)
def forecast_csv(
    values: str = Query(description="comma-separated history, oldest first; empty field = missing"),
    horizon: int = Query(ge=1, le=MAX_HORIZON),
    quantiles: str = "0.1,0.5,0.9",
    model: str = DEFAULT_MODEL,
) -> str:
    """One univariate series in, one CSV row per future step out. Made for ClickHouse `url()`."""
    try:
        vals = [float(v) if v.strip() else None for v in values.split(",")]
        levels = [float(q) for q in quantiles.split(",")]
    except ValueError as e:
        raise HTTPException(422, f"could not parse numbers: {e}")
    res = run_forecast(ForecastRequest(model=model, series=[vals], horizon=horizon, quantiles=levels))
    cols = res["data"][0]["quantiles"]
    lines = ["step," + ",".join(f"q{round(lv * 100)}" for lv in levels)]
    lines += [f"{h + 1}," + ",".join(repr(cols[str(lv)][h]) for lv in levels) for h in range(horizon)]
    return "\n".join(lines) + "\n"


class ChatRequest(BaseModel):
    model: str = DEFAULT_MODEL
    messages: list[dict[str, Any]]
    stream: bool = False


@app.post("/v1/chat/completions", dependencies=[Depends(check_key)])
def chat_completions(req: ChatRequest) -> dict[str, Any]:
    """OpenAI chat shim: the last user message is the JSON body of /v1/forecast; the reply is the forecast as JSON."""
    if req.stream:
        raise HTTPException(400, "stream=true is not supported")
    content = next((m.get("content") for m in reversed(req.messages) if m.get("role") == "user"), None)
    if not isinstance(content, str):
        raise HTTPException(422, "need a user message whose content is a JSON string: {\"series\": [[...]], \"horizon\": 28}")
    try:
        body = json.loads(content)
        fr = ForecastRequest(**{"model": req.model, **body})
    except Exception as e:
        raise HTTPException(422, f"user message must be the JSON body of /v1/forecast: {e}")
    res = run_forecast(fr)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": res["created"],
        "model": req.model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(res)}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
