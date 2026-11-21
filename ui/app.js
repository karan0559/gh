"use strict";

// Everything from the API, including tool results, is untrusted data. It is only ever inserted with textContent,
// never as HTML, so text planted in the data cannot run in the page.

const POLL_MS = 1000;
const STAGES = [
  { key: "interpret", label: "Understand" },
  { key: "retrieve", label: "Look up knowledge" },
  { key: "plan", label: "Plan" },
  { key: "execute", label: "Run tools" },
  { key: "reflect", label: "Reflect" },
  { key: "draft", label: "Draft" },
  { key: "verify", label: "Verify" },
  { key: "respond", label: "Answer" },
];
const STAGE_TEXT = {
  interpret: "Reading the question: intent, periods, states and seller IDs.",
  respond_early: "Answering without tools.",
  retrieve: "Looking up definitions and the analysis playbook.",
  plan: "Choosing the first tools to run.",
  execute: "Running governed tools on the sales data.",
  reflect: "Reading the results and deciding what to check next.",
  draft: "Writing the answer with evidence for every claim.",
  verify: "Checking every number, date and citation against the evidence.",
  respond: "Done.",
};
const LLM_NODES = new Set(["interpret", "plan", "reflect", "draft"]);
const TOOL_ICONS = {
  compute_metric: "∑", compare_periods: "⇄", decompose_change: "◫", check_evidence: "✓",
  run_sql: "⌗", lookup_glossary: "❡", calc: "±", get_schema: "▦",
};

const $ = (id) => document.getElementById(id);
const auth = { role: "analyst", keys: null };  // keys come from /v1/config only in demo mode
let current = null;      // the finished run being shown
let currentJob = null;   // the request being shown, for refreshing a pending approval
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
  for (const child of [].concat(children)) if (child) node.append(child);
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

const numberFormat = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
function formatCell(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return numberFormat.format(value);
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function brl(value) {
  if (typeof value !== "number") return formatCell(value);
  const amount = Math.abs(value);
  const text = amount >= 1e6 ? `R$${(amount / 1e6).toFixed(2)}M` : `R$${numberFormat.format(amount)}`;
  return value < 0 ? `−${text}` : text;
}

/* ---------- storage, guarded because it can be blocked ---------- */

function store(key, value) {
  try { localStorage.setItem(key, value); } catch (_) { /* private mode */ }
}
function recall(key) {
  try { return localStorage.getItem(key); } catch (_) { return null; }
}

/* ---------- API ---------- */

let reaskedForKey = false;

async function api(path, options = {}) {
  const key = auth.keys ? auth.keys[auth.role] : sessionKey();
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(key ? { "X-API-Key": key } : {}) },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && !auth.keys && !reaskedForKey) {
    reaskedForKey = true;
    forgetKey();
    askForKey("Your API key was not accepted. Enter your InsightPilot API key (analyst or approver):");
  }
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((item) => item.msg).join("; ") : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

/* ---------- setup ---------- */

async function loadConfig() {
  try {
    const config = await api("/v1/config");
    const pill = $("provider");
    pill.textContent = config.llm_available ? config.provider_label : "Fixed plan (no LLM key)";
    pill.className = `pill ${config.llm_available ? "pill-good" : "pill-warn"}`;
    pill.title = config.provider;
    if (!config.llm_available) {
      $("use-llm").checked = false;
      $("use-llm").disabled = true;
    }
    $("data-range").textContent =
      `Real Olist marketplace data, analysis window ${config.data_range.start} to ${config.data_range.end}. ` +
      `Amounts are in BRL. ${config.attribution || ""}`;
    renderExamples(config.examples);
    auth.keys = config.demo_keys;
    if (auth.keys) setRole(recall("insightpilot-role") || "analyst");
    else if (sessionKey()) await confirmRole(sessionKey());
    else await askForKey();
  } catch (error) {
    $("provider").textContent = "Service unavailable";
    $("provider").className = "pill pill-warn";
  }
}

function renderExamples(examples) {
  const container = clear($("examples"));
  const groups = new Map();
  for (const example of examples) {
    if (!groups.has(example.group)) groups.set(example.group, []);
    groups.get(example.group).push(example.question);
  }
  for (const [group, questions] of groups) {
    const block = el("div", { className: "example-group" }, [el("p", { className: "example-group-name", text: group })]);
    for (const question of questions) {
      block.append(el("button", {
        className: "example", type: "button", text: question,
        onClick: () => { $("question").value = question; autosize(); submit(); },
      }));
    }
    container.append(block);
  }
}

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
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
  if (question.length < 3 || pollTimer) return;
  startRunView(question);
  try {
    const accepted = await api("/v1/requests", {
      method: "POST",
      body: JSON.stringify({ question, use_llm: $("use-llm").checked }),
    });
    poll(accepted.request_id);
  } catch (error) {
    finishWithError(error.message);
  }
}

