"use strict";

// Everything from the API, including tool results, is untrusted data. It is only ever inserted with textContent,
// never as HTML, so text planted in the data cannot run in the page. Layout and tokens: docs/UI_BRIEF.md.

const POLL_MS = 1000;
const HEALTH_MS = 10000;
const STAGES = [
  { key: "interpret", label: "Understand the question" },
  { key: "retrieve", label: "Look up definitions" },
  { key: "plan", label: "Plan the analysis" },
  { key: "execute", label: "Run queries" },
  { key: "reflect", label: "Review the results" },
  { key: "draft", label: "Write the answer" },
  { key: "verify", label: "Check the evidence" },
  { key: "respond", label: "Release the answer" },
];
const NEXT = { interpret: "retrieve", retrieve: "plan", plan: "execute", execute: "reflect", reflect: "execute", draft: "verify", verify: "respond" };
const LLM_NODES = new Set(["interpret", "plan", "reflect", "draft"]);
const METRICS = {
  late_delivery_rate: "Late-delivery rate", on_time_rate: "On-time rate", avg_days_late: "Average days late",
  avg_delivery_days: "Average delivery time", avg_review_score: "Average review score", low_review_rate: "Low-review rate",
  cancellation_rate: "Cancellation rate", order_count: "Orders", delivered_orders: "Delivered orders", gmv: "GMV",
  freight_share: "Freight share", late_hand_over_rate: "Late hand-over rate",
};
const GROUPS = {
  destination: "destination", category: "category",
  customer_state: "customer state", seller: "seller", seller_state: "seller state", month: "month", quarter: "quarter",
  lateness: "delivery outcome",
};
const UNITS = { percent: "%", days: "days", score: "score, 1-5", orders: "orders", brl: "R$" };
const EVENTS = {
  request_created: "Question asked", approval_requested: "Approval requested", approval_approved: "Approved",
  approval_rejected: "Rejected", email_sent: "Email sent", email_failed: "Email failed",
};

const $ = (id) => document.getElementById(id);
const auth = { role: "analyst", keys: null, visitor: false, evaluator: false, canVisit: false, signedIn: false };
const config = { providerLabel: "", llm: false };
let activeDataset = "dispatch";
let lastDataset = activeDataset;
let importedDataset = null;
let followUpTo = null;
let reportInbox = null;
let current = null;      // the finished run being shown
let currentJob = null;   // the request being shown, for refreshing a pending approval
let lastQuestion = "";
let pollTimer = null;
let clockTimer = null;
const history = [];

/* ---------- small DOM helpers ---------- */

function el(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  if (options.className) node.className = options.className;
  if (options.text !== undefined && options.text !== null) node.textContent = String(options.text);
  if (options.title) node.title = options.title;
  if (options.type) node.type = options.type;
  if (options.attrs) for (const [key, value] of Object.entries(options.attrs)) node.setAttribute(key, value);
  if (options.onClick) node.addEventListener("click", options.onClick);
  for (const child of [].concat(children)) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

function button(text, onClick, variant = "", extra = {}) {
  return el("button", { className: `btn ${variant}`.trim(), type: "button", text, onClick, ...extra });
}

function badge(text, tone = "neutral") {
  return el("span", { className: `badge badge-${tone}`, text });
}

function alertBox(tone, title, lines = [], actions = []) {
  const box = el("div", { className: `alert alert-${tone}`, attrs: { role: tone === "danger" ? "alert" : "status" } }, [
    el("p", { className: "alert-title", text: title }),
  ]);
  for (const line of lines) {
    if (Array.isArray(line)) box.append(el("ul", {}, line.map((item) => el("li", { text: item }))));
    else if (line) box.append(el("p", { text: line }));
  }
  if (actions.length) box.append(el("div", { className: "actions" }, actions));
  return box;
}

function field(labelText, input, id) {
  input.id = id;
  return el("div", { className: "field" }, [el("label", { className: "label", text: labelText, attrs: { for: id } }), input]);
}

let fieldCount = 0;
const nextId = (prefix) => `${prefix}-${(fieldCount += 1)}`;

/* ---------- formatting ---------- */

function fixed(value, digits = 2) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value !== "number") return String(value);
  const text = Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return value < 0 ? `−${text}` : text;
}

function count(value) {
  return typeof value === "number" ? value.toLocaleString("en-US") : fixed(value);
}

