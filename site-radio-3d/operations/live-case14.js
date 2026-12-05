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
let pendingQuestion = "";
let archiveBusy = false;
let archiveMessage = "";
let contactMode = "desk";
let callHandoff = null;
let phonePoll;
const activePhoneStates = new Set(["queued", "initiated", "ringing", "in-progress"]);
const compactHud = matchMedia("(max-width: 720px)");

function line() { return Number(el("live-line").value); }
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
      const path = svg("path", {
        class: "grid-edge",
        "data-line-id": edge.id,
        d: `M ${first.x} ${first.y} Q ${cx} ${cy} ${last.x} ${last.y}`,
      });
      const hint = svg("title", {});
      hint.textContent = `Line ${edge.id} · substations ${edge.from_substation} & ${edge.to_substation}`;
      path.append(hint);
      map.append(path);
    });
  }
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
  networkScene?.refresh();
  if (visible) showMap(currentRun(), forecastStage(currentRun()));
}

function setChatVisible(visible) {
  if (visible && compactHud.matches && !el("deck").classList.contains("fallback-2d")) setSchematicVisible(false);
  el("chat-hud").hidden = !visible;
  el("toggle-chat").setAttribute("aria-pressed", String(visible));
  if (visible) el("chat-feed").scrollTop = el("chat-feed").scrollHeight;
  networkScene?.refresh();
}

function showContactMode() {
  const phone = contactMode === "go";
  document.body.dataset.contactMode = contactMode;
  el("contact-desk").setAttribute("aria-pressed", String(!phone));
  el("contact-go").setAttribute("aria-pressed", String(phone));
  el("agent-title").textContent = phone ? "Operator call" : "Operator chat";
  el("toggle-chat").textContent = phone ? "Call" : "Chat";
  el("close-chat").setAttribute("aria-label", phone ? "Minimize call panel" : "Minimize chat");
  // A phone run calls on its own: the panel only appears if that call could not be requested.
  el("call-panel").hidden = !phone || ("phoneRun" in document.body.dataset && callHandoff?.state !== "failed");
  el("call-status").textContent = callHandoff?.message || `Ready to request a call about line ${line()}.`;
  el("retry-call").hidden = !phone || (callHandoff !== null && callHandoff.state !== "failed");
  el("retry-call").textContent = callHandoff ? "Retry call request" : "Request call";
}

function activeCallRunId() {
  const run = currentRun();
  return !loading.has("timestral") && run?.status === "pending" && run.session_active !== false ? run.id : null;
}

async function requestOperatorCall() {
  if (contactMode !== "go" || callHandoff?.state === "sending") return;
  if (!callHandoff) {
    callHandoff = {payload: {request_id: crypto.randomUUID(), line_id: line(), run_id: activeCallRunId()}};
  }
  // Keep the original UUID and context if delivery was interrupted.
  const handoff = callHandoff;
  handoff.state = "sending";
  handoff.message = `Requesting a call about line ${handoff.payload.line_id}…`;
  showContactMode();
  try {
    const reply = await request("call-request", handoff.payload);
    if (!["requested", "already_requested"].includes(reply.status)) throw new Error("The call request was not confirmed.");
    handoff.state = "requested";
    handoff.message = reply.interactive
      ? "Ask the agent a question, or choose 1 to proceed or 2 to postpone."
      : `Briefing call requested for line ${handoff.payload.line_id}. Decisions are available on desk.`;
    const run = currentRun();
    if (reply.interactive && run?.id === handoff.payload.run_id && run.status === "pending") {
      results.set("timestral", {...run, phone: reply.phone ?? {status: "queued"}});
      render();
    }
  } catch (error) {
    handoff.state = "failed";
    handoff.message = error.message;
  }
  if (callHandoff === handoff) showContactMode();
}

function chooseContactMode(mode) {
  const changed = mode !== contactMode;
  contactMode = mode;
  delete document.body.dataset.phoneRun;
  setChatVisible(true);
  if (changed && mode === "go") {
    const samePendingCall = callHandoff?.state === "requested" && callHandoff.payload.run_id && callHandoff.payload.run_id === activeCallRunId();
    if (!samePendingCall) {
      if (callHandoff?.state === "requested" || (callHandoff?.state === "failed" && callHandoff.payload.run_id !== activeCallRunId())) callHandoff = null;
      requestOperatorCall();
    }
  }
  showContactMode();
}

function sceneUnavailable() {
  const previous = networkScene;
  networkScene = null;
  previous?.dispose();
  el("deck").classList.add("fallback-2d");
  el("grid-scene3d").hidden = true;
  el("map-camera-tools").hidden = true;
  setSchematicVisible(true);
  el("toggle-schematic").disabled = true;
  el("map-view-note").textContent = "Showing 2D schematic. WebGL 3D view is unavailable.";
  el("map-view-note").hidden = false;
}

