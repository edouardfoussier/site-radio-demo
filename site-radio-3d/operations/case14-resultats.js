"use strict";

const el = (id) => document.getElementById(id);
const format = (value, digits = 0) => value.toLocaleString("en-US", {
  minimumFractionDigits: digits, maximumFractionDigits: digits,
});
const pct = (value) => format(value, 1) + "%";

async function getJSON(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function drawPlot(points, threshold) {
  const svg = el("load-plot");
  function add(tag, attrs, label) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (label) node.textContent = label;
    svg.append(node);
  }
  const traces = ["persistence", "observed", "timestral"];
  const values = points.flatMap((p) => traces.map((mode) => p[mode]));
  const bottom = Math.floor(Math.min(threshold, ...values) / 1000) * 1000;
  const top = Math.ceil(Math.max(threshold, ...values) / 1000) * 1000;
  const y = (v) => 105 - 85 * (v - bottom) / (top - bottom);
  const x = (n) => 54 + n / (points.length - 1) * 575;
  for (const level of [top, bottom]) {
    add("line", {x1: 52, x2: 629, y1: y(level), y2: y(level), class: "gridline"});
    add("text", {x: 43, y: y(level) + 4, "text-anchor": "end"}, format(level));
  }
  add("line", {x1: 52, x2: 629, y1: y(threshold), y2: y(threshold), class: "threshold"});
  for (const mode of traces) {
    const coords = points.map((p, i) => x(i).toFixed(2) + "," + y(p[mode]).toFixed(2)).join(" ");
    add("polyline", {points: coords, class: mode});
  }
  points.forEach((point, index) => {
    if (point.time.slice(11, 16) === "00:00") add("text", {x: x(index), y: 126}, point.time.slice(5, 10).replace("-", "/"));
  });
}

async function showErcot() {
  try {
    const data = await getJSON("/api/case14/resultats-ercot");
    el("data-source").textContent = data.source === "clickhouse"
      ? `Loaded ${data.points.length} forecasts from ClickHouse.`
      : "Showing the local archive. ClickHouse could not supply the complete series.";
    const scores = data.scores;
    el("gain").textContent = format((1 - scores.timestral.mae / scores.persistence.mae) * 100, 1) + "%";
    el("mae-summary").textContent = format(scores.timestral.mae) + " MW with Timestral, compared with " + format(scores.persistence.mae) + " MW with the last-value baseline.";
    el("hours").textContent = data.points.length;
    for (const [prefix, metric] of [["t", scores.timestral], ["p", scores.persistence]]) {
      el(prefix + "-mae").textContent = format(metric.mae, 2) + " MW";
      el(prefix + "-detected").textContent = metric.detected + " / " + data.hours_above;
      el(prefix + "-false").textContent = metric.false_alarms;
    }
    el("threshold-detail").textContent = "A peak hour exceeds " + format(data.threshold) + " MW, the 90th percentile of demand over seven prior calibration days. A false alarm means the forecast exceeded the threshold while measured demand stayed at or below it. These scores cover six days in one zone.";
    drawPlot(data.points, data.threshold);
    el("ercot-status").hidden = true;
    el("ercot-results").hidden = false;
  } catch {
    el("ercot-status").textContent = "The recorded ERCOT series is unavailable. Reload the page to try again.";
  }
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

async function showGrid() {
  try {
    const {runs, source, examples} = await getJSON("/api/case14/runs");
    if (source === "demo-guide") {
      for (const example of examples) {
        const card = element("article", "");
        card.className = "run-card";
        const link = element("a", "Read the line " + example.line_id + " walkthrough ↗");
        link.href = "/case14#ligne-" + example.line_id;
        card.append(link);
        el("grid-runs").append(card);
      }
      el("grid-status").textContent = "The two cases below are from the published demo walkthrough.";
      return;
    }
    for (const run of runs) {
      const card = document.createElement("article");
      const replay = run.peaks_pct.replay;
      card.className = "run-card";
      card.dataset.risk = String(!run.replay_safe);
      card.append(element("h4", "Maintenance on line " + run.line_id));
      const metrics = document.createElement("dl");
      for (const [name, value] of [
        ["Median Timestral forecast", run.peaks_pct.median],
        ["Last-value baseline forecast", run.peaks_pct.persistence],
        ["Outage replay on held-out measurements", replay],
      ]) metrics.append(element("dt", name), element("dd", pct(value)));
      card.append(metrics);
      const decision = run.decision === "go" ? "Maintenance approved" : "Maintenance postponed";
      const executed = run.executed_peak_pct == null ? "" : " · measured peak after the decision " + pct(run.executed_peak_pct);
      const outcome = element("p", decision + executed + ".");
      outcome.className = "decision";
      card.append(outcome);
      const link = element("a", "Open the run and its trace ↗");
      link.href = "/case14#ligne-" + run.line_id;
      card.append(link);
      el("grid-runs").append(card);
    }
    el("grid-status").hidden = true;
  } catch {
    el("grid-status").textContent = "The maintenance decisions are temporarily unavailable. Reload the page to try again.";
  }
}

showErcot();
showGrid();
