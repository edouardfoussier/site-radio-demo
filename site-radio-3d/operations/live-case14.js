"use strict";

const el = (id) => document.getElementById(id);
const modes = ["timestral", "persistence"];
const results = new Map();
const errors = new Map();
const loading = new Set();
const en = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1, minimumFractionDigits: 1 });
const formatPeak = (value) => (Number.isFinite(value) ? en.format(value) + "%" : "unavailable");
let selection = 0;
let busy = "";
let statusMessage = "";
let actionFailed = false;
let lastFeed;
let networkScene = null;
let streamDraft = null;
let assessmentActivity = null;
let pendingQuestion = "";
let archiveBusy = false;
let archiveMessage = "";
let callRequestId = null;
let phonePoll;
let topologyReady = false;
let dismissedPreview = null;
let preparingPhoneRun = false;
const activePhoneStates = new Set(["queued", "initiated", "ringing", "in-progress", "ending"]);
const compactHud = matchMedia("(max-width: 720px)");

function line() { return Number(el("live-line").value); }
function hour() { return Number(el("live-hour").value); }
function clock(hour) { return `${String(hour).padStart(2, "0")}:00`; }
function currentRun() { return results.get("timestral"); }

function responseError(reply, status) {
  return Object.assign(new Error(reply?.message || reply?.error || "The server could not process this request."), {
    status, stage: reply?.stage, partial: reply?.partial,
  });
}

async function request(path, data, onEvent) {
  const options = { cache: "no-store" };
  if (data !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    if (onEvent) options.headers.Accept = "application/x-ndjson";
    options.body = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch("/api/case14/" + path, options);
  } catch {
    throw new Error("Server connection interrupted. Try again.");
  }

  if (response.headers.get("Content-Type")?.startsWith("application/x-ndjson")) {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    const handleRow = (row) => {
      if (!row.trim()) return null;
      const event = JSON.parse(row);
      if (event.type === "result") return event;
      onEvent?.(event);
      return null;
    };
    try {
      while (true) {
        const { value, done } = await reader.read();
        const lines = (buffer + (value ?? "")).split("\n");
        buffer = done ? "" : lines.pop();
        for (const row of lines) {
          const result = handleRow(row);
          if (!result) continue;
          if (result.status >= 400) throw responseError(result.data, result.status);
          return result.data;
        }
        if (done) throw new Error("Reply stream ended before confirmation.");
      }
    } catch (error) {
      if (error instanceof SyntaxError || error instanceof TypeError) {
        throw new Error("Reply stream interrupted. Try again.");
      }
      throw error;
    } finally {
      reader.releaseLock();
    }
  }

  const reply = await response.json().catch(() => ({}));
  if (!response.ok) throw responseError(reply, response.status);
  return reply;
}

function svg(tag, attributes) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

function drawMap(topology) {
  const map = el("grid-map");
  const stations = topology.substations;
  const lines = topology.lines;
  const xs = stations.map((station) => station.x);
  const ys = stations.map((station) => station.y);
  // Grid2Op supplies a schematic layout in arbitrary units.
  const extent = (values) => [Math.min(...values), Math.max(...values) - Math.min(...values) || 1];
  const [left, width] = extent(xs);
  const [bottom, height] = extent(ys);
  const positions = new Map(stations.map((station) => [station.id, {
    x: 30 + 480 * (station.x - left) / width,
    y: 217 - 194 * (station.y - bottom) / height,
  }]));
  el("map-counts").textContent = "· " + stations.length + " substations · " + lines.length + " lines";
  const title = svg("title", { id: "grid-description" });
  title.textContent = "Case14 grid. Maintenance line " + line();
  map.replaceChildren(title);
  el("map-status").hidden = true;

  // Separate parallel circuits visually while retaining both real endpoints.
  const circuits = new Map();
  const flow = svg("g", {"aria-hidden": "true", "pointer-events": "none"});
  for (const edge of lines) {
    const pair = [edge.from_substation, edge.to_substation].sort((a, b) => a - b).join(":");
    if (!circuits.has(pair)) circuits.set(pair, []);
    circuits.get(pair).push(edge);
  }
  for (const group of circuits.values()) {
    group.forEach((edge, index) => {
      const first = positions.get(Math.min(edge.from_substation, edge.to_substation));
      const last = positions.get(Math.max(edge.from_substation, edge.to_substation));
      const distance = Math.hypot(last.x - first.x, last.y - first.y) || 1;
      const offset = (index - (group.length - 1) / 2) * 23;
      const cx = (first.x + last.x) / 2 - offset * (last.y - first.y) / distance;
      const cy = (first.y + last.y) / 2 + offset * (last.x - first.x) / distance;
      const d = `M ${first.x} ${first.y} Q ${cx} ${cy} ${last.x} ${last.y}`;
      const path = svg("path", {
        class: "grid-edge",
        "data-line-id": edge.id,
        d,
      });
      const hint = svg("title", {});
      hint.textContent = `Line ${edge.id} · substations ${edge.from_substation} & ${edge.to_substation}`;
      path.append(hint);
      map.append(path);
      flow.append(svg("path", {class: "grid-flow", "data-flow-line": edge.id, d, pathLength: 100}));
    });
  }
  map.append(flow);
  for (const [id, point] of positions) {
    const node = svg("circle", { class: "grid-station", cx: point.x, cy: point.y, r: 10 });
    const label = svg("text", { class: "grid-label", x: point.x, y: point.y });
    label.textContent = id;
    map.append(node, label);
  }
  map.append(svg("g", { id: "grid-tags", "aria-hidden": "true", "pointer-events": "none" }));
}