function money(value) {
  if (typeof value !== "number") return fixed(value);
  const amount = Math.abs(value);
  const text = amount >= 1e6 ? `R$ ${(amount / 1e6).toFixed(2)}M` : `R$ ${amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  return value < 0 ? `−${text}` : text;
}

function valueText(value, unit) {
  if (value === null || value === undefined) return "no data";
  if (unit === "percent") return `${fixed(value)}%`;
  if (unit === "days") return `${fixed(value)} days`;
  if (unit === "score") return fixed(value, 3);
  if (unit === "brl") return money(value);
  return count(value);
}

function cellValue(value, unit) {
  if (unit === "brl") return money(value);
  if (unit === "orders") return count(value);
  if (unit === "score") return fixed(value, 3);
  return fixed(value);
}

function timeText(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) + " UTC";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function lastDay(year, month) { return new Date(Date.UTC(year, month + 1, 0)).getUTCDate(); }

function periodLabel(period) {
  if (!period) return "";
  const [sy, sm, sd] = period.start.split("-").map(Number);
  const [ey, em, ed] = period.end.split("-").map(Number);
  const fullEnd = ed === lastDay(ey, em - 1);
  if (sd === 1 && fullEnd && sy === ey) {
    if (sm === em) return `${MONTHS[sm - 1]} ${sy}`;
    if (em - sm === 2 && (sm - 1) % 3 === 0) return `Q${(sm + 2) / 3} ${sy}`;
    if (sm === 1 && em === 6) return `H1 ${sy}`;
    if (sm === 7 && em === 12) return `H2 ${sy}`;
    if (sm === 1 && em === 12) return String(sy);
  }
  return `${period.start} to ${period.end}`;
}

function filtersText(filters) {
  const parts = [];
  if (filters && filters.customer_state) parts.push(`state ${filters.customer_state}`);
  if (filters && filters.seller_state) parts.push(`seller state ${filters.seller_state}`);
  if (filters && filters.seller_id) parts.push(`seller ${filters.seller_id.slice(0, 8)}…`);
  return parts.length ? ` · ${parts.join(", ")}` : "";
}

/* ---------- storage, guarded because it can be blocked ---------- */

function store(key, value) {
  try { localStorage.setItem(key, value); } catch (_) { /* private mode */ }
}
function recall(key) {
  try { return localStorage.getItem(key); } catch (_) { return null; }
}

/* ---------- API ---------- */

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

let reaskedForKey = false;

async function api(path, options = {}) {
  const key = auth.keys ? auth.keys[auth.role] : sessionKey();
  let response;
  try {
    response = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(key ? { "X-API-Key": key } : {}) },
      ...options,
    });
  } catch (_) {
    setService("down");
    throw new ApiError("The server did not respond.", 0);
  }
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && auth.signedIn && !auth.keys && !reaskedForKey) {
    reaskedForKey = true;
    forgetKey();
    window.location.replace(window.location.pathname);
  }
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((item) => item.msg).join("; ") : body.detail;
    throw new ApiError(detail || `The request failed (HTTP ${response.status}).`, response.status);
  }
  return body;
}

function errorAlert(error, retry) {
  const actions = retry ? [button("Try again", retry, "btn-primary")] : [];
  if (error.status === 0) {
    return alertBox("danger", "Cannot reach the InsightPilot server", [
      "The server may be stopped or restarting. If you run it on this computer, start it with python -m api.",
      "This page checks the server every 10 seconds; the status at the top turns green when it is back.",
    ], actions);
  }
  if (error.status === 429) return alertBox("warning", "Analysis unavailable", [error.message], actions);
  if (error.status === 401) return alertBox("warning", "Choose access to continue", [error.message]);
  if (error.status === 503) return alertBox("danger", "The service is not ready", [error.message], actions);
  if (error.status === "run") {
    return alertBox("danger", "The analysis stopped with an error", [
      error.message, "Try again. If it repeats with Use LLM on, turn it off to answer with the fixed plan.",
    ], actions);
  }
  return alertBox("danger", "The request failed", [error.message], actions);
}

/* ---------- service status ---------- */

function setService(state) {
  const box = $("service-status");
  box.dataset.state = state;
  // The word stays visible at every width, so the state never depends on the dot's colour alone.
  const word = state === "down" ? "Server unreachable" : state === "ok" ? "Connected" : "Connecting";
  const detail = state === "ok" ? ` · ${auth.visitor ? "demo workspace" : auth.evaluator && config.llm ? config.providerLabel : "fixed plan only"}` : "";
  $("service-text").replaceChildren(document.createTextNode(word), el("span", { className: "status-detail", text: detail }));
}

async function checkHealth() {
  try {
    const response = await fetch("/health", { cache: "no-store" });
    setService(response.ok ? "ok" : "down");
  } catch (_) {
    setService("down");
  }
}

/* ---------- setup ---------- */

async function loadConfig() {
  try {
    const data = await api("/v1/config");
    config.llm = data.llm_available;
    config.providerLabel = data.provider_label || data.provider || "";
    setService("ok");
    if (!data.llm_available) {
      $("use-llm").checked = false;
      $("use-llm").disabled = true;
    }
    config.datasets = { historical: { ...data, name: "Olist marketplace" }, dispatch: data.dispatch };
    const params = new URLSearchParams(window.location.search);
    const preset = params.get("dataset") || (params.has("q") ? "historical" : recall("insightpilot-dataset"));
    setDataset(preset || "dispatch");
    auth.keys = data.demo_keys;
    auth.canVisit = data.public_demo === true;
    if (auth.keys) {
      setRole(recall("insightpilot-role") || "analyst");
      return;
    }
    $("access-button").hidden = false;
    const key = sessionKey();
    const role = key ? await login(key).catch(() => null) : null;
    if (role) {
      setRole(role);
      return;
    }
    forgetKey();
    if (data.demo_role) {
      auth.visitor = true;
      setRole(data.demo_role);
    } else if (!["upload", "uploaded"].includes(activeDataset)) {
      await offerAccess();
    }
    notifyImport();
  } catch (error) {
    const box = clear($("examples"));
    box.append(errorAlert(error, () => loadConfig()));
  }
}

function setDataset(value) {
  const upload = value === "upload";
  const imported = value === "uploaded";
  if (!config.datasets && !upload && !imported) return;
  const next = upload || imported ? value : value === "historical" || !config.datasets.dispatch ? "historical" : "dispatch";
  if (next !== activeDataset) clearFollowUp();
  activeDataset = next;
  $("dataset-select").value = activeDataset;
  $("agent-workbench").hidden = upload || (imported && !importedDataset);
  $("upload-workbench").hidden = !upload;
  $("import-workbench").hidden = !imported;
  $("dataset-window").hidden = upload || (imported && !importedDataset);
  $("use-llm").disabled = upload || !auth.evaluator || !config.llm;
  $("analysis-title").textContent = upload ? "CSV analysis" : "Delivery analysis";
  $("analysis-intro").textContent = upload
    ? "See sales or delivery trends from your own data, right in your browser."
    : "Investigate delivery issues, inspect the evidence, and prepare reports for approval.";
  syncAnalysisControls();
  const source = clear($("dataset-source"));
  if (upload) {
    $("dataset-name").textContent = "Your CSV data";
    source.textContent = "Clear the data or close the tab to remove the results.";
    source.hidden = false;
    return;
  }
  if (imported) {
    displayImportedDataset();
    notifyImport();
    return;
  }
  const data = config.datasets[activeDataset];
  $("dataset-name").textContent = data.name;
  const date = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  $("data-range").textContent = `${date.format(new Date(data.data_range.start))} – ${date.format(new Date(data.data_range.end))}`;
  if (activeDataset === "dispatch") {
    source.textContent = "Fictional shipments from Bengaluru to Pune, Delhi, and Hyderabad. Dates follow the simulation clock.";
  } else if (data.data_source?.url?.startsWith("https://www.kaggle.com/")) {
    source.append(
      el("a", { text: "Olist on Kaggle", title: data.data_source.name, attrs: { href: data.data_source.url } }),
      el("span", { text: `${data.data_source.license} · BRL` }),
    );
  } else if (data.attribution) {
    source.textContent = data.attribution;
  }
  source.hidden = !source.childNodes.length;
  $("question").placeholder = activeDataset === "dispatch"
    ? "e.g. Why did late deliveries to Pune increase in October 2026?"
    : "e.g. Which states had the most late deliveries in Q1 2018?";
  renderExamples(data.examples);
}

function notifyImport() {
  if (activeDataset === "uploaded") document.dispatchEvent(new Event("import-dataset-view"));
}

function selectImportedDataset(dataset) {
  if (dataset?.dataset_id !== importedDataset?.dataset_id) {
    clearFollowUp();
    if (activeDataset === "uploaded") { $("run").hidden = true; $("welcome").hidden = false; }
  }
  importedDataset = dataset;
  if (activeDataset === "uploaded") displayImportedDataset();
}

function displayImportedDataset() {
  const profile = importedDataset?.profile;
  $("agent-workbench").hidden = !profile;
  $("dataset-window").hidden = !profile;
  $("dataset-name").textContent = importedDataset?.name || "Workspace CSV imports";
  const source = clear($("dataset-source"));
  source.textContent = profile
    ? `Uploaded delivery CSV · ${count(profile.orders)} orders · periods use ${profile.cohort.replaceAll("_", " ")}.`
    : "Save or select a dataset to investigate its deliveries.";
  source.hidden = false;
  if (!profile) return;
  $("data-range").textContent = `${profile.first} to ${profile.last}`;
  $("question").placeholder = "e.g. Why did delivery performance change last month?";
  renderExamples([
    { group: "Root cause", question: "Why did delivery performance change last month?" },
    { group: "Metrics", question: "Show the monthly delivery performance trend." },
    ...(profile.dimensions || []).map((dimension) => ({ group: "Breakdown", question: `Show the late-delivery rate by ${dimension}.` })),
  ]);
}

function clearFollowUp() {
  followUpTo = null;
  $("follow-up-state").hidden = true;
}

function syncAnalysisControls() {
  const analysis = !$("view-ask").hidden;
  const local = activeDataset === "upload" && analysis;
  document.querySelector(".layout").toggleAttribute("data-csv-view", local);
  if (analysis) $("workspace-section").textContent = local ? "CSV analysis" : "Analysis";
}

async function refreshInbox() {
  reportInbox = null;
  if (auth.signedIn && !auth.visitor && !auth.keys) {
    const key = sessionKey();
    const config = await api("/v1/inbox-config").catch(() => null);
    if (!auth.visitor && key && key === sessionKey()) reportInbox = config?.recipient || null;
  }
  $("report-delivery-mode").textContent = reportInbox ? "Approval required · Real inbox" : "Approval required · Demo outbox only";
}

async function prepareReport() {
  if (activeDataset === "upload") return;
  if (!auth.signedIn && !await offerAccess()) return;
  await refreshInbox();
  const recipient = reportInbox || "ops-leads@marketplace.example";
  const period = { dispatch: "October 2026 ", historical: "Q1 2018 " }[activeDataset] || "";
  $("question").value = `Email the ${period}late-delivery report to ${recipient}.`;
  autosize();
  await submit();
}

function renderExamples(examples) {
  const container = clear($("examples"));
  const groups = new Map();
  for (const example of examples) {
    if (!groups.has(example.group)) groups.set(example.group, []);
    groups.get(example.group).push(example.question);
  }
  const questionList = (questions) => el("ul", {}, questions.map((question) => el("li", {}, el("button", {
    type: "button", text: question,
    onClick: () => { $("question").value = question; autosize(); submit(); },
  }))));
  const featured = ["Root cause", "Metrics", "Compare"]
    .map((group) => groups.get(group)?.shift())
    .filter(Boolean);
  if (featured.length) container.append(el("div", { className: "example-group" }, questionList(featured)));
  const more = el("details", { className: "more-examples" }, el("summary", { text: "More example questions" }));
  for (const [group, questions] of groups) {
    if (questions.length) {
      more.append(el("section", { className: "example-group" }, [el("h3", { text: group }), questionList(questions)]));
    }
  }
  if (more.childElementCount > 1) container.append(more);
}

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const toggle = $("theme");
  toggle.textContent = theme === "dark" ? "Light" : "Dark";
  toggle.setAttribute("aria-pressed", String(theme === "dark"));
  toggle.setAttribute("aria-label", theme === "dark" ? "Switch to the light theme" : "Switch to the dark theme");
  store("insightpilot-theme", theme);
}

function autosize() {
  const box = $("question");
  box.style.height = "auto";
  box.style.height = `${Math.min(box.scrollHeight, 160)}px`;
}

/* ---------- asking ---------- */

async function submit(event) {
  if (event) event.preventDefault();
  const question = $("question").value.trim();
  if (activeDataset === "upload" || (activeDataset === "uploaded" && !importedDataset) || question.length < 3 || $("ask-button").disabled) return;
  if (!auth.signedIn && !await offerAccess()) return;
  lastQuestion = question;
  lastDataset = activeDataset;
  showView("ask");
  startRunView(question);
  try {
    const accepted = await api("/v1/requests", {
      method: "POST",
      body: JSON.stringify({ question, use_llm: $("use-llm").checked, dataset: activeDataset,
        ...(activeDataset === "uploaded" && { dataset_id: importedDataset.dataset_id }),
        ...(followUpTo && { follow_up_to: followUpTo }),
      }),
    });
    clearFollowUp();
    poll(accepted.request_id);
  } catch (error) {
    finishWithError(error);
  }
}

function retryLast() {
  setDataset(lastDataset);
  $("question").value = lastQuestion;
  submit();
}

function startRunView(question) {
  current = null;
  $("welcome").hidden = true;
  $("run").hidden = false;
  $("run-question").textContent = question;
  clear($("run-meta"));
  $("progress").hidden = false;
  $("error").hidden = true;
  $("answer").hidden = true;
  $("tabs").hidden = true;
  for (const id of ["tab-findings", "tab-trace", "tab-tools"]) { clear($(id)); $(id).hidden = true; }
  $("ask-button").disabled = true;
  $("dataset-select").disabled = true;
  $("saved-dataset").disabled = true;
  $("prepare-report").disabled = true;
  $("ask-button").textContent = "Working…";
  $("progress-sub").textContent = "Starting.";
  $("progress-note").textContent = $("use-llm").checked
    ? "With the LLM on, a root-cause question takes about a minute on the free tier, because of its token limit per minute."
    : "Fixed plan: no LLM calls, usually a few seconds.";
  renderProgress([]);
  const started = Date.now();
  clearInterval(clockTimer);
  clockTimer = setInterval(() => { $("elapsed").textContent = `${Math.round((Date.now() - started) / 1000)} s`; }, 500);
}

function poll(requestId) {
  const tick = async () => {
    try {
      const job = await api(`/v1/requests/${encodeURIComponent(requestId)}`);
      renderProgress(job.trace);
      if (job.queue_position > 0 && !job.trace.length) {
        $("progress-sub").textContent =
          `Waiting for ${job.queue_position === 1 ? "an earlier LLM question" : `${job.queue_position} earlier LLM questions`} ` +
          "to finish. The free LLM tier runs one at a time; with Use LLM off, answers take seconds.";
      }
      if (job.status === "running" && !job.result) {
        pollTimer = setTimeout(tick, POLL_MS);
        return;
      }
      pollTimer = null;
      if (job.status === "error") return finishWithError(new ApiError(job.error || "The run failed.", "run"));
      finish(job);
      if (job.status !== "done") watchApproval(requestId);
    } catch (error) {
      pollTimer = null;
      finishWithError(error);
    }
  };
  pollTimer = setTimeout(tick, 300);
}

function stopWorking() {
  clearInterval(clockTimer);
  $("progress").hidden = true;
  $("ask-button").disabled = false;
  $("dataset-select").disabled = false;
  $("saved-dataset").disabled = false;
  $("prepare-report").disabled = false;
  $("ask-button").textContent = "Run analysis";
}

function finishWithError(error) {
  stopWorking();
  const box = clear($("error"));
  box.hidden = false;
  box.append(errorAlert(error, lastQuestion ? retryLast : null));
  announce(`Error: ${error.message}`);
}

function finish(job) {
  stopWorking();
  currentJob = job.request_id;
  current = job.result;
  current.elapsed = job.elapsed_seconds;
  current.request_id = job.request_id;
  current.dataset = job.dataset;
  current.dataset_id = job.dataset_id;
  $("run-question").textContent = job.question;
  addHistory(job.question, current.response, current);
  renderRun(current);
  announce(`Answer ready: ${statusText(current.response)}.`);
  const params = new URLSearchParams(window.location.search);
  if (["trace", "tools"].includes(params.get("tab"))) setTab(params.get("tab"));
  if (params.get("evidence")) revealEvidence(params.get("evidence"));
}

function announce(text) {
  $("live").textContent = text;
}

/* ---------- step list (live progress and the finished run) ---------- */

function stepItem(state, title, detail, meta, children = []) {
  const labels = { done: "Done", running: "Running", waiting: "Waiting", failed: "Failed", retried: "Retried" };
  return el("li", { className: "step", attrs: { "data-state": state } }, [
    el("span", { className: "step-state", text: labels[state] }),
    el("div", {}, [el("div", { className: "step-title", text: title }), detail ? el("div", { className: "step-detail", text: detail }) : null, ...children]),
    meta ? el("span", { className: "step-meta", text: meta }) : el("span"),
  ]);
}

function toolSubSteps(trace) {
  const calls = trace.filter((entry) => entry.node === "execute" && entry.tool);
  if (!calls.length) return [];
  return [el("ul", { className: "step-sub" }, calls.map((entry) => {
    const state = entry.ok === false ? `Failed: ${entry.error ? entry.error.code : "error"}` : entry.attempts > 1 ? `Done after ${entry.attempts} attempts` : "Done";
    return el("li", {}, [el("code", { text: entry.tool }), document.createTextNode(` · ${state} · ${entry.duration_ms} ms`)]);
  }))];
}

let lastAnnounced = "";
function renderProgress(trace) {
  const list = clear($("stepper"));
  const seen = new Set(trace.map((entry) => entry.node));
  const last = trace.length ? trace[trace.length - 1].node : null;
  if (seen.has("respond")) seen.add("respond");
  const activeKey = !last ? "interpret" : seen.has("respond") ? null : NEXT[last] || last;
  for (const stage of STAGES) {
    let state = seen.has(stage.key) ? "done" : "waiting";
    if (stage.key === activeKey) state = "running";
    if (stage.key === "execute" && trace.some((entry) => entry.node === "execute" && entry.ok === false)) state = state === "running" ? "running" : "failed";
    if (stage.key === "verify" && trace.some((entry) => entry.node === "verify" && entry.passed === false)) state = "retried";
    const children = stage.key === "execute" ? toolSubSteps(trace) : [];
    list.append(stepItem(state, stage.label, null, null, children));
    if (state === "running" && stage.label !== lastAnnounced) { lastAnnounced = stage.label; announce(`${stage.label}.`); }
  }
  const calls = trace.filter((entry) => entry.node === "execute" && entry.tool).length;
  $("progress-sub").textContent = activeKey
    ? `${STAGES.find((stage) => stage.key === activeKey)?.label || "Working"}. ${calls ? `${calls} ${calls === 1 ? "query" : "queries"} so far.` : ""}`
    : "Finishing.";
}

/* ---------- the finished answer ---------- */

function statusText(response) {
  if (response.status === "answered") return response.needs_human_review ? "held for human review" : "evidence checks passed";
  return { needs_clarification: "needs one more detail", no_data: "no data", blocked: "blocked", not_supported: "not supported" }[response.status] || response.status;
}

function lastVerify(run) {
  const entries = run.trace.filter((entry) => entry.node === "verify");
  return entries.length ? entries[entries.length - 1] : null;
}

function fallbackReason(run) {
  for (const entry of run.trace) {
    const text = entry.note || entry.assessment || "";
    if (/^LLM unavailable/.test(text)) return text.replace(/^LLM unavailable(, using fixed plan)?:?\s*/, "");
  }
  return null;
}

function renderRun(run) {
  const response = run.response;
  const followsCurrentData = activeDataset === run.dataset &&
    (run.dataset !== "uploaded" || importedDataset?.dataset_id === run.dataset_id);
  $("follow-up").hidden = !run.request_id || !followsCurrentData || !["answered", "needs_clarification"].includes(response.status);
  $("answer").hidden = false;
  $("tabs").hidden = false;
  renderMeta(response, run);
  renderBanners(response, run);
  $("summary").textContent = response.summary;
  $("summary").hidden = response.status === "needs_clarification" && !!response.clarifying_question;
  renderComparison(response, run.tool_calls);
  const recommendations = clear($("recommendations"));
  recommendations.hidden = !(response.recommendations || []).length;
  if (!recommendations.hidden) {
    recommendations.append(el("h3", { text: "Recommended next steps" }));
    for (const item of response.recommendations) {
      const evidence = el("div", {});
      evidence.append(...item.evidence.map((id) => evidenceToggle(id, evidence)));
      recommendations.append(el("p", { text: item.claim }), evidence);
    }
  }
  $("print-report").hidden = $("download-report").hidden = response.status !== "answered" || response.needs_human_review;
  const assumptions = clear($("assumptions"));
  assumptions.hidden = !response.assumptions.length;
  if (response.assumptions.length) {
    assumptions.append(el("span", { className: "label", text: "Assumptions" }));
    assumptions.append(el("ul", {}, response.assumptions.map((item) => el("li", { text: item }))));
  }
  renderActions(response);
  renderFindings(response, run);
  renderSteps(run);
  renderTools(run.tool_calls);
  setTab("findings");
}

function renderComparison(response, calls) {
  const panel = clear($("answer-comparison"));
  panel.hidden = true;
  if (response.status !== "answered" || response.needs_human_review) return;
  const cited = new Set(response.findings.flatMap((finding) => finding.evidence));
  const comparison = calls.find((call) => call.ok && call.tool === "compare_periods" &&
    call.result?.unit === "percent" && cited.has(call.evidence_id));
  if (!comparison) {
    const grouped = calls.find((call) => call.ok && call.tool === "compute_metric" && cited.has(call.evidence_id) &&
      ["month", "quarter", "destination", "category"].includes(call.result?.group_by));
    if (grouped) renderGroupedChart(panel, grouped);
    return;
  }
  const result = comparison.result;
  const values = [result.total.value_a, result.total.value_b];
  if (!values.every((value) => Number.isFinite(value) && value >= 0 && value <= 100)) return;
  const axisMax = Math.max(5, Math.ceil(Math.max(...values) / 5) * 5);
  const evidence = el("div", {});
  const source = evidenceToggle(comparison.evidence_id, evidence);
  source.textContent = "View source query";
  evidence.prepend(source);
  const labels = [periodLabel(result.period_a), periodLabel(result.period_b)];
  panel.append(el("figure", { className: "comparison" }, [
    el("figcaption", {}, [
      el("strong", { text: (METRICS[result.metric] || result.metric) + filtersText(result.filters) }),
      el("span", { className: "muted label", text: `Scale 0–${axisMax}%` }),
    ]),
    ...values.map((value, index) => el("div", { className: "comparison-row" }, [
      el("span", { text: labels[index] }),
      el("meter", { attrs: { min: "0", max: String(axisMax), value: String(value), "aria-hidden": "true" } }),
      el("span", { className: "num", text: valueText(value, "percent") }),
    ])),
    evidence,
  ]));
  panel.hidden = false;
}

function renderGroupedChart(panel, call) {
  const data = call.result;
  const valid = data.rows.filter((row) => Number.isFinite(row.value) && row.value >= 0);
  const rows = ["month", "quarter"].includes(data.group_by) ? valid.slice(-12) : valid.slice(0, 12);
  if (rows.length < 2) return;
  const axisMax = data.unit === "percent" ? 100 : Math.max(1, ...rows.map((row) => row.value));
  const evidence = el("div", {});
  evidence.prepend(evidenceToggle(call.evidence_id, evidence));
  panel.append(el("figure", { className: "comparison" }, [
    el("figcaption", {}, [el("strong", { text: `${METRICS[data.metric] || data.metric} by ${GROUPS[data.group_by]}` }),
      el("span", { className: "muted label", text: `Scale 0 to ${valueText(axisMax, data.unit)}` })]),
    ...rows.map((row) => el("div", { className: "comparison-row grouped-row" }, [
      el("span", { text: row.group }), el("meter", { attrs: { min: "0", max: String(axisMax), value: String(row.value), "aria-hidden": "true" } }),
      el("span", { className: "num", text: valueText(row.value, data.unit) }),
    ])),
    evidence,
  ]));
  panel.hidden = false;
}

function downloadReport(run) {
  const response = run?.response;
  if (!response || response.status !== "answered" || response.needs_human_review) return;
  const rows = [
    ["Section", "Text", "Evidence"], ["Dataset", run.dataset || "", run.dataset_id || ""],
    ["Question", response.question, ""], ["Summary", response.summary, ""],
    ...response.findings.map((item) => ["Finding", item.claim, item.evidence.join("; ")]),
    ...(response.recommendations || []).map((item) => ["Recommendation", item.claim, item.evidence.join("; ")]),
    ...response.assumptions.map((item) => ["Assumption", item, ""]),
    ...response.actions.map((action) => ["Approval status", action.status, action.approval_id || ""]),
  ];
  const cited = new Set(response.findings.flatMap((item) => item.evidence));
  for (const call of run.tool_calls) {
    if (!call.ok || !cited.has(call.evidence_id)) continue;
    const { period, period_a, period_b, total, rows: groups = [], unit } = call.result;
    if (call.tool === "compare_periods") {
      rows.push(["Period result", `${periodLabel(period_a)}: ${valueText(total.value_a, unit)}`, call.evidence_id],
        ["Period result", `${periodLabel(period_b)}: ${valueText(total.value_b, unit)}`, call.evidence_id]);
      for (const group of groups) {
        rows.push(["Group comparison", `${group.group} · ${periodLabel(period_a)}: ${valueText(group.value_a, unit)} · ${periodLabel(period_b)}: ${valueText(group.value_b, unit)}`, call.evidence_id]);
      }
    } else if (call.tool === "compute_metric") {
      // A metric result carries its overall figure in `value`; only comparisons have a `total` row.
      rows.push(["Period result", `${periodLabel(period)}: ${valueText(call.result.value, unit)}`, call.evidence_id]);
      for (const group of groups.slice(0, 12)) {
        rows.push(["Group result", `${group.group}: ${valueText(group.value, unit)}`, call.evidence_id]);
      }
    } else if (call.tool === "explain_rate_change") {
      for (const group of call.result.contributions.slice(0, 12)) {
        rows.push(["Contribution", `${group.group}: ${fixed(group.contribution, 3)} pp`, call.evidence_id]);
      }
    }
  }
  const csv = rows.map((row) => row.map((value) => {
    let text = String(value || "");
    if (/^\s*[=+@-]/.test(text) || /^[\t\r\n]/.test(text)) text = `'${text}`;
    return `"${text.replaceAll('"', '""')}"`;
  }).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
  const link = el("a", { attrs: { href: url, download: `insightpilot-${response.request_id}.csv` } });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderMeta(response, run) {
  const meta = clear($("run-meta"));
  const tokens = response.usage.prompt_tokens + response.usage.completion_tokens;
  const answeredBy = response.mode === "llm" ? `LLM (${config.providerLabel || "configured provider"})` : "fixed analysis plan";
  const parts = [
    { dispatch: "Fictional dispatch simulation", uploaded: "Uploaded delivery CSV", historical: "Historical Olist orders" }[run.dataset] || "Delivery analysis",
    `Answered by ${answeredBy}`,
    `${run.elapsed ?? "—"} s`,
    `${run.tool_calls.length} ${run.tool_calls.length === 1 ? "query" : "queries"}`,
    `${response.usage.llm_calls} LLM calls, ${count(tokens)} tokens`,
    `Request ${run.request_id || response.request_id}`,
  ];
  for (const part of parts) meta.append(el("span", { text: part }));
}

