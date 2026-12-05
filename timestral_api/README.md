# Timestral API

Timestral is not served by the Mistral API, so this is our own server: a small FastAPI app
around `mistralai/timestral` with an OpenAI-style interface (Bearer key, `/v1/models`,
JSON in and out). It runs on a plain CPU.

## Use the shared instance

`TIMESTRAL_URL=https://timestral.edouardfoussier.com` (Timestral-209M on a GPU). Ask the team
channel for `TIMESTRAL_API_KEY`; never commit it.

```bash
curl -s $TIMESTRAL_URL/v1/forecast \
  -H "Authorization: Bearer $TIMESTRAL_API_KEY" -H "Content-Type: application/json" \
  -d '{"series": [[10,12,11,13,15,14,16,18,17,19,21,20]], "horizon": 3}'
```

```python
import os, httpx

r = httpx.post(
    f"{os.environ['TIMESTRAL_URL']}/v1/forecast",
    headers={"Authorization": f"Bearer {os.environ['TIMESTRAL_API_KEY']}"},
    json={
        "series": [{"id": "store_1", "values": history}],   # many series per call is fine
        "horizon": 28,
        "quantiles": [0.1, 0.5, 0.9],
    },
    timeout=120,
)
q = r.json()["data"][0]["quantiles"]      # {"0.1": [...28], "0.5": [...], "0.9": [...]}
```

## Run your own

This folder is its own uv project, separate from the workbench's root environment
(it needs PyTorch).

```bash
cd timestral_api
uv sync --locked
TIMESTRAL_API_KEY=choose-a-key uv run uvicorn server:app --host 0.0.0.0 --port 8000
```

The first request downloads the weights (837 MB for the default 209M model). Set
`TIMESTRAL_MODEL=timestral-28m` (111 MB) to start faster. Interactive docs are at `/docs`.

| env | default | meaning |
|---|---|---|
| `TIMESTRAL_MODEL` | `timestral-209m` | `timestral-5m`, `-28m`, `-123m` or `-209m` |
| `TIMESTRAL_API_KEY` | unset (open) | required as `Authorization: Bearer <key>` when set |
| `TIMESTRAL_DEVICE` | `cuda` if available, else `cpu` | |
| `TIMESTRAL_BATCH` | `64` | series per forward pass |

## Endpoints

### `POST /v1/forecast`

```jsonc
{
  "model": "timestral-209m",          // optional
  "horizon": 28,
  "quantiles": [0.1, 0.5, 0.9],       // any of the 21 levels: 0.01, 0.05, 0.1 … 0.9, 0.95, 0.99. [] = all
  "series": [
    [1, 2, null, 4],                  // a bare list works; null = missing value
    {
      "id": "zoneA",
      "values": [[...load], [...solar]],          // (T,) or (variates, T): variates are forecast jointly
      "past_covariates": [[...]],                 // (C, T)            optional
      "known_covariates": [[...temperature]],     // (C, T + horizon)  optional, e.g. a weather forecast
      "actuals": [[...], [...]]                   // (horizon,) or (variates, horizon): turns the call into a backtest
    }
  ]
}
```

Series in one call can have different lengths. The response keeps the input order:

```jsonc
{
  "object": "forecast", "id": "fc-…", "created": 1796466460, "model": "timestral-209m",
  "horizon": 28, "quantile_levels": [0.1, 0.5, 0.9],
  "data": [{
    "id": "zoneA", "index": 1,
    "quantiles": {"0.1": [...], "0.5": [...], "0.9": [...]},   // each (horizon,) or (variates, horizon)
    "scores": {                                               // only when "actuals" was sent
      "mae": 1.2,            // median forecast vs actual
      "pinball": 0.40,       // mean quantile loss over all 21 levels
      "wql": 0.018,          // weighted quantile loss, scale-free: compare across series
      "coverage_80": 0.83,   // share of actuals inside [q10, q90]; 0.8 is ideal
      "pit": [0.31, 0.97, …] // where each actual fell in the forecast distribution: near 0 or 1 = anomaly
    }
  }],
  "usage": {"series": 2, "context_points": 900, "latency_ms": 60, "device": "cpu"}
}
```

Store `created` and `model` with every forecast you write to ClickHouse: the rules ask for
when each forecast was made and with which model size.

**Backtest**: send the history up to a cutoff as `values` and what happened next as `actuals`.
**Anomaly score**: same call; `pit` at 0 or 1 means the actual fell outside the whole forecast range.

### `GET /v1/forecast.csv`

One univariate series in the query string, one CSV row per future step. This is how you
forecast from SQL with ClickHouse `url()`; the history comes from a subquery:

```sql
WITH (
    SELECT arrayStringConcat(groupArray(toString(value)), ',')
    FROM (SELECT value FROM my_series WHERE series_id = 'load_3' ORDER BY ts)
) AS hist
SELECT *
FROM url(
    concat('https://timestral.edouardfoussier.com/v1/forecast.csv?horizon=28&quantiles=0.1,0.5,0.9&values=', hist),
    CSVWithNames,
    'step UInt32, q10 Float64, q50 Float64, q90 Float64',
    headers('Authorization' = 'Bearer <key>')
)
```

Tested with the ClickHouse engine (chDB) on a 200-point series; not yet from ClickHouse Cloud.
The history travels in the URL, so keep it to a few thousand points per call. For many series
at once, call `POST /v1/forecast` from Python and insert the result.

### `POST /v1/chat/completions`

For OpenAI clients: the last user message is the JSON body of `/v1/forecast` as a string, and the
assistant message is the forecast as a JSON string. No streaming.

### `GET /v1/models`, `GET /health`

## As a tool for Mistral Large 4

```python
FORECAST_TOOL = {
    "type": "function",
    "function": {
        "name": "forecast",
        "description": "Probabilistic forecast of one or more time series with Timestral. "
                       "Returns q10/q50/q90 per future step.",
        "parameters": {
            "type": "object",
            "properties": {
                "series": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                           "description": "One list of past values per series, oldest first."},
                "horizon": {"type": "integer", "description": "Number of future steps."},
            },
            "required": ["series", "horizon"],
        },
    },
}
```

Prefer passing the agent a series *name* and letting your tool code fetch the values from
ClickHouse, so long histories never go through the LLM context.

## Speed

365-point series, 28 steps ahead:

| where | model | series | time |
|---|---|---|---|
| shared instance (GPU) | `timestral-209m` | 2,048 | 3.3 s |
| Apple M2 CPU | `timestral-209m` | 256 | 3.6 s |
| Apple M2 CPU | `timestral-28m` | 512 | 1.2 s |