function startRunView(question) {
  current = null;
  $("welcome").hidden = true;
  $("run").hidden = false;
  $("run-question").textContent = question;
  $("progress").hidden = false;
  $("error").hidden = true;
  $("answer").hidden = true;
  $("tabs").hidden = true;
  for (const id of ["tab-findings", "tab-trace", "tab-tools"]) clear($(id));
  $("ask-button").disabled = true;
  $("ask-button").querySelector(".button-label").textContent = "Working";
  renderStepper([]);
  const started = Date.now();
  clearInterval(clockTimer);
  clockTimer = setInterval(() => { $("elapsed").textContent = `${Math.round((Date.now() - started) / 1000)} s`; }, 500);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function poll(requestId) {
  const tick = async () => {
    try {
      const job = await api(`/v1/requests/${encodeURIComponent(requestId)}`);
      renderStepper(job.trace);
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
      if (job.status === "error") return finishWithError(job.error || "The run failed.");
      finish(job);
      if (job.status !== "done") watchApproval(requestId);
    } catch (error) {
      pollTimer = null;
      finishWithError(error.message);
    }
  };
  pollTimer = setTimeout(tick, 300);
}

function stopWorking() {
  clearInterval(clockTimer);
  $("progress").hidden = true;
  $("ask-button").disabled = false;
  $("ask-button").querySelector(".button-label").textContent = "Ask";
}

function finishWithError(message) {
  stopWorking();
  const box = $("error");
  box.hidden = false;
  box.textContent = `Something went wrong: ${message}`;
}

function finish(job) {
  stopWorking();
  currentJob = job.request_id;
  current = job.result;
  current.elapsed = job.elapsed_seconds;
  $("run-question").textContent = job.question;
  addHistory(job.question, current.response, current);
  renderRun(current);
  const params = new URLSearchParams(window.location.search);
  if (["trace", "tools"].includes(params.get("tab"))) setTab(params.get("tab"));
  if (params.get("evidence")) openEvidence(params.get("evidence"));
}

/* ---------- live progress ---------- */

function renderStepper(trace) {
  const list = clear($("stepper"));
  const seen = new Set(trace.map((entry) => entry.node));
  const last = trace.length ? trace[trace.length - 1].node : null;
  if (seen.has("respond_early")) seen.add("respond");
  const activeIndex = nextStageIndex(last, seen);
  STAGES.forEach((stage, index) => {
    let state = "";
    if (seen.has(stage.key) && index !== activeIndex) state = "done";
    if (index === activeIndex) state = "active";
    list.append(el("li", { className: state, text: stage.label }));
  });
  const calls = trace.filter((entry) => entry.node === "execute" && entry.tool).length;
  const text = last ? STAGE_TEXT[nextNode(last)] || STAGE_TEXT[last] : "Starting…";
  $("progress-sub").textContent = calls ? `${text} ${calls} tool call${calls === 1 ? "" : "s"} so far.` : text;
}

function nextNode(last) {
  const order = { interpret: "retrieve", retrieve: "plan", plan: "execute", execute: "reflect", reflect: "execute", draft: "verify", verify: "respond" };
  return order[last] || last;
}

function nextStageIndex(last, seen) {
  if (!last) return 0;
  if (seen.has("respond")) return -1;
  const target = nextNode(last);
  return STAGES.findIndex((stage) => stage.key === target);
}

/* ---------- the finished answer ---------- */

function renderRun(run) {
  const response = run.response;
  $("answer").hidden = false;
  $("tabs").hidden = false;
  renderBadges(response);
  $("summary").textContent = response.summary;

  const clarify = $("clarify");
  clarify.hidden = !response.clarifying_question;
  clarify.textContent = response.clarifying_question || "";

  const assumptions = clear($("assumptions"));
  assumptions.hidden = !response.assumptions.length;
  if (response.assumptions.length) {
    assumptions.append(el("strong", { text: "Assumptions" }));
    assumptions.append(el("ul", {}, response.assumptions.map((item) => el("li", { text: item }))));
  }

  renderActions(response);
  renderStats(response, run);
  renderFindings(response, run);
  renderTrace(run.trace, run);
  renderTools(run.tool_calls);
  setTab("findings");
}

function renderBadges(response) {
  const badges = clear($("badges"));
  const status = {
    answered: ["Answered", "badge-good"],
    needs_clarification: ["Needs clarification", "badge-info"],
    no_data: ["No data", "badge-warn"],
    not_supported: ["Not supported yet", "badge-warn"],
  }[response.status] || [response.status, ""];
  badges.append(el("span", { className: `badge ${status[1]}`, text: status[0] }));
  badges.append(el("span", { className: "badge", text: response.intent.replace("_", " ") }));
  badges.append(el("span", {
    className: `badge ${response.mode === "llm" ? "badge-accent" : ""}`,
    text: response.mode === "llm" ? "Real LLM" : "Fixed plan, no LLM",
  }));
  if (response.status === "answered") {
    const grounded = response.groundedness_score === 1;
    badges.append(el("span", {
      className: `badge ${grounded ? "badge-good" : "badge-bad"}`,
      text: grounded ? "All numbers verified" : `${Math.round(response.groundedness_score * 100)}% verified`,
    }));
  }
  if (response.needs_human_review) badges.append(el("span", { className: "badge badge-bad", text: "Needs human review" }));
}

function renderStats(response, run) {
  const stats = clear($("stats"));
  const items = [
    ["Time", `${run.elapsed ?? "—"} s`],
    ["Tool calls", run.tool_calls.length],
    ["LLM calls", response.usage.llm_calls],
    ["Tokens", numberFormat.format(response.usage.prompt_tokens + response.usage.completion_tokens)],
    ["Understanding", `${Math.round(response.confidence * 100)}%`],
    ["Stopped because", response.stop_reason.replaceAll("_", " ") || "—"],
  ];
  for (const [label, value] of items) stats.append(el("div", {}, [el("dt", { text: label }), el("dd", { text: value })]));
}

function findingKind(claim) {
  if (/^(stockout|campaign end|lost customer|returns spike)/i.test(claim)) return "finding-cause";
  if (/^no cause found/i.test(claim)) return "finding-gap";
  return "";
}

function evidenceChip(id, run) {
  const call = run.tool_calls.find((item) => item.evidence_id === id);
  const label = call ? `${TOOL_ICONS[call.tool] || "•"} ${id}` : `❡ ${id}`;
  return el("button", { className: "chip", type: "button", text: label, title: "Show the evidence", onClick: () => openEvidence(id) });
}

function renderFindings(response, run) {
  const panel = clear($("tab-findings"));
  if (!response.findings.length) {
    panel.append(el("p", { className: "empty-note", text: "No findings. The summary above explains why." }));
  }
  response.findings.forEach((finding, index) => {
    panel.append(el("div", { className: `finding ${findingKind(finding.claim)}` }, [
      el("div", { className: "finding-number", text: index + 1 }),
      el("div", {}, [
        el("p", { text: finding.claim }),
        el("div", { className: "chips" }, finding.evidence.map((id) => evidenceChip(id, run))),
      ]),
    ]));
  });
  if (response.citations.length) {
    panel.append(el("p", { className: "section-label", text: "Knowledge used" }));
    panel.append(el("div", { className: "chips" }, response.citations.map((id) => evidenceChip(id, run))));
  }
  $("tabs").querySelector('[data-tab="findings"]').replaceChildren(
    document.createTextNode("Findings"), el("span", { className: "tab-count", text: response.findings.length }),
  );
}

/* ---------- trace ---------- */

// A step counts as LLM only if this run used the LLM and the step did not fall back to rules or a template.
let runUsedLlm = false;
const FALLBACK_TEXT = /^(Fixed plan|LLM unavailable)/;

function traceEntry(entry) {
  const node = entry.node;
  const fellBack = entry.template || FALLBACK_TEXT.test(entry.assessment || "") || FALLBACK_TEXT.test(entry.note || "");
  const who = runUsedLlm && LLM_NODES.has(node) && !fellBack ? "llm" : "code";
  const failed = (node === "execute" && entry.ok === false) || (node === "verify" && entry.passed === false);
  const body = el("div", { className: "trace-body" });
  const head = el("div", { className: "trace-head" });
  const parts = describe(entry);
  head.append(el("span", { className: "trace-title", text: parts.title }));
  head.append(el("span", { className: `who who-${who}`, text: who === "llm" ? "LLM" : "Code" }));
  if (parts.meta) head.append(el("span", { className: "trace-meta", text: parts.meta }));
  body.append(head);
  if (parts.text) body.append(el("p", { className: "trace-text", text: parts.text }));
  if (parts.steps && parts.steps.length) {
    body.append(el("ul", { className: "trace-steps" }, parts.steps.map((step) =>
      el("li", {}, [el("code", { text: step.tool }), document.createTextNode(step.why ? ` — ${step.why}` : "")]))));
  }
  if (entry.uses_values_from && entry.uses_values_from.length) {
    body.append(el("div", { className: "depends" }, [
      document.createTextNode("Built on earlier results:"),
      ...entry.uses_values_from.map((id) => el("button", { className: "chip", type: "button", text: id, onClick: () => openEvidence(id) })),
    ]));
  }
  if (node === "execute" && entry.evidence_id) {
    body.append(el("div", { className: "chips" }, [el("button", {
      className: "chip", type: "button", text: `${TOOL_ICONS[entry.tool] || "•"} ${entry.evidence_id}`, onClick: () => openEvidence(entry.evidence_id),
    })]));
  }
  const icon = node === "execute" ? (TOOL_ICONS[entry.tool] || "•") : (failed ? "!" : who === "llm" ? "✦" : "●");
  return el("li", { className: `trace-item trace-${failed ? "fail" : who}` }, [el("div", { className: "trace-dot", text: icon }), body]);
}

function describe(entry) {
  switch (entry.node) {
    case "interpret": {
      const entities = entry.entities || {};
      const facts = [entities.metric, (entities.states || []).join(", "), entities.target, entities.baseline && `vs ${entities.baseline}`]
        .filter(Boolean).join(" · ");
      return {
        title: `Understood: ${String(entry.intent).replace("_", " ")}`,
        meta: `confidence ${Math.round(entry.confidence * 100)}%`,
        text: [facts, entry.note].filter(Boolean).join("\n"),
      };
    }
    case "retrieve":
      return { title: "Looked up knowledge", text: (entry.citations || []).join(", ") || "No documents found." };
    case "plan":
      return { title: "Planned the analysis", text: entry.assessment, steps: entry.steps };
    case "execute":
      if (entry.skipped_repeats) return { title: `Skipped ${entry.skipped_repeats} repeated step(s)`, text: "An identical call already ran." };
      return {
        title: `Ran ${entry.tool}`,
        meta: `${entry.duration_ms} ms`,
        text: entry.ok ? entry.why : `Failed: ${entry.error?.code} — ${entry.error?.message}`,
      };
    case "reflect":
      if (entry.stop) return { title: "Stopped", text: `Limit reached: ${entry.stop.replaceAll("_", " ")}.` };
      return {
        title: entry.steps && entry.steps.length ? "Reflected and chose next steps" : "Reflected: enough evidence",
        text: entry.assessment, steps: entry.steps,
      };
    case "draft":
      return {
        title: entry.template ? "Wrote the answer from a template" : `Drafted the answer${entry.attempt > 1 ? " again" : ""}`,
        meta: entry.attempt ? `attempt ${entry.attempt}` : "",
        text: entry.note || (entry.findings !== undefined ? `${entry.findings} findings` : entry.status || ""),
      };
    case "verify":
      return {
        title: entry.passed ? "Verified every number and citation" : "Verification found problems",
        meta: `${entry.checked} checks · ${Math.round(entry.groundedness_score * 100)}%`,
        text: (entry.problems || []).map((problem) => `${problem.location}: ${problem.kind} “${problem.text}” not in its evidence`).join("\n"),
      };
    case "respond":
      return { title: "Answer released", text: entry.needs_human_review ? "Flagged for human review." : "" };
    default:
      return { title: entry.node, text: "" };
  }
}

function renderTrace(trace, run) {
  runUsedLlm = run.response.usage.llm_calls > 0;
  const panel = clear($("tab-trace"));
  panel.append(el("ol", { className: "timeline" }, trace.map(traceEntry)));
}

/* ---------- tool calls ---------- */

function renderTools(calls) {
  const panel = clear($("tab-tools"));
  if (!calls.length) panel.append(el("p", { className: "empty-note", text: "No tools were needed." }));
  for (const call of calls) {
    const status = call.ok
      ? el("span", { className: "badge badge-good", text: `${call.duration_ms} ms` })
      : el("span", { className: "badge badge-bad", text: call.error_code || "failed" });
    panel.append(el("div", {
      className: "tool-row", attrs: { role: "button", tabindex: "0" },
      onClick: () => call.evidence_id ? openEvidence(call.evidence_id) : openFailedCall(call),
    }, [
      el("div", {}, [
        el("div", { className: "tool-name", text: `${TOOL_ICONS[call.tool] || "•"} ${call.tool}` }),
        el("div", { className: "tool-why", text: call.why || summariseArgs(call.args) }),
      ]),
      status,
    ]));
  }
  $("tabs").querySelector('[data-tab="tools"]').replaceChildren(
    document.createTextNode("Tool calls"), el("span", { className: "tab-count", text: calls.length }),
  );
}

function summariseArgs(args) {
  return Object.entries(args || {}).map(([key, value]) => `${key}: ${typeof value === "object" ? JSON.stringify(value) : value}`).join(" · ");
}

/* ---------- evidence drawer ---------- */

function openEvidence(id) {
  if (!current) return;
  if (id.startsWith("glossary:")) return openDocument(id);
  const call = current.tool_calls.find((item) => item.evidence_id === id);
  if (!call) return showDrawer(id, [el("p", { className: "empty-note", text: "This evidence ID does not match any tool call." })]);
  const blocks = [
    el("dl", { className: "kv" }, [
      el("dt", { text: "Tool" }), el("dd", { text: call.tool }),
      el("dt", { text: "Why" }), el("dd", { text: call.why || "—" }),
      el("dt", { text: "Time" }), el("dd", { text: `${call.duration_ms} ms` }),
    ]),
    block("Arguments", el("pre", { className: "code", text: JSON.stringify(call.args, null, 2) })),
    ...resultBlocks(call.tool, call.result),
  ];
  showDrawer(id, blocks);
}

function openFailedCall(call) {
  showDrawer(call.tool, [
    el("p", { className: "callout", text: `This call failed: ${call.error_code}. ${call.error_message || ""}` }),
    block("Arguments", el("pre", { className: "code", text: JSON.stringify(call.args, null, 2) })),
  ]);
}

function openDocument(citation) {
  for (const call of current.tool_calls) {
    if (call.tool !== "lookup_glossary" || !call.result) continue;
    const hit = call.result.hits.find((item) => item.citation === citation);
    if (hit) return showDrawer(citation, [el("h3", { text: hit.title }), el("p", { className: "doc-text", text: hit.text })]);
  }
  showDrawer(citation, [el("p", { className: "empty-note", text: "Document text not available." })]);
}

function block(title, content) {
  return el("section", {}, [el("p", { className: "block-title", text: title }), content]);
}

function table(columns, rows, options = {}) {
  const head = el("tr", {}, columns.map((column) => el("th", { text: column })));
  const body = rows.map((row) => el("tr", {}, row.map((cell, index) => {
    const classes = [];
    if (typeof cell === "number") classes.push("num");
    if (typeof cell === "number" && cell < 0) classes.push("neg");
    if (options.flags && options.flags.includes(columns[index]) && cell === 1) classes.push("flag");
    const shown = options.money && options.money.includes(columns[index]) ? brl(cell) : formatCell(cell);
    return el("td", { className: classes.join(" "), text: shown });
  })));
  return el("div", { className: "table-wrap" }, el("table", {}, [el("thead", {}, head), el("tbody", {}, body)]));
}

const MONEY = ["value", "value_a", "value_b", "change"];
const STAGE_COLUMNS = ["group", "delivered", "late_pct", "late_hand_over_pct", "late_orders_with_late_hand_over_pct", "avg_carrier_leg_days", "avg_promised_days", "avg_distance_km"];

function resultBlocks(tool, result) {
  if (!result) return [];
  const blocks = [];
  if (result.meaning) blocks.push(el("p", { className: "callout", text: result.meaning }));
  const money = result.unit === "brl" ? MONEY : [];
  if (result.grain_note && result.grain === "order_seller") blocks.push(el("p", { className: "callout", text: result.grain_note }));
  if (tool === "compute_metric") {
    blocks.push(block("Result", el("dl", { className: "kv" }, [
      el("dt", { text: `Value (${result.unit})` }), el("dd", { text: money.length ? brl(result.value) : formatCell(result.value) }),
      el("dt", { text: "Orders / delivered" }), el("dd", { text: `${formatCell(result.orders)} / ${formatCell(result.delivered)}` }),
    ])));
    if (result.rows.length) blocks.push(block(`By ${result.group_by}`, table(["group", "value", "orders", "delivered"], result.rows.map((row) => [row.group, row.value, row.orders, row.delivered]), { money })));
  } else if (tool === "compare_periods") {
    const columns = ["group", "value_a", "value_b", "change", "pct_change"];
    blocks.push(block(`Total (${result.period_a.start} → ${result.period_b.start})`, table(columns, [columns.map((key) => result.total[key])], { money })));
    if (result.rows.length) blocks.push(block(`By ${result.group_by}`, table(columns, result.rows.map((row) => columns.map((key) => row[key])), { money })));
  } else if (tool === "explain_rate_change") {
    const keys = ["value_a", "value_b", "change", "mix_effect", "rate_effect"];
    blocks.push(block(`Total (${result.change_unit})`, table(keys, [keys.map((key) => result.total[key])])));
    blocks.push(el("p", { className: "trace-text", text: result.explanation }));
    const columns = ["group", "share_a", "share_b", "rate_a", "rate_b", "mix_effect", "rate_effect", "contribution"];
    blocks.push(block(`By ${result.dimension}`, table(columns, result.contributions.map((row) => columns.map((key) => row[key])))));
  } else if (tool === "check_delivery_stage") {
    blocks.push(el("p", { className: "trace-text", text: result.population }));
    blocks.push(block("Total", table(STAGE_COLUMNS, [STAGE_COLUMNS.map((key) => result.total[key])])));
    if (result.rows.length) blocks.push(block(`By ${result.group_by}`, table(STAGE_COLUMNS, result.rows.map((row) => STAGE_COLUMNS.map((key) => row[key])))));
  } else if (tool === "lookup_glossary") {
    for (const hit of result.hits) blocks.push(block(hit.citation, el("p", { className: "doc-text", text: hit.text })));
  } else if (tool === "calc") {
    blocks.push(block("Result", el("pre", { className: "code", text: `${result.expression} = ${result.value}` })));
  } else if (tool === "get_schema") {
    for (const item of result.tables) blocks.push(block(item.name, table(["column", "PII", "readable"], item.columns.map((column) => [column.name, column.is_pii, column.readable]))));
  } else if (Array.isArray(result.columns)) {
    blocks.push(block(`Rows (${result.row_count})`, table(result.columns, result.rows)));
  }
  const sql = result.sql || result.query_executed;
  if (sql) {
    blocks.push(el("details", {}, [el("summary", { text: "SQL that ran" }), el("pre", { className: "code", text: sql.trim() })]));
  }
  return blocks;
}

function showDrawer(title, blocks) {
  $("drawer-title").textContent = title;
  clear($("drawer-body")).append(...blocks);
  $("drawer").hidden = false;
  $("scrim").hidden = false;
  $("drawer-close").focus();
}

function closeDrawer() {
  $("drawer").hidden = true;
  $("scrim").hidden = true;
}

/* ---------- tabs and history ---------- */

function setTab(name) {
  for (const button of $("tabs").querySelectorAll(".tab")) {
    const active = button.dataset.tab === name;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  }
  for (const panel of ["findings", "trace", "tools"]) $(`tab-${panel}`).hidden = panel !== name;
}

function addHistory(question, response, run) {
  history.unshift({ question, status: response.status, run });
  const list = clear($("history"));
  for (const item of history.slice(0, 12)) {
    list.append(el("li", {}, el("button", {
      type: "button",
      onClick: () => { current = item.run; $("welcome").hidden = true; $("run").hidden = false; $("run-question").textContent = item.question; $("progress").hidden = true; $("error").hidden = true; renderRun(item.run); },
    }, [document.createTextNode(item.question), el("span", { className: "history-status", text: item.status.replaceAll("_", " ") })])));
  }
}

/* ---------- wiring ---------- */

document.addEventListener("DOMContentLoaded", () => {
  const saved = recall("insightpilot-theme");
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  setTheme(saved || (prefersDark ? "dark" : "light"));
  $("theme").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  $("ask-form").addEventListener("submit", submit);
  $("question").addEventListener("input", autosize);
  $("question").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); submit(); }
  });
  $("tabs").addEventListener("click", (event) => {
    const button = event.target.closest(".tab");
    if (button) setTab(button.dataset.tab);
  });
  $("drawer-close").addEventListener("click", closeDrawer);
  $("scrim").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeDrawer(); });
  $("tab-tools").addEventListener("keydown", (event) => {
    if ((event.key === "Enter" || event.key === " ") && event.target.classList.contains("tool-row")) { event.preventDefault(); event.target.click(); }
  });
  // Links such as /?q=Why+did+the+late-delivery+rate+rise+in+Q1+2018%3F&llm=0 ask a question on load, for demos.
  // /?id=r-... reopens a finished run, and &tab=trace or &evidence=<id> opens that view, for sharing results.
  const params = new URLSearchParams(window.location.search);
  loadConfig().then(() => {
    if (params.get("llm") === "0") $("use-llm").checked = false;
    if (params.get("role") && auth.keys) setRole(params.get("role"));
    if (["approvals", "audit"].includes(params.get("view"))) showView(params.get("view"));
    const question = params.get("q");
    const requestId = params.get("id");
    if (requestId) {
      startRunView("Loading…");
      poll(requestId);
    } else if (question) {
      $("question").value = question.slice(0, 500); autosize(); submit();
    }
  });
});