function renderBanners(response, run) {
  const box = clear($("banners"));
  const verify = lastVerify(run);
  if (response.status === "blocked") {
    box.append(alertBox("danger", "Blocked", ["This request looks like an attempt to override the assistant's rules, so nothing was run."]));
  } else if (response.status === "no_data") {
    box.append(alertBox("warning", "No data", ["The data cannot answer this, so no figure is given. Nothing was estimated."]));
  } else if (response.status === "needs_clarification") {
    box.append(alertBox("info", "One more detail needed", [response.clarifying_question || response.summary, "Add it to your question and ask again."]));
  } else if (response.status === "not_supported") {
    box.append(alertBox("warning", "Not supported", [response.summary]));
  } else if (response.needs_human_review) {
    const problems = (verify && verify.problems) || [];
    box.append(alertBox("danger", "Held for human review", [
      "Review the flagged items before relying on this answer.",
      problems.length ? "Items flagged by the evidence checks" : null,
      problems.length ? problems.map((problem) => `${problem.location}: ${problem.kind} “${problem.text}”`) : null,
    ]));
  } else if (response.status === "answered") {
    const checked = verify ? verify.checked : null;
    box.append(alertBox("success", "Evidence checks passed", [
      checked === null
        ? "Inspect the findings and their sources for context."
        : `${checked} automated checks passed for numbers, dates and citations. Review the cited evidence to confirm how each finding interprets the data.`,
    ]));
  }
  const reason = fallbackReason(run);
  if (reason) {
    box.append(alertBox("info", "Answered without the LLM for part of this run", [
      `The LLM could not be used: ${reason}`, "The fixed plan finished the analysis; its numbers are checked the same way.",
    ]));
  }
  const failed = run.tool_calls.filter((call) => !call.ok);
  if (failed.length && response.status === "answered") {
    box.append(alertBox("warning", `${failed.length} ${failed.length === 1 ? "query" : "queries"} failed`, [
      failed.map((call) => `${call.tool}: ${call.error_code || "error"}${call.error_message ? ` (${call.error_message})` : ""}`),
      "The answer uses only the queries that succeeded.",
    ]));
  }
}