function gridFrame() {
  const {width, height} = el("grid-scene3d").getBoundingClientRect();
  const top = document.querySelector(".topbar").getBoundingClientRect().bottom + 10;
  const telemetry = el("telemetry-hud").getBoundingClientRect();
  const schematic = el("schematic-hud").getBoundingClientRect();
  const chat = el("chat-hud").getBoundingClientRect();
  if (compactHud.matches) {
    const bottom = (chat.height && chat.top) || (schematic.height && schematic.top) || height;
    return {left: 12, right: width - 12, top: telemetry.bottom + 5, bottom: Math.max(telemetry.bottom + 5, bottom - 5)};
  }
  return {left: Math.max(telemetry.right, schematic.right) + 10, top,
    right: (chat.width ? chat.left : width) - 10, bottom: height - 14};
}

const hudResize = new ResizeObserver(() => networkScene?.refresh());
for (const panel of [document.querySelector(".topbar"), el("telemetry-hud"), el("schematic-hud"), el("chat-hud")]) {
  hudResize.observe(panel);
}

function openMap(topology) {
  drawMap(topology);
  const container = el("grid-scene3d");
  container.hidden = false;
  try {
    networkScene = window.Case14Scene?.create(container, topology, {
      frame: gridFrame,
      onUnavailable: () => { if (networkScene) sceneUnavailable(); },
    });
  } catch {
    networkScene = null;
  }
  if (!networkScene) {
    sceneUnavailable();
    return;
  }
  el("map-camera-tools").hidden = false;
  networkScene.setActive(!document.hidden);
  showMap(currentRun(), forecastStage(currentRun()));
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

function showLineTags(map, highlight, state) {
  const layer = el("grid-tags");
  if (!layer) return;
  const key = [line(), highlight, state].join(":");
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
    for (const className of ["requested", "limiting", "danger", "caution"]) {
      if (path.classList.contains(className)) tag.classList.add(className);
    }
    const label = svg("text", { "text-anchor": "middle", "dominant-baseline": "central" });
    label.textContent = "L" + id;
    tag.append(svg("rect", { x: -14, y: -8, width: 28, height: 16, rx: 3 }), label);
    layer.append(tag);
    occupied.push({ ...point, rx: 15, ry: 9 });
  }
}