/* ---------- M5: roles, actions, approvals and audit ---------- */

function sessionKey() {
  try { return sessionStorage.getItem("insightpilot-key"); } catch (_) { return null; }
}

function forgetKey() {
  try { sessionStorage.removeItem("insightpilot-key"); } catch (_) { /* blocked */ }
}

async function login(key) {
  const response = await fetch("/v1/login", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }),
  });
  if (!response.ok) return null;
  return (await response.json()).role;
}

async function confirmRole(key) {
  const role = await login(key).catch(() => null);
  if (role) { setRole(role); return; }
  forgetKey();
  await askForKey("Your saved API key was not accepted. Enter your InsightPilot API key (analyst or approver):");
}

async function askForKey(message = "Enter your InsightPilot API key (analyst or approver):") {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const typed = window.prompt(attempt ? "That key was not recognised. Try again:" : message);
    if (!typed) return;
    const key = typed.trim();
    const role = await login(key).catch(() => null);
    if (role) {
      try { sessionStorage.setItem("insightpilot-key", key); } catch (_) { /* blocked */ }
      reaskedForKey = false;
      setRole(role);
      return;
    }
  }
  window.alert("That key was not recognised. Reload the page to try again.");
}

function setRole(role) {
  auth.role = role === "approver" ? "approver" : "analyst";
  store("insightpilot-role", auth.role);
  for (const button of document.querySelectorAll(".seg")) button.classList.toggle("active", button.dataset.role === auth.role);
  if (current) renderActions(current.response);
  refreshPendingCount();
  const active = document.querySelector(".view-link.active");
  if (active && active.dataset.view !== "ask") showView(active.dataset.view);
}