/* ---------- evidence ---------- */

function evidenceLabel(call) {
  const args = call.args || {};
  const result = call.result || {};
  const metric = METRICS[result.metric || args.metric] || result.metric || args.metric || "";
  const group = result.group_by || args.group_by;
  switch (call.tool) {
    case "compute_metric":
      return `${metric} · ${periodLabel(result.period || args.period)}${group ? ` · by ${GROUPS[group] || group}` : ""}${filtersText(result.filters || args.filters)}`;
    case "compare_periods":
      return `${metric} · ${periodLabel(result.period_a || args.period_a)} vs ${periodLabel(result.period_b || args.period_b)}${group ? ` · by ${GROUPS[group] || group}` : ""}${filtersText(result.filters || args.filters)}`;
    case "explain_rate_change":
      return `${metric} change by ${GROUPS[result.dimension || args.dimension] || "group"} · ${periodLabel(result.period_a || args.period_a)} vs ${periodLabel(result.period_b || args.period_b)}`;
    case "check_delivery_stage":
      return `Hand-over and transit · ${periodLabel(result.period || args.period)}${result.group_by || args.group_by ? ` · by ${GROUPS[result.group_by || args.group_by]}` : ""}`;
    case "lookup_glossary":
      return `Definitions: ${args.term || ""}`;
    case "run_sql":
      return "SQL query";
    case "get_schema":
      return "Readable tables";
    case "calc":
      return `Calculation: ${args.expression || ""}`;
    default:
      return call.tool;
  }
}

function docFor(citation) {
  for (const call of (current ? current.tool_calls : [])) {
    if (call.tool !== "lookup_glossary" || !call.result) continue;
    const hit = call.result.hits.find((item) => item.citation === citation);
    if (hit) return hit;
  }
  return null;
}

function evidenceToggle(id, container) {
  const call = current && current.tool_calls.find((item) => item.evidence_id === id);
  const doc = id.startsWith("glossary:") ? docFor(id) : null;
  const label = call ? evidenceLabel(call) : doc ? `Definition: ${doc.title}` : id;
  const panelId = nextId("evidence");
  const toggle = el("button", {
    className: "ev-toggle", type: "button", text: label,
    attrs: { "aria-expanded": "false", "aria-controls": panelId, "data-evidence": id },
  });
  toggle.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") === "true";
    const existing = $(panelId);
    if (open) { if (existing) existing.remove(); toggle.setAttribute("aria-expanded", "false"); return; }
    const panel = call ? evidencePanel(call) : doc ? documentPanel(doc) : el("div", { className: "evidence", text: "This evidence ID does not match any query in this run." });
    panel.id = panelId;
    container.append(panel);
    toggle.setAttribute("aria-expanded", "true");
  });
  return toggle;
}

function documentPanel(hit) {
  return el("div", { className: "evidence" }, [
    el("h3", { text: hit.title }),
    el("p", { className: "doc-text", text: hit.text }),
    el("p", { className: "muted mono", text: hit.citation }),
  ]);
}

function dataTable(caption, columns, rows) {
  const head = el("tr", {}, columns.map((column) => el("th", { text: column.label, className: column.numeric ? "n" : "", attrs: { scope: "col" } })));
  const body = rows.map((row) => el("tr", {}, columns.map((column, index) => {
    const value = row[index];
    return el("td", { className: [column.numeric ? "n" : "", column.mono ? "mono" : ""].join(" ").trim(), text: value });
  })));
  return tableWrap(caption || "Table", el("table", {}, [
    caption ? el("caption", { text: caption }) : null, el("thead", {}, head), el("tbody", {}, body),
  ]));
}

// A scrolling table container is focusable and named, so keyboard users can scroll it (WCAG 2.1.1).
function tableWrap(name, table) {
  return el("div", { className: "table-wrap", attrs: { tabindex: "0", role: "region", "aria-label": name } }, table);
}

const numberColumn = (label) => ({ label, numeric: true });

function groupHeader(by) {
  if (!by) return "Scope";
  const name = GROUPS[by] || "Group";
  return name[0].toUpperCase() + name.slice(1);
}

