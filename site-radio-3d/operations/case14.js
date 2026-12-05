"use strict";

const byId = (id) => document.getElementById(id);
const percent = new Intl.NumberFormat("fr-FR", {
  minimumFractionDigits: 1, maximumFractionDigits: 1,
  style: "percent",
});
const pct = (value) => percent.format(value / 100);
let runs = [];

function showPeaks(peaks) {
  const views = [
    ["Dernière valeur connue", peaks.persistence],
    ["Timestral · médiane", peaks.median],
    ["Timestral · scénario prudent", peaks.stressed],
    ["Rejeu avec les mesures futures", peaks.replay],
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
  const at = run.timestamp.slice(11, 16).replace(":", " h ");
  byId("case14-run").dataset.decision = run.decision;
  byId("request").textContent = `Ligne ${run.line_id} · ${at} simulées · maintenance de ${duration}`;
  byId("decision").textContent = {
    no_go: "Reporter la coupure", go: "Autoriser la coupure", wait: "Attendre avant de couper",
  }[run.decision];
  const peaks = run.peaks_pct;
  if (peaks.persistence <= 100 && peaks.median > 100) {
    byId("rationale").textContent = "Prolonger la dernière mesure autoriserait la maintenance. Avec les prévisions de Timestral, Grid2Op détecte une surcharge.";
  } else if (run.decision === "go") {
    byId("rationale").textContent = "Avec la ligne hors service, les charges prévues restent sous la limite, même dans le scénario prudent.";
  } else {
    byId("rationale").textContent = "L’agent recommande de différer la maintenance après avoir évalué la coupure dans Grid2Op.";
  }
  byId("headline-peak").textContent = pct(peaks.median);
  showPeaks(peaks);
  let replayNote = `Dans le rejeu de la coupure, la ligne ${run.replay_critical_line} atteint ${pct(peaks.replay)} de sa limite.`;
  if (run.replay_steps_survived < run.intervals) {
    replayNote += ` Le réseau tient ${run.replay_steps_survived} pas sur ${run.intervals}.`;
  }
  byId("replay-note").textContent = replayNote;
  byId("forecast").textContent = `${run.forecast_model} · ${run.series_count} séries sur ${duration}`;
  byId("agents").textContent = `${run.agent_model} · ${run.review_approved ? "revue favorable" : "revue défavorable"} (${run.reviewer_model})`;
  byId("approval").textContent = {
    approved: "Accord enregistré avant la manœuvre.",
    declined: "L’opérateur a refusé la manœuvre.",
    not_requested: "Aucune manœuvre soumise à l’opérateur.",
  }[run.approval];
  if (run.switch_actions === 0) {
    byId("outcome").textContent = "Ligne maintenue en service. Aucune commutation.";
  } else {
    const overloads = run.overloaded_line_steps === 0 ? "sans surcharge" : "avec surcharge";
    byId("outcome").textContent = `${run.switch_actions} commutation, ${run.steps_played} pas simulés ${overloads}. Pic mesuré de ${pct(run.executed_peak_pct)}.`;
  }
  byId("trace").href = run.trace_url;
  byId("run-id").textContent = "Run " + run.run_id;
  byId("state").hidden = true;
  byId("switcher").hidden = false;
  byId("case14-run").hidden = false;
}

async function loadRuns() {
  byId("retry").hidden = true;
  byId("state-message").textContent = "Lecture des deux runs dans ClickHouse…";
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
    byId("state-message").textContent = "Impossible de lire les deux runs dans ClickHouse. Vérifiez la connexion du serveur.";
    byId("retry").hidden = false;
  }
}

window.addEventListener("hashchange", showRun);
byId("retry").addEventListener("click", loadRuns);
showRun();
loadRuns();