let approvalTimer = null;
function watchApproval(requestId) {
  clearTimeout(approvalTimer);
  approvalTimer = setTimeout(async () => {
    if (currentJob !== requestId) return;
    try {
      const job = await api(`/v1/requests/${encodeURIComponent(requestId)}`);
      if (job.result) {
        current = { ...job.result, elapsed: job.elapsed_seconds };
        renderActions(current.response);
        if (job.status === "done") { renderRun(current); refreshPendingCount(); return; }
      }
      if (job.status !== "error") watchApproval(requestId);
    } catch (_) { watchApproval(requestId); }
  }, 2500);
}

const ACTION_TEXT = {
  pending_approval: ["Waiting for approval", "pending"],
  sent: ["Email sent", "sent"],
  rejected: ["Rejected by the approver", "rejected"],
  failed: ["Not sent", "failed"],
  not_available: ["Not sent", "failed"],
  not_sent: ["Not sent", "failed"],
};

function renderActions(response) {
  const box = clear($("actions"));
  for (const action of response.actions || []) {
    const [title, kind] = ACTION_TEXT[action.status] || [action.status, ""];
    const card = el("div", { className: `action-card ${kind}` }, [
      el("div", { className: "action-title", text: `✉ send_report_email · ${title}` }),
      el("p", { className: "action-detail", text: action.detail || "" }),
    ]);
    if (action.status === "pending_approval" && action.approval_id) card.append(approvalControls(action.approval_id, true));
    box.append(card);
  }
}

