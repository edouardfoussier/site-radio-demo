# Site Radio

Site Radio helps a grid operator decide whether a power line can come out of service for maintenance. Timestral forecasts demand and generation. Grid2Op uses those forecasts to simulate how power would move through the remaining lines. Mistral Large 4 recommends whether to proceed, and the operator can approve or postpone the simulated work from the console after reviewing the forecast. An optional phone briefing explains the risk and answers follow-up questions.

![Case 14 grid in the operator console](docs/demo-case14/reseau-case14-3d.png)

## See the demo

- [Three-minute pitch](docs/demo-case14/pitch-3-min.md)
- [Recorded grid animation](docs/demo-case14/reseau-case14-3d.mp4)
- [Grid2Op backtest](docs/demo-case14/captures/02-backtest-grid2op.png) and [ERCOT demand backtest](docs/demo-case14/captures/01-backtest-ercot.png)

## Replay the maintenance decisions

From the repository root, start a local server with Python 3.11 or 3.12:

```sh
python3 site-radio-3d/operations/server.py --port 8769
```

Open [Line 19 at 18:00](http://127.0.0.1:8769/case14#ligne-19) or [Line 12 at 06:00](http://127.0.0.1:8769/case14#ligne-12). On a fresh checkout the page shows the English walkthrough from the published demo pitch. It works with the Python standard library and no accounts. With access to the team's ClickHouse archive, the same page shows the recorded charts and decision logs. Opening a private Langfuse trace requires your own account with access to the project.

If the server is already running on another port, open `/case14` on that port. The live console instructions below use port 8768.

## Architecture and data flow

[![Case 14 workflow. Timestral and a persistence baseline forecast the same maintenance window. Grid2Op estimates peak loading, Mistral recommends an action, and the operator decides. ClickHouse stores the run for replay and Langfuse traces each step.](docs/demo-case14/case14-workflow-en.svg)](docs/demo-case14/case14-workflow-en.svg)

## Run the operator console

From the repository root, using Python 3.11 or 3.12, run:

```sh
python3 -m venv site-radio-3d/operations/.venv
site-radio-3d/operations/.venv/bin/python -m pip install -r site-radio-3d/operations/requirements.txt
cp site-radio-3d/operations/.env.example site-radio-3d/operations/.env
site-radio-3d/operations/.venv/bin/python site-radio-3d/operations/server.py --port 8768
```

Open [Grid Operations](http://127.0.0.1:8768/case14/live) or [Results and architecture](http://127.0.0.1:8768/case14/resultats). The results page includes the recorded backtests. ERCOT measures forecast accuracy on historical Texas electricity demand. Case 14 measures outage decisions on a simulated grid with 14 substations and 20 lines.

For a live run, configure Timestral, Mistral, ClickHouse and Langfuse in your local environment. In the timeline, start with line 19 at 18:00, then try line 12 at 06:00. Compare the projected peak loading with the thermal limit and record an operator decision. Choose **M’appeler** after Timestral returns a recommendation to hear the briefing. This requires Twilio and a reachable HTTPS callback. [Operator setup](site-radio-3d/operations/README.md) · [Timestral server setup](timestral_api/README.md)