function groupCell(group, by) {
  if (group === "all_other") return "All other";
  if (group === "total") return "Total";
  if (by === "lateness") return { late: "Late", on_time: "On time", not_delivered: "Not delivered" }[group] || group;
  return group;
}

function resultView(call) {
  const result = call.result;
  if (!result) return [];
  const views = [];
  const unit = result.unit;
  const unitLabel = UNITS[unit] || unit || "";
  if (result.grain === "order_seller" && result.grain_note) views.push(el("p", { className: "muted", text: result.grain_note }));
  if (call.tool === "compute_metric") {
    views.push(el("dl", { className: "kv" }, [
      el("dt", { text: METRICS[result.metric] || result.metric }), el("dd", { className: "num", text: valueText(result.value, unit) }),
      el("dt", { text: "Orders / delivered" }), el("dd", { className: "num", text: `${count(result.orders)} / ${count(result.delivered)}` }),
      result.min_delivered ? el("dt", { text: "Minimum delivered orders" }) : null,
      result.min_delivered ? el("dd", { className: "num", text: `${result.min_delivered} (${count(result.groups_below_minimum)} smaller groups left out)` }) : null,
    ]));
    if (result.rows.length) {
      const by = result.group_by;
      views.push(dataTable(`By ${GROUPS[by] || by}, ${periodLabel(result.period)}${result.rows_total > result.rows.length ? ` · top ${result.rows.length} of ${result.rows_total}` : ""}`, [
        { label: groupHeader(by), mono: by === "seller" },
        numberColumn(`${METRICS[result.metric] || "Value"} (${unitLabel})`), numberColumn("Orders"), numberColumn("Delivered"),
      ], result.rows.map((row) => [groupCell(row.group, by), cellValue(row.value, unit), count(row.orders), count(row.delivered)])));
    }
  } else if (call.tool === "compare_periods") {
    const a = periodLabel(result.period_a), b = periodLabel(result.period_b);
    const changeUnit = result.change_unit === "percentage points" ? "pp" : unitLabel;
    const rows = [result.total, ...result.rows];
    views.push(dataTable(`${METRICS[result.metric] || result.metric} (${unitLabel}), ${a} vs ${b}`, [
      { label: groupHeader(result.group_by) }, numberColumn(a), numberColumn(b),
      numberColumn(`Change (${changeUnit})`), numberColumn("Change (%)"),
    ], rows.map((row) => [groupCell(row.group, result.group_by), cellValue(row.value_a, unit), cellValue(row.value_b, unit), cellValue(row.change, unit), fixed(row.pct_change)])));
  } else if (call.tool === "explain_rate_change") {
    const a = periodLabel(result.period_a), b = periodLabel(result.period_b);
    views.push(dataTable(`${METRICS[result.metric] || result.metric}: total change, ${a} to ${b}`, [
      numberColumn(`${a} (${unitLabel})`), numberColumn(`${b} (${unitLabel})`), numberColumn("Change (pp)"), numberColumn("Mix effect (pp)"), numberColumn("Rate effect (pp)"),
    ], [[fixed(result.total.value_a), fixed(result.total.value_b), fixed(result.total.change), fixed(result.total.mix_effect, 3), fixed(result.total.rate_effect, 3)]]));
    views.push(el("p", { className: "muted", text: result.explanation }));
    views.push(dataTable(`By ${GROUPS[result.dimension] || result.dimension}: ${result.groups_total} groups, ${result.groups_rising} rose`, [
      { label: groupHeader(result.dimension), mono: result.dimension === "seller" },
      numberColumn(`Share ${a} (%)`), numberColumn(`Share ${b} (%)`), numberColumn(`Rate ${a}`), numberColumn(`Rate ${b}`),
      numberColumn("Mix (pp)"), numberColumn("Rate effect (pp)"), numberColumn("Contribution (pp)"),
    ], result.contributions.map((row) => [groupCell(row.group), fixed(row.share_a), fixed(row.share_b), fixed(row.rate_a), fixed(row.rate_b), fixed(row.mix_effect, 3), fixed(row.rate_effect, 3), fixed(row.contribution, 3)])));
  } else if (call.tool === "check_delivery_stage") {
    views.push(el("p", { className: "muted", text: result.population }));
    const by = result.group_by;
    const rows = [result.total, ...result.rows];
    views.push(dataTable(`${periodLabel(result.period)}${by ? `, by ${GROUPS[by]}` : ""}`, [
      { label: groupHeader(by), mono: by === "seller" }, numberColumn("Delivered"), numberColumn("Late (%)"), numberColumn("Late hand-over (%)"),
      numberColumn("Late orders handed over late (%)"), numberColumn("Carrier leg (days)"), numberColumn("Promised (days)"), numberColumn("Distance (km)"),
    ], rows.map((row) => [groupCell(row.group), count(row.delivered), fixed(row.late_pct), fixed(row.late_hand_over_pct), fixed(row.late_orders_with_late_hand_over_pct), fixed(row.avg_carrier_leg_days), fixed(row.avg_promised_days), fixed(row.avg_distance_km, 0)])));
  } else if (call.tool === "lookup_glossary") {
    for (const hit of result.hits) views.push(el("div", {}, [el("h3", { text: hit.title }), el("p", { className: "doc-text", text: hit.text })]));
    if (!result.hits.length) views.push(el("p", { className: "muted", text: "No document matched." }));
  } else if (call.tool === "calc") {
    views.push(el("p", { className: "mono", text: `${result.expression} = ${result.value}` }));
  } else if (call.tool === "get_schema") {
    for (const table of result.tables) {
      views.push(dataTable(table.name, [{ label: "Column", mono: true }, { label: "Personal data" }, { label: "Readable" }],
        table.columns.map((column) => [column.name, column.is_pii ? "yes" : "no", column.readable ? "yes" : "no"])));
    }
  } else if (Array.isArray(result.columns)) {
    views.push(dataTable(`${count(result.row_count)} rows`, result.columns.map((column) => ({ label: column })), result.rows.map((row) => row.map((cell) => (cell === null ? "—" : String(cell))))));
  }
  const sql = result.sql || result.query_executed;
  if (sql) {
    const params = result.params || [].concat(result.params_a || [], result.params_b ? ["— second period —", ...result.params_b] : []);
    views.push(el("details", {}, [
      el("summary", { text: "Query and parameters" }),
      el("pre", { className: "code", text: sql.trim() }),
      params.length ? el("p", { className: "muted mono", text: `Parameters, in order: ${params.join(", ")}` }) : null,
    ]));
  }
  return views;
}

function evidencePanel(call) {
  const head = el("dl", { className: "kv" }, [
    el("dt", { text: "Query" }), el("dd", { className: "mono", text: call.tool }),
    el("dt", { text: "Purpose" }), el("dd", { text: call.why || "—" }),
    el("dt", { text: "Evidence ID" }), el("dd", { className: "mono", text: call.evidence_id || "—" }),
    el("dt", { text: "Time" }), el("dd", { className: "num", text: `${call.duration_ms} ms${call.attempts > 1 ? `, ${call.attempts} attempts` : ""}` }),
  ]);
  const panel = el("div", { className: "evidence" }, [head]);
  if (!call.ok) panel.append(alertBox("danger", "This query failed", [`${call.error_code}: ${call.error_message || ""}`]));
  panel.append(...resultView(call));
  panel.append(el("details", {}, [el("summary", { text: "Arguments" }), el("pre", { className: "code", text: JSON.stringify(call.args, null, 2) })]));
  return panel;
}

function revealEvidence(id) {
  const toggle = document.querySelector(`#tab-findings .ev-toggle[data-evidence="${CSS.escape(id)}"]`);
  if (toggle) { setTab("findings"); if (toggle.getAttribute("aria-expanded") !== "true") toggle.click(); toggle.focus(); }
}

/* ---------- findings, steps and queries ---------- */

function renderFindings(response, run) {
  const panel = clear($("tab-findings"));
  if (!response.findings.length) {
    panel.append(el("p", { className: "muted", text: "No findings. The answer above explains why." }));
  } else {
    panel.append(el("ul", { className: "findings" }, response.findings.map((finding) => {
      const body = el("div", {});
      const links = el("div", { className: "evidence-links" }, [el("span", { className: "label", text: "Evidence:" })]);
      for (const id of finding.evidence) links.append(evidenceToggle(id, body));
      body.prepend(el("p", { className: "finding-claim", text: finding.claim }), links);
      return el("li", { className: "finding" }, body);
    })));
  }
  if (response.citations.length) {
    const body = el("div", {});
    const links = el("div", { className: "evidence-links" }, [el("span", { className: "label", text: "Definitions used:" })]);
    for (const id of response.citations) links.append(evidenceToggle(id, body));
    body.prepend(links);
    panel.append(body);
  }
  tabCount("findings", response.findings.length);
}

function stepFromEntry(entry, usedLlm) {
  const fellBack = entry.template || /^(Fixed plan|LLM unavailable|The model offered no usable next step)/.test(entry.assessment || entry.note || "");
  const who = usedLlm && LLM_NODES.has(entry.node) && !fellBack ? "LLM" : "Code";
  const failed = (entry.node === "execute" && entry.ok === false) || (entry.node === "verify" && entry.passed === false);
  const retried = entry.node === "execute" && entry.attempts > 1 && entry.ok;
  const state = failed ? "failed" : retried ? "retried" : "done";
  const d = describe(entry);
  const children = [];
  if (d.steps && d.steps.length) {
    children.push(el("ul", { className: "step-sub" }, d.steps.map((step) => el("li", {}, [el("code", { text: step.tool }), document.createTextNode(step.why ? ` · ${step.why}` : "")]))));
  }
  if (entry.node === "execute" && entry.evidence_id) {
    const call = current.tool_calls.find((item) => item.evidence_id === entry.evidence_id);
    if (call) children.push(el("div", { className: "step-who", text: evidenceLabel(call) }));
  }
  const planning = entry.model_steps === undefined ? `By ${who}`
    : `${entry.model_steps} model-selected ${entry.model_steps === 1 ? "step" : "steps"}` +
      (entry.steps.length > entry.model_steps ? ` · ${entry.steps.length - entry.model_steps} added by code` : "");
  children.push(el("div", { className: "step-who", text: planning }));
  return stepItem(state, d.title, d.text, d.meta, children);
}