function setSchematicVisible(visible) {
  if (visible && compactHud.matches && !el("deck").classList.contains("fallback-2d")) setChatVisible(false);
  el("schematic-hud").hidden = !visible;
  el("toggle-schematic").setAttribute("aria-pressed", String(visible));
  if (visible) showMap(currentRun(), forecastStage(currentRun()), true);
}

function setChatVisible(visible) {
  if (visible && compactHud.matches && !el("deck").classList.contains("fallback-2d")) setSchematicVisible(false);
  el("chat-hud").hidden = !visible;
  el("toggle-chat").setAttribute("aria-pressed", String(visible));
  if (visible) el("chat-feed").scrollTop = el("chat-feed").scrollHeight;
}

function sceneUnavailable() {
  const previous = networkScene;
  networkScene = null;
  previous?.dispose();
  el("deck").classList.add("fallback-2d");
  el("grid-scene3d").hidden = true;
  el("map-camera-tools").hidden = true;
  el("crew-status").hidden = true;
  setSchematicVisible(true);
  el("toggle-schematic").disabled = true;
  el("map-view-note").textContent = "Showing 2D schematic. WebGL 3D view is unavailable.";
  el("map-view-note").hidden = false;
}

function openMap(topology) {
  const selectedLine = line();
  const choices = [...topology.lines].sort((a, b) => a.id - b.id);
  el("live-line").replaceChildren(...choices.map((edge) =>
    new Option(`Line ${edge.id} · ${edge.from_substation}–${edge.to_substation}`, edge.id)));
  el("live-line").value = String(choices.some((edge) => edge.id === initialLine) ? initialLine : selectedLine);
  topologyReady = true;
  drawMap(topology);
  const container = el("grid-scene3d");
  container.hidden = false;
  try {
    networkScene = window.Case14Scene?.create(container, topology, {
      onUnavailable: () => { if (networkScene) sceneUnavailable(); },
      onCrew: (state, lineId) => {
        const status = el("crew-status");
        status.hidden = false;
        status.dataset.state = state;
        status.textContent = {
          driving: `Truck en route to line ${lineId}`,
          waiting: `Truck waiting at line ${lineId}`,
          returning: "Truck returning to depot",
          depot: "Truck back at depot",
        }[state];
      },
    });
  } catch {
    networkScene = null;
  }
  if (!networkScene) {
    sceneUnavailable();
    render();
    return;
  }
  el("map-camera-tools").hidden = false;
  networkScene.setActive(!document.hidden);
  render();
}

function usableAssessment(run) {
  const a = run?.assessment;
  return a && ["go", "caution", "no_go"].includes(a.verdict) && Number.isFinite(a.loading_limit_pct)
    && a.loading_limit_pct > 0 && (Number.isFinite(a.peak_pct) || a.grid_failure === true)
    && (run.mode !== "timestral" || Number.isFinite(a.stressed_peak_pct) || a.stressed_grid_failure === true);
}

function canDecide(run) {
  return run?.status === "pending" && run.session_active !== false && run.archive_status !== "unavailable"
    && !errors.has("timestral") && !loading.has("timestral") && usableAssessment(run)
    && ["postpone", "proceed"].includes(run.recommendation);
}

function forecastStage(run) {
  if (run?.outcome) return "completed";
  if (!usableAssessment(run)) {
    if (errors.has("timestral")) return "error";
    return loading.size ? "loading" : "idle";
  }
  const a = run.assessment;
  if (a.verdict === "no_go" || a.grid_failure || a.peak_pct > a.loading_limit_pct) return "danger";
  if (a.verdict === "caution" || a.stressed_grid_failure || a.stressed_peak_pct > a.loading_limit_pct) return "caution";
  return a.verdict === "go" ? "safe" : "error";
}

function exposedLine(a) {
  if (!a) return null;
  if (a.peak_pct > a.loading_limit_pct) return Number.isInteger(a.critical_line) ? a.critical_line : null;
  if (a.stressed_peak_pct > a.loading_limit_pct && Number.isInteger(a.stressed_critical_line)) return a.stressed_critical_line;
  return null;
}

function pulseOnce(node, key) {
  if ((node.dataset.pulseKey || "") === key) return;
  node.dataset.pulseKey = key;
  node.classList.toggle("alerting", Boolean(key));
}

function labelPosition(path, occupied) {
  const length = path.getTotalLength();
  const first = path.getPointAtLength(0);
  const last = path.getPointAtLength(length);
  const distance = Math.hypot(last.x - first.x, last.y - first.y) || 1;
  const xNormal = (first.y - last.y) / distance;
  const yNormal = (last.x - first.x) / distance;
  let fallback;
  for (const fraction of [0.5, 0.35, 0.65]) {
    const center = path.getPointAtLength(length * fraction);
    for (const offset of [-11, 11, -20, 20]) {
      const x = Math.max(15, Math.min(525, center.x + offset * xNormal));
      const y = Math.max(9, Math.min(231, center.y + offset * yNormal));
      fallback ??= { x, y };
      if (!occupied.some((item) => Math.abs(item.x - x) < 15 + item.rx && Math.abs(item.y - y) < 9 + item.ry)) {
        return { x, y };
      }
    }
  }
  return fallback;
}

