"use strict";

const byId = (id) => document.getElementById(id);
const percent = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 1, maximumFractionDigits: 1,
  style: "percent",
});
const pct = (value) => percent.format(value / 100);
let runs = [];

function showPeaks(peaks) {
  const views = [
    ["Persistence · last reading", peaks.persistence],
    ["Timestral · median", peaks.median],
    ["Timestral · stress scenario", peaks.stressed],
    ["Outage replay · actual readings", peaks.replay],
  ];
  // Both panels use the same scale so switching lines preserves the visual comparison.
  const maxPeak = Math.max(...runs.flatMap((run) => Object.values(run.peaks_pct)));
  const scaleMax = Math.max(125, Math.ceil(maxPeak / 25) * 25);
  byId("case14-run").style.setProperty("--limit", (100 / scaleMax * 100) + "%");
  byId("peaks").replaceChildren();
  for (const [label, value] of views) {
    const row = document.createElement("div");
    row.className = value > 100 ? "peak excess" : "peak";
    const heading = document.createElement("div");
    heading.className = "peak-line";
    const name = document.createElement("span");
    name.textContent = label;
    const reading = document.createElement("strong");
    reading.className = "peak-value";
    reading.textContent = pct(value);
    heading.append(name, reading);
    const track = document.createElement("div");
    track.className = "peak-track";
    track.setAttribute("aria-hidden", "true");
    const fill = document.createElement("span");
    fill.className = "peak-fill";
    fill.style.width = (value / scaleMax * 100) + "%";
    track.append(fill);
    row.append(heading, track);
    byId("peaks").append(row);
  }
}

function showRun() {
  const selectedLine = location.hash === "#ligne-12" ? 12 : 19;
  byId("open-simulation").hash = "ligne-" + selectedLine;
  if (!runs.length) return;
  const run = runs.find((item) => location.hash === "#ligne-" + item.line_id) || runs[0];
  for (const link of byId("switcher").querySelectorAll("a")) {
    if (link.hash === "#ligne-" + run.line_id) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  }
  const minutes = run.intervals * run.step_minutes;
  const duration = minutes % 60 === 0 ? (minutes / 60) + " h" : minutes + " min";
  // These are simulated local clock readings. Converting to the viewer's time zone would change them.
  const at = run.timestamp.slice(11, 16);
  byId("case14-run").dataset.decision = run.decision;
  byId("request").textContent = `Line ${run.line_id} · ${at} simulated time · ${duration} maintenance window`;
  byId("decision").textContent = {
    no_go: "Postpone the outage", go: "Approve the outage", wait: "Wait before taking the line offline",
  }[run.decision];
  const peaks = run.peaks_pct;
  if (peaks.persistence <= 100 && peaks.median > 100) {
    byId("rationale").textContent = "Holding the latest readings constant would allow maintenance to proceed. With the Timestral forecast, Grid2Op predicts an overload.";
  } else if (run.decision === "go") {
    byId("rationale").textContent = "With the line out of service, forecast loading stays below the thermal limit even in the stress scenario.";
  } else {
    byId("rationale").textContent = "After assessing the outage in Grid2Op, the agent recommends delaying maintenance.";
  }
  byId("headline-peak").textContent = pct(peaks.median);
  showPeaks(peaks);
  let replayNote = `In the outage replay, line ${run.replay_critical_line} reached ${pct(peaks.replay)} of its thermal limit.`;
  if (run.replay_steps_survived < run.intervals) {
    replayNote += ` The grid stayed in operation for ${run.replay_steps_survived} of ${run.intervals} steps.`;
  }
  byId("replay-note").textContent = replayNote;
  byId("forecast").textContent = `${run.forecast_model} · ${run.series_count} series · ${duration} forecast horizon`;
  byId("agents").textContent = `${run.agent_model} · ${run.review_approved ? "reviewer endorsed the recommendation" : "reviewer rejected the recommendation"} (${run.reviewer_model})`;
  byId("approval").textContent = {
    approved: "The operator approved the outage before switching.",
    declined: "The operator declined the outage.",
    not_requested: "No switching action was submitted for approval.",
  }[run.approval];
  if (run.switch_actions === 0) {
    byId("outcome").textContent = "The line stayed in service. No switching actions were taken.";
  } else {
    const overloads = run.overloaded_line_steps === 0 ? "without overloads" : "with overloads";
    byId("outcome").textContent = `${run.switch_actions} switching ${run.switch_actions === 1 ? "action" : "actions"}, ${run.steps_played} simulated ${run.steps_played === 1 ? "step" : "steps"} ${overloads}. Measured peak: ${pct(run.executed_peak_pct)}.`;
  }
  byId("trace").href = run.trace_url;
  byId("run-id").textContent = "Run " + run.run_id;
  byId("state").hidden = true;
  byId("switcher").hidden = false;
  byId("case14-run").hidden = false;
}

async function loadRuns() {
  byId("retry").hidden = true;
  byId("state-message").textContent = "Loading both runs from ClickHouse…";
  try {
    const response = await fetch("/api/case14/runs", {cache: "no-store"});
    if (!response.ok) throw new Error("runs unavailable");
    const data = await response.json();
    if (!Array.isArray(data.runs) || data.runs.length !== 2) throw new Error("incomplete replay");
    runs = data.runs;
    showRun();
  } catch {
    runs = [];
    byId("case14-run").hidden = true;
    byId("switcher").hidden = true;
    byId("state").hidden = false;
    byId("state-message").textContent = "Could not load both runs. Check the server’s ClickHouse connection and try again.";
    byId("retry").hidden = false;
  }
}

window.addEventListener("hashchange", showRun);
byId("retry").addEventListener("click", loadRuns);
showRun();
loadRuns();