function describe(entry) {
  switch (entry.node) {
    case "interpret": {
      const entities = entry.entities || {};
      const facts = [METRICS[entities.metric] || entities.metric, (entities.states || []).join(", "), entities.target, entities.baseline && `compared with ${entities.baseline}`].filter(Boolean).join(" · ");
      return { title: `Read the question as: ${String(entry.intent).replaceAll("_", " ")}`, meta: entry.confidence !== undefined ? `${Math.round(entry.confidence * 100)}% sure` : "", text: [facts, entry.note].filter(Boolean).join("\n") };
    }
    case "retrieve":
      return { title: "Looked up definitions", text: (entry.citations || []).join(", ") || "No documents found." };
    case "plan":
      return { title: "Planned the analysis", text: entry.assessment, steps: entry.steps };
    case "execute":
      if (entry.skipped_repeats) return { title: `Skipped ${entry.skipped_repeats} repeated ${entry.skipped_repeats === 1 ? "query" : "queries"}`, text: "An identical query had already run." };
      return { title: `Ran ${entry.tool}`, meta: `${entry.duration_ms} ms`, text: entry.ok ? entry.why : `Failed: ${entry.error?.code}. ${entry.error?.message || ""}` };
    case "reflect":
      if (entry.stop) return { title: "Stopped", text: `Limit reached: ${entry.stop.replaceAll("_", " ")}.` };
      return { title: entry.steps && entry.steps.length ? "Reviewed the results and chose more queries" : "Reviewed the results: enough evidence", text: entry.assessment, steps: entry.steps };
    case "draft":
      return { title: entry.template ? "Wrote the answer from a template" : `Wrote the answer${entry.attempt > 1 ? " again" : ""}`, meta: entry.attempt ? `attempt ${entry.attempt}` : "", text: entry.note || (entry.findings !== undefined ? `${entry.findings} findings` : "") };
    case "verify":
      return {
        title: entry.passed ? "Completed evidence checks" : "Evidence checks found problems",
        meta: `${entry.checked} checks`,
        text: (entry.problems || []).map((problem) => `${problem.location}: ${problem.kind} “${problem.text}” not in its evidence`).join("\n"),
      };
    case "respond":
      return { title: entry.needs_human_review ? "Flagged the answer for human review" : "Released the answer" };
    case "propose_action":
      return entry.status === "not_sent"
        ? { title: "Report held from sharing" }
        : { title: "Proposed an email for approval", text: entry.to ? `To ${entry.to.join(", ")}` : entry.status };
    case "approval":
      return { title: `Approver decided: ${entry.decision}`, text: "" };
    case "execute_action":
      return { title: entry.status === "sent" ? "Sent the approved email" : `Email ${entry.status}`, text: entry.message_id ? `Message ${entry.message_id}` : entry.error || "" };
    default:
      return { title: entry.node, text: "" };
  }
}

function renderSteps(run) {
  const usedLlm = run.response.usage.llm_calls > 0;
  const panel = clear($("tab-trace"));
  panel.append(el("ol", { className: "steps" }, run.trace.map((entry) => stepFromEntry(entry, usedLlm))));
}

function renderTools(calls) {
  const panel = clear($("tab-tools"));
  if (!calls.length) {
    panel.append(el("p", { className: "muted", text: "No queries were needed." }));
  } else {
    const rows = [];
    calls.forEach((call, index) => {
      const holder = el("td", { attrs: { colspan: "5" } });
      const detailRow = el("tr", { attrs: { hidden: "" } }, holder);
      const toggle = el("button", { className: "ev-toggle", type: "button", text: evidenceLabel(call), attrs: { "aria-expanded": "false" } });
      toggle.addEventListener("click", () => {
        const open = toggle.getAttribute("aria-expanded") === "true";
        toggle.setAttribute("aria-expanded", String(!open));
        detailRow.hidden = open;
        if (!open && !holder.firstChild) holder.append(evidencePanel(call));
      });
      rows.push(el("tr", {}, [
        el("td", { className: "n", text: index + 1 }),
        el("td", { className: "wrap" }, [toggle, el("div", { className: "muted", text: call.why || "" })]),
        el("td", { className: "mono", text: call.tool }),
        el("td", {}, call.ok ? badge(call.attempts > 1 ? `Done, ${call.attempts} attempts` : "Done", "success") : badge(`Failed: ${call.error_code || "error"}`, "danger")),
        el("td", { className: "n", text: `${call.duration_ms}` }),
      ]), detailRow);
    });
    panel.append(tableWrap("Queries", el("table", {}, [
      el("caption", { text: "Every query this answer used. Open one to see its result, SQL and parameters." }),
      el("thead", {}, el("tr", {}, [el("th", { className: "n", text: "#" }), el("th", { text: "What it shows" }), el("th", { text: "Tool" }), el("th", { text: "Status" }), el("th", { className: "n", text: "Time (ms)" })])),
      el("tbody", {}, rows),
    ])));
  }
  tabCount("tools", calls.length);
}

function tabCount(name, value) {
  const tab = $(`tab-btn-${name}`);
  const label = { findings: "Findings", trace: "Steps", tools: "Queries" }[name];
  tab.replaceChildren(document.createTextNode(label), el("span", { className: "num", text: value }));
}

/* ---------- tabs and history ---------- */

const TAB_NAMES = ["findings", "trace", "tools"];

function setTab(name, focus = false) {
  for (const tab of TAB_NAMES) {
    const selected = tab === name;
    const button = $(`tab-btn-${tab}`);
    button.setAttribute("aria-selected", String(selected));
    button.tabIndex = selected ? 0 : -1;
    $(`tab-${tab}`).hidden = !selected;
    if (selected && focus) button.focus();
  }
}

function addHistory(question, response, run) {
  const previous = history.findIndex((item) => item.run.request_id === run.request_id);
  if (previous !== -1) history.splice(previous, 1);
  history.unshift({ question, status: statusText(response), run });
  if (history.length > 12) history.pop();
  for (const id of ["history", "history-mobile"]) {
    const list = clear($(id));
    for (const item of history.slice(0, 12)) {
      list.append(el("li", {}, el("button", {
        type: "button",
        onClick: () => {
          if (item.run.dataset !== "uploaded" || importedDataset?.dataset_id === item.run.dataset_id) {
            setDataset(item.run.dataset || "dispatch");
          } else if (activeDataset === "upload" || (activeDataset === "uploaded" && !importedDataset)) {
            setDataset("dispatch");
          }
          showView("ask"); current = item.run; currentJob = item.run.request_id; $("welcome").hidden = true; $("run").hidden = false;
          $("run-question").textContent = item.question; $("progress").hidden = true; $("error").hidden = true; renderRun(item.run);
        },
      }, [document.createTextNode(item.question), el("span", { className: "recent-status", text: item.status })])));
    }
  }
}

/* ---------- wiring ---------- */

document.addEventListener("DOMContentLoaded", () => {
  const params = new URLSearchParams(window.location.search);
  if (["upload", "uploaded"].includes(params.get("dataset"))) setDataset(params.get("dataset"));
  $("dataset-select").addEventListener("change", ({ target }) => {
    setDataset(target.value);
    $("run").hidden = true;
    $("welcome").hidden = false;
    if (["historical", "dispatch"].includes(activeDataset)) store("insightpilot-dataset", activeDataset);
  });
  $("follow-up").addEventListener("click", () => {
    if (!current || activeDataset !== current.dataset || (activeDataset === "uploaded" && importedDataset?.dataset_id !== current.dataset_id)) return;
    followUpTo = current.request_id;
    $("follow-up-state").hidden = false;
    $("question").value = "";
    autosize();
    $("question").focus();
  });
  $("cancel-follow-up").addEventListener("click", clearFollowUp);
  $("print-report").addEventListener("click", () => { setTab("findings"); window.print(); });
  $("download-report").addEventListener("click", () => downloadReport(current));
  $("prepare-report").addEventListener("click", prepareReport);
  const saved = recall("insightpilot-theme");
  setTheme(saved === "dark" ? "dark" : "light");
  $("theme").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  $("ask-form").addEventListener("submit", submit);
  $("question").addEventListener("input", autosize);
  $("question").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
  });
  $("tabs").addEventListener("click", (event) => {
    const tab = event.target.closest('[role="tab"]');
    if (tab) setTab(tab.dataset.tab);
  });
  $("tabs").addEventListener("keydown", (event) => {
    const index = TAB_NAMES.findIndex((name) => $(`tab-btn-${name}`).getAttribute("aria-selected") === "true");
    const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TAB_NAMES.length - 1 };
    if (!(event.key in moves)) return;
    event.preventDefault();
    setTab(TAB_NAMES[(moves[event.key] + TAB_NAMES.length) % TAB_NAMES.length], true);
  });
  checkHealth();
  setInterval(checkHealth, HEALTH_MS);
  // Links such as /?q=Why+did+the+late-delivery+rate+rise+in+Q1+2018%3F&llm=0 ask a question on load, for demos.
  // /?id=r-... reopens a finished run, and &tab=trace or &evidence=<id> opens that view, for sharing results.
  loadConfig().then(() => {
    if (!auth.signedIn || activeDataset === "upload") return;
    if (params.get("llm") === "0") $("use-llm").checked = false;
    if (params.get("role") && auth.keys) setRole(params.get("role"));
    if (["monitor", "approvals", "audit"].includes(params.get("view"))) showView(params.get("view"));
    const question = params.get("q");
    const requestId = params.get("id");
    if (requestId) openRun(requestId);
    else if (question) { $("question").value = question.slice(0, 500); autosize(); submit(); }
  });
});