function showLineTags(map, highlight, state, preview) {
  const layer = el("grid-tags");
  if (!layer) return;
  const key = [line(), highlight, state, preview?.hour].join(":");
  if (layer.dataset.key === key) return;
  layer.dataset.key = key;
  layer.replaceChildren();
  const occupied = Array.from(map.querySelectorAll(".grid-station"), (station) => ({
    x: station.cx.baseVal.value, y: station.cy.baseVal.value, rx: 12, ry: 12,
  }));
  for (const id of new Set([line(), highlight])) {
    if (!Number.isInteger(id)) continue;
    const path = map.querySelector(`.grid-edge[data-line-id="${id}"]`);
    if (!path) continue;
    const point = labelPosition(path, occupied);
    const tag = svg("g", { class: "grid-tag", transform: `translate(${point.x} ${point.y})` });
    for (const className of ["requested", "limiting", "danger", "caution", "preview-open"]) {
      if (path.classList.contains(className)) tag.classList.add(className);
    }
    const label = svg("text", { "text-anchor": "middle", "dominant-baseline": "central" });
    label.textContent = "L" + id;
    tag.append(svg("rect", { x: -14, y: -8, width: 28, height: 16, rx: 3 }), label);
    layer.append(tag);
    occupied.push({ ...point, rx: 15, ry: 9 });
  }
}

function previewKey(run) {
  const later = run?.phone?.comparison;
  if (run?.outcome || later?.status !== "ready") return null;
  return `${run.id}:${run.phone.preview_revision ?? later.delay_hours}`;
}

function activePreview(run) {
  const key = previewKey(run);
  return key && key !== dismissedPreview ? run.phone.comparison : null;
}

function showMap(run, state, schematicOnly = false) {
  const map = el("grid-map");
  const preview = activePreview(run);
  const a = preview ? {...preview, loading_limit_pct: run.assessment.loading_limit_pct} : run?.assessment;
  const mapHour = preview?.hour ?? hour();
  const previewPeak = preview && (Number.isFinite(preview.stressed_peak_pct)
    ? `Prudent grid peak ${formatPeak(preview.stressed_peak_pct)}`
    : `Median grid peak ${formatPeak(preview.peak_pct)}`);
  const focusedLine = !preview && previewKey(run) ? null : run?.phone?.focused_line;
  if (preview) state = {go: "safe", caution: "caution", no_go: "danger"}[preview.verdict];
  const affected = exposedLine(a);
  const alert = ["danger", "caution"].includes(state);
  const highlight = state === "completed" ? run.outcome.critical_line : state === "error" ? null : alert ? affected : a?.critical_line;
  const hasLine = Number.isInteger(highlight);
  const label = state === "completed" ? "Observed peak" : alert ? "Predicted overload" : "Predicted peak";
  const completed = state === "completed";
  const disconnected = Boolean(preview) || (completed && run.choice === "proceed");
  const requestLabel = preview ? "Preview open" : disconnected ? "Disconnected" : "Maintenance";
  const peakPct = completed ? run.outcome.peak_pct
    : alert && hasLine && !(a.peak_pct > a.loading_limit_pct) ? a.stressed_peak_pct : a?.peak_pct ?? null;
  const connected = completed ? run.outcome.connected_lines : run?.assessment?.connected_lines;
  const inService = Array.isArray(connected) ? new Set(connected) : null;
  const risks = new Map((completed ? run.outcome.overloaded_lines ?? [] : a?.overloaded_lines ?? []).map(id => [id, "danger"]));
  if (!completed) {
    for (const id of a?.stressed_overloaded_lines ?? []) if (!risks.has(id)) risks.set(id, "caution");
  }
  if (alert && hasLine && !risks.has(highlight)) risks.set(highlight, state);

  if (!schematicOnly) {
    el("key-request").textContent = requestLabel + " · line " + line();
    el("critical-key").hidden = !hasLine;
    if (hasLine) el("key-critical").textContent = label + " · line " + highlight;

    const description = `Case14 grid. ${requestLabel} on line ${line()}${preview ? " at " + clock(mapHour) : ""}.` +
      (previewPeak ? ` ${previewPeak}.` : "") +
      (hasLine ? ` ${label} on line ${highlight}.` : "");
    el("grid-description").textContent = description;
    el("grid-scene3d").setAttribute("aria-label", "3D grid view. " + description);

    networkScene?.update({
      requestLine: line(),
      hour: mapHour,
      previewOpenLine: preview ? line() : null,
      previewCaption: preview ? `Preview · L${line()} open · ${clock(mapHour)} · ${previewPeak}` : "",
      focusedLine,
      highlightLine: hasLine ? highlight : null,
      risk: alert && hasLine ? state : null,
      stage: state,
      runId: run?.id ?? null,
      choice: run?.choice ?? null,
      peakPct,
      risks,
      inService,
    });
  }

  if (el("schematic-hud").hidden) return;
  const lineFlow = window.Case14Scene?.lineFlow;
  for (const path of map.querySelectorAll(".grid-edge")) {
    const id = Number(path.dataset.lineId);
    const open = id === line() && disconnected || Boolean(inService && !inService.has(id));
    const risk = risks.get(id);
    path.classList.toggle("voice-focus", id === focusedLine);
    path.classList.toggle("preview-open", Boolean(preview) && id === line());
    path.classList.toggle("requested", id === line());
    path.classList.toggle("limiting", id === highlight);
    path.classList.toggle("open", open);
    path.classList.toggle("danger", risk === "danger");
    path.classList.toggle("caution", risk === "caution");
    pulseOnce(path, !open && alert && id === affected ? run.id : "");

    const flow = map.querySelector(`[data-flow-line="${id}"]`);
    flow.classList.toggle("open", open || !lineFlow);
    flow.dataset.risk = risk ?? "normal";
    if (open || !lineFlow) continue;
    const {count, speed, strength} = lineFlow(mapHour, id, risk);
    const length = path.getTotalLength();
    flow.style.setProperty("--flow-spacing", 100 / count);
    flow.style.setProperty("--flow-period", `${Math.max(.09, length / (24 * speed * count))}s`);
    flow.style.opacity = strength;
  }
  showLineTags(map, highlight, state, preview);
}