function approvalControls(approvalId, compact) {
  const row = el("div", { className: "action-buttons" });
  if (auth.role !== "approver") {
    row.append(el("span", { className: "approval-meta", text: "Switch to Approver to decide. Analysts cannot approve." }));
    return row;
  }
  const reason = el("input", { className: "input", attrs: { placeholder: "Reason (optional)", maxlength: "500" } });
  const recipients = el("input", { className: "input", attrs: { placeholder: "New recipients, comma separated" } });
  recipients.hidden = true;
  const send = (body) => decideApproval(approvalId, body, row);
  row.append(
    el("button", { className: "button button-good", type: "button", text: "Approve and send", onClick: () => send({ action: "approve", reason: reason.value || null }) }),
    el("button", {
      className: "button", type: "button", text: "Edit recipients",
      onClick: async () => {
        if (recipients.hidden) { recipients.hidden = false; recipients.focus(); return; }
        const approval = (await api("/v1/approvals")).find((item) => item.approval_id === approvalId);
        const to = recipients.value.split(",").map((item) => item.trim()).filter(Boolean);
        send({ action: "edit", args: { ...approval.proposed_args, to }, reason: reason.value || null });
      },
    }),
    el("button", { className: "button button-bad", type: "button", text: "Reject", onClick: () => send({ action: "reject", reason: reason.value || null }) }),
    recipients,
    reason,
  );
  return row;
}