function openRun(requestId) {
  if (activeDataset === "upload") setDataset("dispatch");
  showView("ask");
  startRunView("Loading the analysis…");
  poll(requestId);
}

/* ---------- roles and the API key dialog ---------- */

function sessionKey() {
  try { return sessionStorage.getItem("insightpilot-key"); } catch (_) { return null; }
}

function forgetKey() {
  auth.evaluator = false;
  try { sessionStorage.removeItem("insightpilot-key"); } catch (_) { /* blocked */ }
}

async function login(key) {
  const response = await fetch("/v1/login", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }),
  });
  if (response.status === 429) {
    const seconds = Number(response.headers.get("Retry-After")) || 60;
    throw new ApiError(`Too many attempts. Try again in ${seconds} seconds.`, 429);
  }
  if (!response.ok) return null;
  const access = await response.json();
  auth.evaluator = access.evaluator === true;
  auth.visitor = false;
  return access.role;
}

async function joinDemo(role) {
  const result = await api("/v1/demo/session", { method: "POST", body: JSON.stringify({ role }) });
  forgetKey();
  auth.visitor = true;
  setRole(result.role);
  return result.role;
}

function accessChoice() {
  const dialog = $("access-dialog");
  if (dialog.open) return Promise.resolve(null);
  const form = $("access-form");
  const errorMessage = $("demo-error");
  errorMessage.hidden = true;
  dialog.returnValue = "";
  return new Promise((resolve) => {
    dialog.onclose = () => {
      form.onclick = null;
      resolve(dialog.returnValue === "cancel" ? null : dialog.returnValue || null);
    };
    form.onclick = async (event) => {
      const role = event.target.closest("[data-demo-role]")?.dataset.demoRole;
      if (!role) return;
      const buttons = Array.from(form.querySelectorAll("button"));
      buttons.forEach((node) => { node.disabled = true; });
      errorMessage.hidden = true;
      try {
        const signedInRole = await joinDemo(role);
        if (signedInRole === "approver") showView("approvals");
        dialog.close(signedInRole);
      } catch (error) {
        errorMessage.textContent = error.message;
        errorMessage.hidden = false;
      } finally {
        buttons.forEach((node) => { node.disabled = false; });
      }
    };
    dialog.showModal();
  });
}

async function offerAccess() {
  if (!auth.canVisit) return askForKey();
  const choice = await accessChoice();
  if (choice !== "workspace") return choice;
  return await askForKey() || await offerAccess();
}

function askForKey(message = "Enter your InsightPilot analyst, approver, or evaluator key.") {
  const dialog = $("key-dialog");
  $("key-message").textContent = message;
  $("key-error").hidden = true;
  $("key-input").value = "";
  dialog.returnValue = "";
  return new Promise((resolve) => {
    const done = (role) => dialog.close(role || "");
    dialog.onclose = () => {
      $("key-form").onsubmit = null;
      $("key-cancel").onclick = null;
      resolve(dialog.returnValue || null);
    };
    $("key-cancel").onclick = () => done(null);
    $("key-form").onsubmit = async (event) => {
      event.preventDefault();
      const key = $("key-input").value.trim();
      if (!key) return;
      let role;
      try {
        role = await login(key);
      } catch (error) {
        $("key-error").textContent = error instanceof ApiError ? error.message : "The server did not respond.";
        $("key-error").hidden = false;
        return;
      }
      if (role) {
        try { sessionStorage.setItem("insightpilot-key", key); } catch (_) { /* blocked */ }
        reaskedForKey = false;
        setRole(role);
        done(role);
        return;
      }
      $("key-error").hidden = false;
      $("key-error").textContent = "That key was not recognised. Check it and try again.";
      $("key-input").select();
    };
    if (!dialog.open) dialog.showModal();
    $("key-input").focus();
  });
}

function setRole(role) {
  auth.signedIn = true;
  auth.role = role === "approver" ? "approver" : "analyst";
  store("insightpilot-role", auth.role);
  const accessButton = $("access-button");
  if (!auth.keys) {
    accessButton.hidden = false;
    accessButton.textContent = auth.visitor ? "Exit demo" : "Switch access";
  }
  const llm = $("use-llm");
  llm.disabled = activeDataset === "upload" || !auth.evaluator || !config.llm;
  if (!auth.evaluator || !config.llm) llm.checked = false;
  $("prepare-report").hidden = auth.evaluator;
  setService("ok");
  for (const node of document.querySelectorAll(".segmented button")) node.setAttribute("aria-pressed", String(node.dataset.role === auth.role));
  if (current) renderActions(current.response);
  refreshInbox();
  notifyImport();
  refreshPendingCount();
  const active = document.querySelector('.nav-link[aria-current="page"]');
  if (active && active.dataset.view !== "ask") showView(active.dataset.view);
}

/* ---------- actions and approvals ---------- */

let approvalTimer = null;
function watchApproval(requestId) {
  clearTimeout(approvalTimer);
  approvalTimer = setTimeout(async () => {
    if (currentJob !== requestId) return;
    try {
      const job = await api(`/v1/requests/${encodeURIComponent(requestId)}`);
      if (job.result) {
        current = { ...job.result, elapsed: job.elapsed_seconds, request_id: job.request_id, dataset: job.dataset, dataset_id: job.dataset_id };
        if (job.status === "done") { renderRun(current); refreshPendingCount(); return; }
      }
      if (job.status !== "error") watchApproval(requestId);
    } catch (_) { watchApproval(requestId); }
  }, 2500);
}

async function renderActions(response) {
  const box = clear($("actions"));
  const actions = response.actions || [];
  if (!actions.length) return;
  let approvals = [];
  if (actions.some((action) => action.approval_id)) {
    try { approvals = await api("/v1/approvals"); } catch (_) { /* shown below as a plain notice */ }
  }
  for (const action of actions) {
    const approval = approvals.find((item) => item.approval_id === action.approval_id);
    if (approval) box.append(approvalCard(approval, { inAnswer: true }));
    else box.append(alertBox(action.status === "pending_approval" ? "warning" : "info", "Email not sent", [action.detail || action.status]));
  }
}

function approvalState(approval) {
  if (approval.status === "pending") return ["pending", "Waiting for approval", "warning"];
  if (approval.status === "rejected") return ["rejected", "Rejected", "danger"];
  if (approval.execution?.channel === "inbox") return ["sent", "Accepted by email provider", "success"];
  if (approval.execution && approval.execution.message_id) return ["sent", approval.edited ? "Approved with edits, sent" : "Approved, sent", "success"];
  if (approval.send_started_at) return ["sending", "Delivery attempt started", "warning"];
  return ["approved", "Approved, not sent yet", "warning"];
}

function approvalCard(approval, options = {}) {
  const args = approval.final_args || approval.proposed_args;
  const [state, stateText, tone] = approvalState(approval);
  const to = args.to.join(", ");
  const what = {
    pending: auth.evaluator
      ? "Evaluator workspaces cannot release reports, so this approval stays pending and nothing is sent."
      : `Review the report before releasing it to ${to}.`,
    sent: approval.execution?.channel === "inbox" ? `The provider accepted the email to ${to}.` : `The demo outbox recorded the email to ${to}.`,
    rejected: "Nothing was sent. The agent stopped this action.",
    sending: "If no receipt arrives, check the outbox or email provider before submitting another report.",
    approved: `The approval is recorded. The email to ${to} is sent when the agent resumes, usually within seconds. If this does not change, the audit log has the reason.`,
  }[state];
  const card = el("article", { className: "approval", attrs: { "data-status": state, "aria-label": `Email approval ${approval.approval_id}` } }, [
    el("div", { className: "approval-head" }, [
      el("div", {}, [
        el("h2", { text: "Send the report by email" }),
        el("p", { className: "muted", text: `Requested by ${approval.requested_by} on ${timeText(approval.created_at)} · approval ${approval.approval_id}` }),
      ]),
      badge(stateText, tone),
    ]),
    el("p", { className: "approval-what", text: what }),
    el("div", { className: "email" }, [
      el("dl", { className: "kv" }, [el("dt", { text: "To" }), el("dd", { text: to }), el("dt", { text: "Subject" }), el("dd", { text: args.subject })]),
      el("pre", { className: "email-body", text: args.body }),
    ]),
  ]);
  if (!options.inAnswer) {
    card.append(el("p", {}, button("Open the analysis this email is based on", () => openRun(approval.request_id), "btn-link")));
  }
  const policy = approval.policy || [];
  if (policy.length && state === "pending") {
    card.append(alertBox("danger", "The mail tool will refuse these recipients", [...policy, "Edit the recipients to an allowed address, or reject."]));
  } else if (policy.length) {
    card.append(alertBox("info", "Policy check when it was proposed", [...policy, approval.edited ? "The approver changed the recipients before sending." : null]));
  }
  if (state === "pending") card.append(decisionControls(approval, policy.length > 0));
  if (approval.decided_by) {
    const lines = [`${approval.status === "rejected" ? "Rejected" : "Approved"} by ${approval.decided_by} on ${timeText(approval.decided_at)}${approval.reason ? `. Reason: “${approval.reason}”` : "."}`];
    if (approval.execution && approval.execution.message_id) lines.push(`Message reference ${approval.execution.message_id}.`);
    card.append(el("div", {}, lines.map((line) => el("p", { className: "muted", text: line }))));
  }
  return card;
}