function showAlert(run, state) {
  const banner = el("alert-banner");
  const a = run?.assessment;
  let title, detail;
  if (state === "completed") {
    title = run.outcome.grid_failure ? "Simulation stopped · grid failure"
      : run.choice === "postpone" ? "Maintenance postponed" : "Outage simulated";
    detail = `Line ${line()} · ${run.outcome.steps_played} steps · observed peak ${formatPeak(run.outcome.peak_pct)}.`;
  } else if (state === "danger" || state === "caution") {
    const medianExceeds = a.peak_pct > a.loading_limit_pct;
    const prudentExceeds = a.stressed_peak_pct > a.loading_limit_pct;
    if (medianExceeds || prudentExceeds) {
      const affected = exposedLine(a);
      title = (medianExceeds ? "Overload expected" : "Overload risk") +
        (affected === null ? "" : " · line " + affected);
      const value = formatPeak(medianExceeds ? a.peak_pct : a.stressed_peak_pct);
      const scenario = medianExceeds ? "median forecast" : "prudent scenario";
      detail = `Opening line ${line()} reaches ${value} of thermal limit (${scenario}).`;
    } else {
      title = state === "danger" ? "High-risk outage" : "Prudent-scenario risk";
      detail = `Outage assessment on line ${line()} triggers a postpone recommendation.`;
    }
  } else if (state === "safe") {
    title = "No overload expected";
    detail = `Opening line ${line()} stays within limits (median peak ${formatPeak(a.peak_pct)}).`;
  } else if (state === "loading") {
    title = "Running forecasts";
    detail = `Assessing line ${line()} ` + (results.has("persistence")
      ? "(persistence ready, awaiting Timestral…)"
      : "with Timestral & persistence.");
  } else if (state === "error") {
    const failure = errors.get("timestral");
    const headings = {forecast: "Forecast unavailable", recommendation: "Mistral advice unavailable",
      archive: "Archive unavailable", configuration: "Configuration required"};
    title = headings[failure?.stage] || "Consultation unavailable";
    detail = failure?.message || "An operator decision requires a valid Timestral forecast.";
  } else {
    title = "Idle";
    detail = `Assess a 2-hour outage on line ${line()} at ${clock(hour())}.`;
  }
  if (usableAssessment(run) && errors.get("timestral")) {
    detail += " " + errors.get("timestral").message;
  }
  document.body.dataset.state = state;
  banner.dataset.state = state;
  if (el("alert-title").textContent !== title) el("alert-title").textContent = title;
  if (el("alert-detail").textContent !== detail) el("alert-detail").textContent = detail;
  pulseOnce(banner, ["danger", "caution"].includes(state) ? run.id : "");
}

function showComparison() {
  // On a call, a question about part of the window switches the panel to that horizon's numbers.
  const focus = results.get("timestral")?.focus;
  const span = {30: "+30 min", 60: "+1 h", 90: "+90 min", 120: "+2 h"}[focus];
  const assessments = modes.map((name) => {
    const a = results.get(name)?.assessment;
    const row = span && a?.horizons?.find((h) => h.minutes === focus);
    return row ? {...a, peak_pct: row.peak_pct, stressed_peak_pct: row.stressed_peak_pct ?? a.stressed_peak_pct} : a;
  });
  const shown = Boolean(span) && assessments.some((a, index) => a && a !== results.get(modes[index])?.assessment);
  el("horizon-tag").hidden = !shown;
  el("horizon-tag").textContent = shown ? span : "";
  const peaks = assessments.map((a) => a?.peak_pct).filter(Number.isFinite);
  const max = Math.max(150, ...peaks.map((peak) => Math.ceil(peak / 25) * 25));
  document.querySelector(".compare-panel").style.setProperty("--threshold", (100 / max * 100) + "%");
  el("meter-max").textContent = max + "%";
  modes.forEach((name, index) => {
    const a = assessments[index];
    const valid = Number.isFinite(a?.peak_pct);
    const value = el("peak-" + name);
    value.textContent = valid ? formatPeak(a.peak_pct) : "—";
    value.dataset.risk = String(valid && a.peak_pct > a.loading_limit_pct);
    const card = value.closest(".mode-card");
    card.dataset.state = a ? "ready" : loading.has(name) ? "loading" : errors.has(name) ? "error" : "idle";
    card.setAttribute("aria-busy", String(loading.has(name)));
    el("meter-" + name).style.width = (valid ? a.peak_pct / max * 100 : 0) + "%";
    let text;
    if (errors.has(name) && !usableAssessment(results.get(name))) text = errors.get(name).message;
    else if (!a && loading.has(name)) text = "Computing…";
    else if (name === "timestral") text = a
      ? a.model + " · prudent " + formatPeak(a.stressed_peak_pct) : "Median & prudent scenario";
    else text = "Last reading carried forward";
    el("detail-" + name).textContent = text;
  });
}