function showMap(run, state) {
  const map = el("grid-map");
  const a = run?.assessment;
  const affected = exposedLine(a);
  const alert = ["danger", "caution"].includes(state);
  const highlight = state === "completed" ? run.outcome.critical_line : state === "error" ? null : alert ? affected : a?.critical_line;
  const hasLine = Number.isInteger(highlight);
  const label = state === "completed" ? "Observed peak" : alert ? "Predicted overload" : "Predicted peak";
  const completed = state === "completed";
  const disconnected = completed && run.choice === "proceed";
  const requestLabel = disconnected ? "Disconnected" : "Maintenance";
  const peakPct = completed ? run.outcome.peak_pct
    : alert && hasLine && !(a.peak_pct > a.loading_limit_pct) ? a.stressed_peak_pct : a?.peak_pct ?? null;

  el("key-request").textContent = requestLabel + " · line " + line();
  el("critical-key").hidden = !hasLine;
  if (hasLine) el("key-critical").textContent = label + " · line " + highlight;

  const description = `Case14 grid. ${requestLabel} on line ${line()}.` +
    (hasLine ? ` ${label} on line ${highlight}.` : "");
  el("grid-description").textContent = description;
  el("grid-scene3d").setAttribute("aria-label", "3D grid view. " + description);

  networkScene?.update({
    requestLine: line(),
    highlightLine: hasLine ? highlight : null,
    risk: alert && hasLine ? state : null,
    stage: state,
    runId: run?.id ?? null,
    choice: run?.choice ?? null,
    peakPct,
  });

  if (el("schematic-hud").hidden) return;
  for (const path of map.querySelectorAll(".grid-edge")) {
    const id = Number(path.dataset.lineId);
    path.classList.toggle("requested", id === line());
    path.classList.toggle("limiting", id === highlight);
    path.classList.toggle("danger", id === affected && state === "danger");
    path.classList.toggle("caution", id === affected && state === "caution");
    pulseOnce(path, alert && id === affected ? run.id : "");
  }
  showLineTags(map, highlight, state);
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
    detail = `Run analysis to evaluate opening line ${line()} for 2 hours.`;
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
  const assessments = modes.map((name) => results.get(name)?.assessment);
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
    : loading.has("timestral") ? "Mistral is preparing an assessment from the Timestral forecast…"
    : "Run the simulation to receive the agent’s recommendation.";
  const content = run?.chat?.length ? run.chat : placeholder;
  if (lastFeed !== content) {
    lastFeed = content;
    feed.replaceChildren();
    if (typeof content === "string") {
      const note = document.createElement("p");
      note.className = "agent-placeholder";
      note.textContent = placeholder;
      feed.append(note);
    } else {
      const messages = pendingQuestion ? [...content, {role: "user", content: pendingQuestion}] : content;
      for (const message of messages) {
        const entry = document.createElement("div");
        const operator = message.role === "user";
        entry.className = "chat-entry" + (operator ? " operator" : "");
        const author = document.createElement("strong");
        author.textContent = operator ? "You" : "Mistral Large 4";
        const text = document.createElement("p");
        appendFormattedMessage(text, message.content);
        entry.append(author, text);
        feed.append(entry);
      }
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
  if (activePhoneStates.has(call?.status) && !phonePoll) phonePoll = setTimeout(pollPhone, 2000);
}

async function pollPhone() {
  const run = currentRun();
  try {
    if (!activePhoneStates.has(run?.phone?.status) || busy || archiveBusy) return;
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
  el("live-line").disabled = locked || starting || inCall;
  el("start-live").disabled = starting || locked || inCall;
  el("start-phone").disabled = starting || locked || inCall;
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
  showContactMode();
  showPhoneStatus(run);
  el("operator-question").disabled = locked || !waiting;
  el("send-question").disabled = locked || !waiting;
  el("operator-zone").hidden = !waiting;
  for (const choice of ["postpone", "proceed"]) {
    const button = el("choice-" + choice);
    button.disabled = locked || !waiting;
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
  callHandoff = null;
  results.clear();
  errors.clear();
  loading.clear();
  streamDraft = null;
  pendingQuestion = "";
  archiveMessage = "";
  el("operator-question").value = "";
  statusMessage = "";
  actionFailed = false;
}

async function startWithCall() {
  if (busy || archiveBusy || loading.size || activePhoneStates.has(currentRun()?.phone?.status)) return;
  // The server dials when the recommendation arrives; the page only joins the call it placed.
  contactMode = "go";
  document.body.dataset.phoneRun = "";
  setChatVisible(true);
  const started = startComparison(true);
  // Hold the manual request while the run is assessed, so one consultation gets one call.
  const waiting = callHandoff = {state: "sending", message: "The operator is called as soon as the recommendation is ready."};
  showContactMode();
  await started;
  if (callHandoff !== waiting) return;
  callHandoff = null;
  if (contactMode === "go" && activeCallRunId()) requestOperatorCall();
  else showContactMode();
}

async function startComparison(withCall = false) {
  if (busy || archiveBusy || loading.size || activePhoneStates.has(currentRun()?.phone?.status)) return;
  const retry = errors.size > 0;
  const targets = retry ? [...errors.keys()] : modes;
  if (!retry) resetSelection();
  const version = selection;
  const lineId = line();
  for (const name of targets) {
    loading.add(name);
    errors.delete(name);
  }
  render();
  await Promise.all(targets.map(async (name) => {
    try {
      const matches = (run) => run?.line_id === lineId && run.mode === name && Boolean(run.id);
      const run = await request("start", {line_id: lineId, mode: name, ...(withCall && name === "timestral" ? {call: true} : {})}, (event) => {
        if (version !== selection) return;
        if (event.type === "assessment" && matches(event.data) && usableAssessment(event.data)) {
          results.set(name, event.data);
          render();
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
        if (partial?.id && partial.line_id === lineId && partial.mode === name) {
          results.set(name, partial);
          if (error.stage === "archive" && partial.archive_status === "unavailable" && usableAssessment(partial) && partial.recommendation) return;
        }
        errors.set(name, error);
      }
    } finally {
      if (version === selection) {
        if (name === "timestral") streamDraft = null;
        loading.delete(name);
        render();
      }
    }
  }));
}

async function act(type, data) {
  if (busy || archiveBusy || !canDecide(currentRun())) return;
  busy = type;
  actionFailed = false;
  statusMessage = type === "chat" ? "Mistral is streaming a reply…" : "Simulating choice in Grid2Op…";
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
    const run = await request(type, data, onEvent);
    results.set("timestral", run);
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

el("live-line").addEventListener("change", () => {
  history.replaceState(null, "", "#line-" + line());
  callHandoff = null;
  showContactMode();
  resetSelection();
  render();
});
el("start-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!busy && !archiveBusy && !loading.size) delete document.body.dataset.phoneRun;
  startComparison();
});
el("retry-archive").addEventListener("click", retryArchives);
el("contact-desk").addEventListener("click", () => chooseContactMode("desk"));
el("contact-go").addEventListener("click", () => chooseContactMode("go"));
el("retry-call").addEventListener("click", requestOperatorCall);
el("start-phone").addEventListener("click", startWithCall);
fetch("/config", {cache: "no-store"}).then((reply) => reply.json()).then((config) => {
  el("start-phone").hidden = !config.phone;
}).catch(() => {});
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

if (location.hash === "#ligne-12" || location.hash === "#line-12") el("live-line").value = "12";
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