async function decideApproval(approvalId, body, row) {
  for (const button of row.querySelectorAll("button")) button.disabled = true;
  try {
    const decided = await api(`/v1/approvals/${encodeURIComponent(approvalId)}`, { method: "POST", body: JSON.stringify(body) });
    row.replaceChildren(el("span", { className: "approval-meta", text: `Recorded: ${decided.status}${decided.edited ? " (edited)" : ""}. The agent is resuming…` }));
    if (currentJob === decided.request_id) watchApproval(decided.request_id);
    setTimeout(() => { refreshPendingCount(); if (!$("view-approvals").hidden) loadApprovals(); }, 1500);
  } catch (error) {
    row.replaceChildren(el("span", { className: "policy", text: error.message }));
  }
}

async function refreshPendingCount() {
  try {
    const pending = await api("/v1/approvals?status=pending");
    const badge = $("pending-count");
    badge.hidden = pending.length === 0;
    badge.textContent = pending.length;
  } catch (_) { /* not signed in yet */ }
}

function showView(name) {
  for (const link of document.querySelectorAll(".view-link")) link.classList.toggle("active", link.dataset.view === name);
  $("view-ask").hidden = name !== "ask";
  $("view-approvals").hidden = name !== "approvals";
  $("view-audit").hidden = name !== "audit";
  if (name === "approvals") loadApprovals();
  if (name === "audit") loadAudit();
}