function appendFormattedMessage(target, content) {
  for (const [index, part] of content.split(/\*\*([^*\n]+)\*\*/g).entries()) {
    if (index % 2 === 0) target.append(document.createTextNode(part));
    else {
      const emphasis = document.createElement("b");
      emphasis.textContent = part;
      target.append(emphasis);
    }
  }
}

function renderStreamDraft() {
  const feed = el("chat-feed");
  let draft = el("chat-draft");
  if (!streamDraft) {
    draft?.remove();
    return;
  }
  feed.querySelector(".agent-placeholder")?.remove();
  if (!draft) {
    draft = document.createElement("div");
    draft.id = "chat-draft";
    draft.className = "chat-entry streaming";
    draft.setAttribute("aria-hidden", "true");
    const author = document.createElement("strong");
    author.textContent = "Mistral Large 4 · streaming";
    const text = document.createElement("p");
    const cursor = document.createElement("span");
    cursor.className = "stream-cursor";
    cursor.setAttribute("aria-hidden", "true");
    draft.append(author, text, cursor);
    feed.append(draft);
  }
  const p = draft.querySelector("p");
  p.textContent = streamDraft;
  feed.scrollTop = feed.scrollHeight;
}

function showChat(run) {
  const feed = el("chat-feed");
  const failure = errors.get("timestral");
  const placeholder = failure ? failure.message + " Retry Timestral to receive a recommendation."
    : loading.has("timestral") ? "Starting the assessment…"
    : "Run the simulation to receive the agent’s recommendation.";
  const chat = run?.chat ?? [];
  const activity = assessmentActivity ?? run?.activity ?? [];
  const messages = [];
  for (let index = 0; index <= chat.length; index++) {
    messages.push(...activity.filter(event => Math.min(event.after, chat.length) === index));
    if (index < chat.length) messages.push(chat[index]);
  }
  if (pendingQuestion) messages.push({role: "user", content: pendingQuestion});
  const showPlaceholder = !messages.length || (failure && !chat.length);
  const content = JSON.stringify([messages, showPlaceholder ? placeholder : null]);
  if (lastFeed !== content) {
    lastFeed = content;
    feed.replaceChildren();
    for (const message of messages) {
      const entry = document.createElement("div");
      const operator = message.role === "user";
      entry.className = "chat-entry" + (operator ? " operator" : message.role === "tool" ? " tool" : "");
      const author = document.createElement("strong");
      author.textContent = message.label ?? (operator ? "You" : "Mistral Large 4");
      if (message.status) {
        const status = document.createElement("span");
        status.className = "chat-entry-status";
        status.dataset.state = message.status;
        status.textContent = {running: "In progress", done: "Done", failed: "Failed"}[message.status];
        author.append(status);
      }
      const text = document.createElement("p");
      appendFormattedMessage(text, message.content);
      entry.append(author);
      if (message.tool) {
        const name = document.createElement("code");
        name.className = "tool-call-name";
        name.textContent = `Tool call · ${message.tool}`;
        entry.append(name);
        if (message.arguments) {
          const args = document.createElement("div");
          args.className = "tool-call-arguments";
          args.textContent = Object.entries(message.arguments).map(([key, value]) => `${key}=${value}`).join(" · ");
          entry.append(args);
        }
      }
      entry.append(text);
      feed.append(entry);
    }
    if (showPlaceholder) {
      const note = document.createElement("p");
      note.className = "agent-placeholder";
      note.textContent = placeholder;
      feed.append(note);
    }
    feed.scrollTop = feed.scrollHeight;
  }
  renderStreamDraft();
}

function showOutcome(run) {
  const outcome = run?.outcome;
  el("live-outcome").hidden = !outcome;
  if (!outcome) return;
  el("outcome-label").textContent = run.choice === "postpone" ? "Maintenance postponed" : "Outage simulated";
  const ended = outcome.grid_failure ? "Grid failure." : "Simulation complete.";
  const switches = outcome.switch_actions === 0 ? "0 switches" : outcome.switch_actions + (outcome.switch_actions === 1 ? " switch" : " switches");
  const overloads = outcome.overloaded_line_steps === 0 ? "No overload." : "Overload observed.";
  el("outcome-data").textContent = `${ended} ${outcome.steps_played}/${outcome.intervals} steps · ${switches} · ${overloads} Peak ${formatPeak(outcome.peak_pct)} on line ${outcome.critical_line}.`;
}

function pendingArchives() {
  return [...results.entries()].filter(([, run]) => ["local_pending", "unavailable"].includes(run.archive_status));
}

function showArchiveStatus() {
  const pending = pendingArchives();
  const notice = el("archive-notice");
  notice.hidden = !pending.length && !archiveMessage;
  const reasons = new Set(pending.map(([, run]) => run.archive_reason));
  let text = "";
  if (pending.length) {
    text = pending.some(([, run]) => run.archive_status === "unavailable")
      ? "ClickHouse and local storage are unavailable. Keep this page open and retry archiving."
      : "ClickHouse archive pending. Events are saved locally.";
    if (reasons.has("authentication")) text += " Check the server’s ClickHouse credentials.";
    else if (reasons.has("permissions")) text += " Check read and write access to grid_runs.";
  }
  el("archive-status").textContent = [text, archiveMessage].filter(Boolean).join(" ");
  const retry = el("retry-archive");
  retry.hidden = !pending.length;
  retry.disabled = archiveBusy || !!busy || loading.size > 0;
  retry.textContent = archiveBusy ? "Archiving…" : "Retry archive";
}