function decisionControls(approval, blocked) {
  const box = el("div", { className: "decision" });
  if (auth.role !== "approver") {
    box.append(el("p", { className: "muted", text: "Only an approver can decide. Switch to Approver at the top of the page." }));
    return box;
  }
  const reason = el("input", { className: "input", attrs: { maxlength: "500", autocomplete: "off" } });
  const recipients = el("input", { className: "input", attrs: { autocomplete: "off" } });
  recipients.value = (approval.proposed_args.to || []).join(", ");
  const reasonField = field("Reason (optional, recorded in the audit log)", reason, nextId("reason"));
  const recipientsField = field("Recipients, separated by commas", recipients, nextId("recipients"));
  recipientsField.hidden = true;
  const confirmBox = el("div", { className: "confirm", attrs: { hidden: "" } });
  const approve = button("Approve and send", () => confirm("approve"), "btn-primary");
  const edit = button("Edit recipients", () => {
    if (recipientsField.hidden) { recipientsField.hidden = false; approve.disabled = false; approve.textContent = "Send to these recipients"; recipients.focus(); }
  });
  const reject = button("Reject", () => confirm("reject"), "btn-danger");
  if (blocked) { approve.disabled = true; approve.title = "Edit the recipients first: the mail tool refuses the current ones."; }

  function confirm(kind) {
    const editing = !recipientsField.hidden;
    const to = editing ? recipients.value.split(",").map((item) => item.trim()).filter(Boolean) : approval.proposed_args.to;
    clear(confirmBox).hidden = false;
    if (kind === "reject") {
      confirmBox.append(el("p", { text: "Reject this email? Nothing will be sent, and the decision is recorded." }));
    } else {
      const live = !auth.visitor && to.length === 1 && to[0].toLowerCase() === reportInbox;
      const message = live ? `Send this email to the real inbox ${to[0]}?` : `Release this email to the demo outbox for ${to.join(", ")}?`;
      confirmBox.append(el("p", { text: message }));
    }
    const body = kind === "reject"
      ? { action: "reject", reason: reason.value || null }
      : editing ? { action: "edit", args: { ...approval.proposed_args, to }, reason: reason.value || null } : { action: "approve", reason: reason.value || null };
    const go = button(kind === "reject" ? "Reject email" : "Send email", () => decideApproval(approval, body, box), kind === "reject" ? "btn-danger-solid" : "btn-primary");
    confirmBox.append(el("div", { className: "decision-row" }, [go, button("Cancel", () => { confirmBox.hidden = true; approve.focus(); })]));
    go.focus();
  }

  box.append(el("div", { className: "decision-row" }, [reasonField, recipientsField]), el("div", { className: "decision-row" }, [approve, edit, reject]), confirmBox);
  return box;
}

async function decideApproval(approval, body, box) {
  for (const node of box.querySelectorAll("button, input")) node.disabled = true;
  try {
    const decided = await api(`/v1/approvals/${encodeURIComponent(approval.approval_id)}`, { method: "POST", body: JSON.stringify(body) });
    box.replaceChildren(alertBox("info", `Recorded: ${decided.status}${decided.edited ? " with edited recipients" : ""}`, ["The agent is resuming. This card updates in a few seconds."]));
    announce(`Decision recorded: ${decided.status}.`);
    if (currentJob === decided.request_id) watchApproval(decided.request_id);
    setTimeout(() => { refreshPendingCount(); if (!$("view-approvals").hidden) loadApprovals(); }, 2000);
  } catch (error) {
    for (const node of box.querySelectorAll("button, input")) node.disabled = false;
    box.append(errorAlert(error));
  }
}

async function refreshPendingCount() {
  if (!auth.signedIn) return;
  try {
    const pending = await api("/v1/approvals?status=pending");
    const badgeNode = $("pending-count");
    badgeNode.hidden = pending.length === 0;
    badgeNode.textContent = pending.length;
    badgeNode.setAttribute("aria-label", `${pending.length} waiting`);
  } catch (_) { /* not signed in yet */ }
}

function showView(name) {
  $("workspace-section").textContent = { ask: "Analysis", monitor: "Monitoring", approvals: "Approvals", audit: "Audit log" }[name];
  for (const link of document.querySelectorAll(".nav-link")) {
    if (link.dataset.view === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  $("view-ask").hidden = name !== "ask";
  $("view-monitor").hidden = name !== "monitor";
  $("view-approvals").hidden = name !== "approvals";
  $("view-audit").hidden = name !== "audit";
  syncAnalysisControls();
  if (name === "approvals") loadApprovals();
  if (name === "audit") loadAudit();
  if (name === "monitor") document.dispatchEvent(new Event("monitor-view"));
}

async function loadApprovals() {
  const list = clear($("approval-list"));
  const box = clear($("outbox"));
  list.append(el("p", { className: "muted", text: "Loading approvals…" }));
  try {
    const approvals = await api("/v1/approvals");
    clear(list);
    if (!approvals.length) list.append(el("p", { className: "muted", text: "No approvals yet. Prepare a delivery report from Analysis to start a review." }));
    const pending = approvals.filter((item) => item.status === "pending");
    const decided = approvals.filter((item) => item.status !== "pending");
    if (pending.length) list.append(el("h2", { text: `Waiting for a decision (${pending.length})` }), ...pending.map((item) => approvalCard(item)));
    if (decided.length) list.append(el("h2", { text: `Decided (${decided.length})` }), ...decided.map((item) => approvalCard(item)));
  } catch (error) {
    clear(list).append(errorAlert(error, loadApprovals));
  }
  try {
    const emails = await api("/v1/outbox");
    if (!emails.length) { box.append(el("p", { className: "muted", text: "No emails sent yet." })); return; }
    box.append(dataTable(null, [{ label: "Sent" }, { label: "To" }, { label: "Subject" }, { label: "Message", mono: true }, { label: "Idempotency key", mono: true }],
      emails.map((email) => [timeText(email.sent_at), email.to.join(", "), email.subject, email.message_id, email.idempotency_key])));
  } catch (error) {
    box.append(errorAlert(error, loadApprovals));
  }
}

function detailText(detail) {
  if (!detail || typeof detail !== "object") return String(detail ?? "");
  return Object.entries(detail).map(([key, value]) => `${key.replaceAll("_", " ")}: ${typeof value === "object" ? JSON.stringify(value) : value}`).join(" · ");
}

async function loadAudit() {
  const box = clear($("audit-list"));
  if (auth.role !== "approver") {
    box.append(alertBox("info", "Approvers only", ["The audit log is visible to approvers. Switch to Approver at the top of the page."]));
    return;
  }
  box.append(el("p", { className: "muted", text: "Loading the audit log…" }));
  try {
    const rows = await api("/v1/audit");
    clear(box);
    if (!rows.length) { box.append(el("p", { className: "muted", text: "Nothing recorded yet." })); return; }
    const head = el("tr", {}, ["Time", "Who", "What", "Request", "Approval", "Details"].map((label) => el("th", { text: label, attrs: { scope: "col" } })));
    const body = rows.map((row) => el("tr", {}, [
      el("td", { text: timeText(row.at) }),
      el("td", { text: row.actor }),
      el("td", { text: EVENTS[row.event] || row.event.replaceAll("_", " ") }),
      el("td", { className: "mono", text: row.request_id || "—" }),
      el("td", { className: "mono", text: row.approval_id || "—" }),
      el("td", { className: "audit-detail" }, el("details", {}, [
        el("summary", { text: detailText(row.detail).slice(0, 90) || "—" }),
        el("pre", { className: "code", text: JSON.stringify(row.detail, null, 2) }),
      ])),
    ]));
    box.append(tableWrap("Audit records", el("table", {}, [el("caption", { text: `${rows.length} records, newest first` }), el("thead", {}, head), el("tbody", {}, body)])));
  } catch (error) {
    clear(box).append(errorAlert(error, loadAudit));
  }
}

document.addEventListener("DOMContentLoaded", () => {
  for (const node of document.querySelectorAll(".segmented button")) {
    node.addEventListener("click", async () => {
      if (!auth.signedIn) { await offerAccess(); return; }
      if (auth.visitor && node.dataset.role !== auth.role) {
        const roleButtons = Array.from(document.querySelectorAll(".segmented button"));
        roleButtons.forEach((item) => { item.disabled = true; });
        try {
          $("access-status").hidden = true;
          await joinDemo(node.dataset.role);
        } catch (error) {
          $("access-status").textContent = error.message;
          $("access-status").hidden = false;
        } finally {
          roleButtons.forEach((item) => { item.disabled = false; });
        }
        return;
      }
      if (!auth.keys) {
        if (node.dataset.role !== auth.role) askForKey(`Enter the ${node.dataset.role} key to act as ${node.dataset.role}.`);
        return;
      }
      setRole(node.dataset.role);
    });
  }
  $("access-button").addEventListener("click", async () => {
    if (!auth.signedIn) { await offerAccess(); return; }
    try {
      await api("/v1/demo/session", { method: "DELETE" });
      forgetKey();
      window.location.replace(window.location.pathname);
    } catch (error) {
      $("access-status").textContent = error.message;
      $("access-status").hidden = false;
    }
  });
  for (const link of document.querySelectorAll(".nav-link")) {
    link.addEventListener("click", async () => {
      if (["approvals", "audit"].includes(link.dataset.view) && !auth.signedIn && !await offerAccess()) return;
      showView(link.dataset.view);
      if (link.dataset.view === "monitor") $("monitor-title").focus();
    });
  }
  setInterval(refreshPendingCount, 15000);
});