async function loadApprovals() {
  const list = clear($("approval-list"));
  try {
    const approvals = await api("/v1/approvals");
    if (!approvals.length) list.append(el("p", { className: "notice", text: "No approvals yet. Ask the agent to email a report to see one here." }));
    for (const approval of approvals) list.append(approvalCard(approval));
    const box = clear($("outbox"));
    const emails = await (await fetch("/mock/email/outbox")).json();
    if (!emails.length) box.append(el("p", { className: "notice", text: "No emails sent yet." }));
    for (const email of emails) {
      box.append(el("div", { className: "approval" }, [
        el("div", { className: "approval-head" }, [
          el("strong", { text: email.subject }),
          el("span", { className: "approval-meta", text: `${email.message_id} · ${email.sent_at}` }),
        ]),
        el("p", { className: "action-detail", text: `To ${email.to.join(", ")} · idempotency key ${email.idempotency_key}` }),
      ]));
    }
  } catch (error) {
    list.append(el("p", { className: "policy", text: error.message }));
  }
}

function approvalCard(approval) {
  const args = approval.final_args || approval.proposed_args;
  const statusBadge = { pending: "badge-warn", approved: "badge-good", rejected: "badge-bad" }[approval.status] || "";
  const card = el("article", { className: "approval" }, [
    el("div", { className: "approval-head" }, [
      el("div", {}, [
        el("strong", { text: `${approval.tool} · ${approval.approval_id}` }),
        el("div", { className: "approval-meta", text: `Request ${approval.request_id} · asked by ${approval.requested_by} · ${approval.created_at}` }),
      ]),
      el("span", { className: `badge ${statusBadge}`, text: approval.status + (approval.edited ? " (edited)" : "") }),
    ]),
    el("div", { className: "email-preview" }, [
      el("dl", {}, [el("dt", { text: "To" }), el("dd", { text: args.to.join(", ") }), el("dt", { text: "Subject" }), el("dd", { text: args.subject })]),
      el("pre", { className: "email-body", text: args.body }),
    ]),
  ]);
  for (const problem of approval.policy || []) card.append(el("div", { className: "policy", text: `Policy: ${problem}` }));
  if (approval.status === "pending") card.append(approvalControls(approval.approval_id, false));
  if (approval.decided_by) {
    const outcome = approval.execution ? ` · sent as ${approval.execution.message_id}` : "";
    card.append(el("p", { className: "approval-meta", text: `Decided by ${approval.decided_by} at ${approval.decided_at}${approval.reason ? `: “${approval.reason}”` : ""}${outcome}` }));
  }
  return card;
}

async function loadAudit() {
  const box = clear($("audit-list"));
  if (auth.role !== "approver") {
    box.append(el("p", { className: "notice", text: "The audit log is visible to the approver. Switch to Approver to see it." }));
    return;
  }
  try {
    const rows = await api("/v1/audit");
    box.append(table(
      ["at", "actor", "event", "request", "approval", "detail"],
      rows.map((row) => [row.at, row.actor, row.event, row.request_id || "—", row.approval_id || "—", JSON.stringify(row.detail)]),
    ));
  } catch (error) {
    box.append(el("p", { className: "policy", text: error.message }));
  }
}

document.addEventListener("DOMContentLoaded", () => {
  for (const button of document.querySelectorAll(".seg")) {
    button.addEventListener("click", () => {
      if (!auth.keys) {
        if (button.dataset.role !== auth.role) askForKey(`Enter the ${button.dataset.role} key to switch to ${button.dataset.role}:`);
        return;
      }
      setRole(button.dataset.role);
    });
  }
  for (const link of document.querySelectorAll(".view-link")) link.addEventListener("click", () => showView(link.dataset.view));
  setInterval(refreshPendingCount, 15000);
});