async function retryArchives() {
  const pending = pendingArchives();
  if (archiveBusy || busy || loading.size || !pending.length) return;
  archiveBusy = true;
  archiveMessage = "";
  render();
  await Promise.all(pending.map(async ([name, run]) => {
    try {
      const reply = await request("archive", {id: run.id});
      if (reply.id !== run.id || !["clickhouse", "local_pending", "unavailable"].includes(reply.archive_status)) {
        throw new Error("ClickHouse did not return a valid confirmation.");
      }
      results.set(name, {...run, archive_status: reply.archive_status, archive_reason: reply.archive_reason,
        pending_events: reply.pending_events, session_active: reply.session_active ?? run.session_active,
        phone: reply.phone ?? run.phone});
    } catch (error) {
      archiveMessage = error.message;
    }
  }));
  archiveBusy = false;
  if (!pendingArchives().length) archiveMessage = "ClickHouse archive confirmed.";
  else if (!archiveMessage) archiveMessage = "Retry when ClickHouse is available.";
  render();
}

function showDelayComparison(run) {
  const panel = el("delay-comparison");
  const later = run?.phone?.comparison;
  panel.hidden = !later;
  if (!later) return;
  const delay = later.delay_hours ?? 1;
  el("delay-title").textContent = `Outage ${delay} ${delay === 1 ? "hour" : "hours"} later`;
  const ready = later.status === "ready";
  const table = el("delay-table");
  table.hidden = !ready;
  const toggle = el("toggle-delay-preview");
  toggle.hidden = !previewKey(run);
  toggle.textContent = activePreview(run) ? "Back to current view" : "Show outage preview";
  const focused = run.phone.focused_line;
  el("delay-status").textContent = ready
    ? (Number.isInteger(focused) ? `Highlighted limiting line · L${focused}` : "")
    : later.status === "running" ? `Simulating the ${Number.isInteger(later.hour) ? clock(later.hour) : "later"} outage…`
      : "Comparison unavailable. Ask again to retry.";
  if (!ready) return;
  const rows = [[run.hour, run.assessment], [later.hour, later]].map(([start, data]) => {
    const row = document.createElement("tr");
    const verdict = {go: "Go", caution: "Caution", no_go: "No go"}[data.verdict];
    const startLabel = clock(start) + (start < run.hour ? " (+1d)" : "");
    for (const value of [startLabel, formatPeak(data.peak_pct), formatPeak(data.stressed_peak_pct), verdict]) {
      row.insertCell().textContent = value;
    }
    return row;
  });
  table.tBodies[0].replaceChildren(...rows);
}

function phoneNeedsUpdate(call) {
  return activePhoneStates.has(call?.status) || call?.comparison_pending || call?.comparison?.status === "running";
}

function showPhoneStatus(run) {
  const notice = el("case14-phone-status");
  const call = run?.phone;
  const recipient = call?.to ? " · " + call.to : "";
  const status = {
    off: call?.error || "Phone approval is not configured.",
    queued: "Preparing the operator call" + recipient,
    initiated: "Calling the operator" + recipient,
    ringing: "Operator phone ringing" + recipient,
    "in-progress": "Operator on the phone" + recipient,
    ending: "Ending the phone call.",
    answered: "Decision received by phone.",
    decided: "Decision received on the dashboard.",
    busy: "The operator’s line was busy. Choose on the dashboard.",
    "no-answer": "The operator did not pick up. Choose on the dashboard.",
    completed: "Phone call ended. Choose on the dashboard.",
    failed: "Twilio could not complete the call. Choose on the dashboard.",
    canceled: "Phone call canceled. Choose on the dashboard.",
  }[call?.status];
  notice.hidden = !status;
  if (notice.textContent !== (status ?? "")) notice.textContent = status ?? "";
  if (phoneNeedsUpdate(call) && !phonePoll) phonePoll = setTimeout(pollPhone, 1000);
}

async function pollPhone() {
  const run = currentRun();
  try {
    if (!phoneNeedsUpdate(run?.phone) || busy || archiveBusy) return;
    const updated = await request("status", {id: run.id});
    if (busy || archiveBusy || currentRun() !== run || updated.id !== run.id) return;
    results.set("timestral", {...updated, chat: run.chat});
  } catch (error) {
    if (error.status === 404 && currentRun() === run) {
      results.set("timestral", {...run, session_active: false,
        phone: {status: "off", error: "The call session has ended. Start a new simulation."}});
    }
  } finally {
    phonePoll = null;
    render();
  }
}

