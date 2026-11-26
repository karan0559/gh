"use strict";

const dispatch = (id) => document.getElementById(id);
const form = dispatch("dispatch-form");
const destination = dispatch("destination");
const button = dispatch("dispatch-button");
const result = dispatch("dispatch-result");
const workflow = dispatch("dispatch-run");
const statusText = dispatch("dispatch-status");
const errorText = dispatch("dispatch-error");
const rate = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });

const toolLabels = {
  compare_periods: "Compare delivery rates",
  explain_rate_change: "Check how much each seller contributed",
  check_delivery_stage: "Measure handoff and transit times",
};

function textNode(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function rateCell(month, value, total) {
  const node = document.createElement("div");
  const measurement = document.createElement("dd");
  measurement.append(textNode("span", value === null ? "Unavailable" : `${rate.format(value)}%`), textNode("small", `${total} deliveries`));
  node.append(textNode("dt", month), measurement);
  return node;
}

function appendStep(steps, label, detail) {
  const item = document.createElement("li");
  item.append(textNode("strong", label), textNode("span", detail));
  steps.append(item);
}

function showSteps(trace, calls) {
  const steps = dispatch("dispatch-steps");
  const guidance = calls.filter((call) => call.ok && call.tool === "lookup_glossary")
    .flatMap((call) => call.result.hits.map((hit) => hit.title));
  steps.replaceChildren();
  for (const entry of trace) {
    switch (entry.node) {
      case "interpret":
        appendStep(steps, "Interpret the request", `Investigate a change from ${entry.entities.baseline} to ${entry.entities.target}.`);
        break;
      case "retrieve":
        appendStep(steps, "Retrieve guidance", guidance.length ? `Read ${guidance.join(" and ")}.` : "No matching guide was found.");
        break;
      case "plan":
        appendStep(steps, "Plan the analysis", `Selected ${entry.steps.length} tool calls from the playbook.`);
        break;
      case "execute":
        if (entry.tool) {
          appendStep(steps, toolLabels[entry.tool] || entry.tool, entry.ok ? entry.why : "This tool call failed.");
        }
        break;
      case "reflect":
        if (entry.steps?.length === 0) appendStep(steps, "Review the results", "The planned checks are complete.");
        break;
      case "verify":
        appendStep(steps, "Verify the draft", entry.passed ? "The cited tool results support the checked figures." : "A check failed. The result needs review.");
        break;
    }
  }
}

function showResult({ response, trace, tool_calls: calls }, region) {
  const comparison = calls.find((call) => call.ok && call.tool === "compare_periods")?.result?.total;
  const stages = calls.filter((call) => call.ok && call.tool === "check_delivery_stage");
  const finding = stages.length === 2 && response.findings.find(
    (item) => stages.every((call) => item.evidence.includes(call.evidence_id)),
  );
  dispatch("dispatch-answer").textContent = response.summary;
  const evidence = dispatch("dispatch-evidence");
  evidence.open = false;
  evidence.hidden = stages.length !== 2;
  const metrics = dispatch("dispatch-metrics");
  metrics.hidden = !comparison;
  if (comparison) {
    metrics.replaceChildren(
      rateCell("September late rate", comparison.value_a, comparison.delivered_a),
      rateCell("October late rate", comparison.value_b, comparison.delivered_b),
    );
  }
  if (!evidence.hidden) {
    const september = stages[0].result;
    const october = stages[1].result;
    if (finding && !response.needs_human_review) {
      const lateHandoff = rate.format(october.total.late_orders_with_late_hand_over_pct);
      const transitBefore = rate.format(september.total.avg_carrier_leg_days);
      const transitAfter = rate.format(october.total.avg_carrier_leg_days);
      dispatch("dispatch-answer").textContent = `In October, ${lateHandoff}% of late deliveries also had a late seller handoff. `
        + `Average time in transit was ${transitBefore} days in September and ${transitAfter} days in October.`;
    }
    dispatch("dispatch-stage").textContent = finding?.claim || response.summary;
    dispatch("dispatch-sql").textContent = `${october.sql.trim()}\n\nOctober query parameters: ${october.params.join(", ")}`;
  }
  statusText.textContent = response.needs_human_review ? `${region} · Needs review` : `${region} · Fixed playbook`;
  showSteps(trace, calls);
  result.hidden = false;
  workflow.hidden = false;
}

function updateRequest() {
  const region = destination.selectedOptions[0].textContent;
  const question = `Why did the late-delivery rate change in October 2026 compared with September 2026 for ${region}?`;
  dispatch("dispatch-question").textContent = question;
  dispatch("dispatch-workspace").href = `/?${new URLSearchParams({ dataset: "dispatch", q: question, llm: "0", tab: "trace" })}`;
}

destination.addEventListener("change", () => {
  updateRequest();
  result.hidden = true;
  workflow.hidden = true;
  errorText.hidden = true;
  statusText.textContent = "Run the investigation for the selected destination.";
});
updateRequest();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (button.disabled) return;
  const region = destination.selectedOptions[0].textContent;
  const state = destination.value;
  result.hidden = true;
  workflow.hidden = true;
  errorText.hidden = true;
  destination.disabled = true;
  button.disabled = true;
  button.textContent = "Investigating…";
  statusText.textContent = "Running the delivery playbook…";
  try {
    const response = await fetch(`/v1/demo/dispatch?${new URLSearchParams({ state })}`);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Try again in a moment.");
    showResult(data, region);
  } catch (error) {
    statusText.textContent = "The investigation couldn’t run.";
    errorText.textContent = error.message || "Try again in a moment.";
    errorText.hidden = false;
  } finally {
    destination.disabled = false;
    button.disabled = false;
    button.textContent = "Run investigation";
  }
});