function render() {
  const run = currentRun();
  const waiting = canDecide(run);
  const starting = loading.size > 0;
  const locked = Boolean(busy) || archiveBusy;
  const state = forecastStage(run);
  const inCall = activePhoneStates.has(run?.phone?.status);
  const preview = activePreview(run);
  const displayHour = clock(preview?.hour ?? hour());
  const previewLabel = el("preview-label");
  previewLabel.hidden = !preview;
  if (preview) previewLabel.textContent = `Outage preview · L${line()} open`;
  el("grid-time").textContent = displayHour;
  el("grid-time").dateTime = displayHour;
  el("grid-time").setAttribute("aria-label", preview ? "Outage preview time" : "Simulated time");
  el("live-hour").setAttribute("aria-valuetext", clock(hour()));
  el("live-line").disabled = !topologyReady || locked || starting || inCall;
  el("live-hour").disabled = locked || starting || inCall;
  const startDisabled = !topologyReady || starting || locked || inCall;
  el("start-live").disabled = startDisabled;
  const phoneStart = el("start-with-phone");
  phoneStart.disabled = startDisabled;
  phoneStart.textContent = busy === "call" ? "Calling…" : preparingPhoneRun ? "Preparing call…" : "Run with phone call";
  const retryLabel = errors.size === 1
    ? "Retry " + (errors.has("timestral") ? "Timestral" : "persistence")
    : "Retry comparison";
  el("start-live").textContent = starting ? "Running…" : errors.size ? retryLabel
    : run ? "Re-run simulation" : "Run simulation";
  const detached = run?.session_active === false && run.status === "pending";
  el("live-status").textContent = statusMessage || (detached ? "Start a new simulation to ask questions or make a decision." : "");
  el("live-status").dataset.error = String(actionFailed);
  showArchiveStatus();
  showAlert(run, state);
  showComparison();
  showMap(run, state);
  showChat(run);
  showPhoneStatus(run);
  showDelayComparison(run);
  el("operator-question").disabled = locked || !waiting;
  el("send-question").disabled = locked || !waiting;
  el("operator-zone").hidden = !waiting;
  for (const choice of ["postpone", "proceed"]) {
    const button = el("choice-" + choice);
    button.disabled = locked || inCall || !waiting;
    button.classList.toggle("recommended", run?.recommendation === choice);
  }
  if (waiting) {
    el("action-hint").textContent = run.recommendation === "postpone"
      ? "Mistral recommends postponing maintenance. Choose how to proceed."
      : "Mistral recommends approving the outage. Choose how to proceed.";
  }
  showOutcome(run);
  el("live-trace").hidden = !run?.trace_url;
  if (run?.trace_url) el("live-trace").href = run.trace_url;
  else el("live-trace").removeAttribute("href");
}

function resetSelection() {
  selection++;
  callRequestId = null;
  results.clear();
  errors.clear();
  loading.clear();
  streamDraft = null;
  assessmentActivity = null;
  dismissedPreview = null;
  preparingPhoneRun = false;
  pendingQuestion = "";
  archiveMessage = "";
  el("operator-question").value = "";
  statusMessage = "";
  actionFailed = false;
}

async function startComparison(withPhone = false) {
  if (!topologyReady || busy || archiveBusy || loading.size || activePhoneStates.has(currentRun()?.phone?.status)) return;
  const retry = !withPhone && errors.size > 0;
  const targets = retry ? [...errors.keys()] : modes;
  if (!retry) resetSelection();
  preparingPhoneRun = withPhone;
  const version = selection;
  const lineId = line();
  const selectedHour = hour();
  for (const name of targets) {
    loading.add(name);
    errors.delete(name);
  }
  if (targets.includes("timestral")) assessmentActivity = [];
  render();
  await Promise.all(targets.map(async (name) => {
    try {
      const matches = (run) => run?.line_id === lineId && run.hour === selectedHour && run.mode === name && Boolean(run.id);
      const run = await request("start", {
        line_id: lineId, hour: selectedHour, mode: name, ...(withPhone && name === "timestral" ? {call: true} : {}),
      }, (event) => {
        if (version !== selection) return;
        if (event.type === "assessment" && matches(event.data) && usableAssessment(event.data)) {
          results.set(name, event.data);
          render();
        } else if (event.type === "activity" && name === "timestral" && Array.isArray(event.data)) {
          assessmentActivity = event.data;
          showChat(currentRun());
        } else if (event.type === "text" && name === "timestral" && typeof event.text === "string") {
          streamDraft = event.text;
          renderStreamDraft();
        }
      });
      if (!matches(run)) {
        throw new Error("Unexpected assessment payload. Retry the run.");
      }
      if (version !== selection) return;
      results.set(name, run);
      if (!usableAssessment(run)) throw Object.assign(new Error("No usable forecast for this outage window."), {stage: "forecast"});
      if (!["postpone", "proceed"].includes(run.recommendation)) {
        throw Object.assign(new Error("Mistral did not return a usable recommendation."), {stage: "recommendation"});
      }
    } catch (error) {
      if (version === selection) {
        const partial = error.partial;
        if (partial?.id && partial.line_id === lineId && partial.hour === selectedHour && partial.mode === name) {
          results.set(name, partial);
          if (error.stage === "archive" && partial.archive_status === "unavailable" && usableAssessment(partial) && partial.recommendation) return;
        }
        errors.set(name, error);
      }
    } finally {
      if (version === selection) {
        if (name === "timestral") {
          streamDraft = null;
          if (currentRun() || !assessmentActivity?.length) assessmentActivity = null;
          preparingPhoneRun = false;
        }
        loading.delete(name);
        const run = currentRun();
        if (withPhone && name === "timestral" && !run?.phone && canDecide(run)) {
          await act("call", {id: run.id});
        } else {
          if (withPhone && name === "timestral" && !run?.phone) {
            statusMessage = "Phone call skipped. Check the Timestral result before trying again.";
            actionFailed = true;
          }
          render();
        }
      }
    }
  }));
}

async function act(type, data) {
  const current = currentRun();
  if (busy || archiveBusy || !canDecide(current)) return;
  if (type === "call" && current.phone) return;
  if (type === "decision" && activePhoneStates.has(current.phone?.status)) return;
  busy = type;
  actionFailed = false;
  statusMessage = {chat: "Mistral is streaming a reply…", call: "Requesting a phone briefing…",
    decision: "Simulating choice in Grid2Op…"}[type];
  if (type === "chat") {
    // Optimistically show the operator message immediately while the reply streams.
    pendingQuestion = data.message;
    lastFeed = null;
    streamDraft = "";
    el("operator-question").value = "";
  }
  render();
  try {
    const onEvent = type === "chat"
      ? (event) => {
          if (event.type !== "text" || typeof event.text !== "string") return;
          streamDraft = event.text;
          renderStreamDraft();
        }
      : null;
    if (type === "call") {
      // Reuse the request ID after an interrupted response so a retry cannot dial twice.
      callRequestId ??= crypto.randomUUID();
      const reply = await request("call-request", {
        request_id: callRequestId, line_id: current.line_id, run_id: current.id,
      });
      results.set("timestral", {...current, phone: reply.phone});
    } else {
      const run = await request(type, data, onEvent);
      results.set("timestral", run);
    }
    statusMessage = "";
  } catch (error) {
    const partial = error.partial;
    const sameRun = partial?.id === data.id && partial.line_id === line() && partial.mode === "timestral";
    if (sameRun) results.set("timestral", partial);
    statusMessage = sameRun && error.stage === "archive" && partial.archive_status === "unavailable" ? "" : error.message;
    actionFailed = Boolean(statusMessage);
    if (type === "chat" && !currentRun()?.chat?.slice(-2).some((message) => message.role === "user" && message.content === data.message)) {
      el("operator-question").value = data.message;
    }
  } finally {
    streamDraft = null;
    pendingQuestion = "";
    lastFeed = null;
    busy = "";
    render();
    if (type === "chat" && !el("operator-question").disabled && !el("chat-hud").hidden) el("operator-question").focus();
  }
}

function changeSelection() {
  resetSelection();
  render();
}
function saveSelection() {
  history.replaceState(null, "", `#line-${line()}-${hour()}`);
}
el("live-line").addEventListener("change", () => { changeSelection(); saveSelection(); });
el("live-hour").addEventListener("input", changeSelection);
el("live-hour").addEventListener("change", saveSelection);
el("toggle-delay-preview").addEventListener("click", () => {
  const run = currentRun();
  dismissedPreview = activePreview(run) ? previewKey(run) : null;
  render();
});
el("start-form").addEventListener("submit", (event) => {
  event.preventDefault();
  startComparison(event.submitter?.id === "start-with-phone");
});
el("retry-archive").addEventListener("click", retryArchives);
el("question-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const message = el("operator-question").value.trim();
  if (message && currentRun()?.status === "pending") act("chat", { id: currentRun().id, message });
});
for (const choice of ["postpone", "proceed"]) {
  el("choice-" + choice).addEventListener("click", () => {
    if (currentRun()?.status === "pending") act("decision", { id: currentRun().id, choice });
  });
}
document.addEventListener("animationend", (event) => {
  if (event.target.classList.contains("alerting")) event.target.classList.remove("alerting");
});

const scenarioLink = location.hash.match(/^#(?:line|ligne)-(\d+)(?:-(\d+))?$/);
const initialLine = scenarioLink ? Number(scenarioLink[1]) : 19;
const initialHour = scenarioLink?.[2] !== undefined ? Number(scenarioLink[2]) : initialLine === 12 ? 6 : 18;
el("live-hour").value = String(initialHour >= 0 && initialHour < 24 ? initialHour : 18);
el("toggle-schematic").addEventListener("click", () => setSchematicVisible(el("schematic-hud").hidden));
el("close-schematic").addEventListener("click", () => {
  setSchematicVisible(false);
  el("toggle-schematic").focus();
});
el("toggle-chat").addEventListener("click", () => setChatVisible(el("chat-hud").hidden));
el("close-chat").addEventListener("click", () => {
  setChatVisible(false);
  el("toggle-chat").focus();
});
el("map-zoom-in").addEventListener("click", () => networkScene?.zoom(1.2));
el("map-zoom-out").addEventListener("click", () => networkScene?.zoom(1 / 1.2));
el("map-camera-reset").addEventListener("click", () => networkScene?.reset());
const fullscreen = el("toggle-fullscreen");
fullscreen.hidden = !document.fullscreenEnabled;
fullscreen.addEventListener("click", async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await el("deck").requestFullscreen();
  } catch {
    el("map-view-note").textContent = "Fullscreen is unavailable in this browser.";
    el("map-view-note").hidden = false;
  }
});
document.addEventListener("fullscreenchange", () => {
  fullscreen.setAttribute("aria-pressed", String(document.fullscreenElement === el("deck")));
});
document.addEventListener("visibilitychange", () => networkScene?.setActive(!document.hidden && Boolean(networkScene)));
compactHud.addEventListener("change", () => {
  if (compactHud.matches && !el("chat-hud").hidden && !el("schematic-hud").hidden
      && !el("deck").classList.contains("fallback-2d")) setSchematicVisible(false);
});
if (compactHud.matches) setSchematicVisible(false);

render();
request("topology").then(openMap).catch(() => {
  el("map-status").textContent = "Grid2Op topology unavailable.";
});
