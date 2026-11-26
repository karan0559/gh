"use strict";

const form = document.getElementById("comparison-form");
const button = document.getElementById("compare-button");
const result = document.getElementById("comparison-result");
const statusText = document.getElementById("comparison-status");
const errorText = document.getElementById("comparison-error");
const periods = ["earlier", "later"].map((id) => document.getElementById(id));
const state = document.getElementById("state");
const count = new Intl.NumberFormat("en");
const rate = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function progressBar(label, value, delivered, max) {
  const bar = document.createElement("div");
  bar.className = "trial-bar";
  const name = document.createElement("span");
  name.textContent = label;
  const number = document.createElement("strong");
  number.textContent = value === null ? "—" : `${rate.format(value)}%`;
  const total = document.createElement("small");
  total.textContent = `${count.format(delivered)} delivered orders`;
  bar.append(name, number, total);
  if (value !== null) {
    const track = document.createElement("span");
    track.className = "trial-track";
    track.setAttribute("aria-hidden", "true");
    const fill = document.createElement("span");
    fill.style.width = `${100 * value / max}%`;
    track.append(fill);
    bar.append(track);
  }
  return bar;
}

function showResult(data, labels, region, stateCode) {
  const { value_a: before, value_b: after, change, delivered_a: countBefore, delivered_b: countAfter } = data.total;
  const axisMax = Math.max(5, Math.ceil(Math.max(before ?? 0, after ?? 0) / 5) * 5);
  document.getElementById("result-bars").replaceChildren(
    progressBar(labels[0], before, countBefore, axisMax),
    progressBar(labels[1], after, countAfter, axisMax),
  );
  if (change === null) {
    statusText.textContent = "There aren’t enough delivered orders to compare these two quarters.";
  } else if (Math.abs(change) < 0.005) {
    statusText.textContent = "The displayed rates are the same.";
  } else {
    statusText.textContent = `The rate ${change > 0 ? "rose" : "fell"} by ${rate.format(Math.abs(change))} percentage points.`;
  }
  document.getElementById("result-scope").textContent = region;
  document.getElementById("chart-scale").textContent =
    before === null && after === null ? "" : `Bar scale 0–${axisMax}%`;
  document.getElementById("query-sql").textContent = data.sql;
  document.getElementById("query-parameters").textContent =
    `${labels[0]} parameters: ${data.params_a.join(", ")}. ${labels[1]} parameters: ${data.params_b.join(", ")}.`;
  document.getElementById("query-evidence").open = false;
  const question = `Compare the late-delivery rate in ${labels[0]} and ${labels[1]}${stateCode ? ` for ${stateCode}` : ""}.`;
  document.getElementById("continue-analysis").href = `/?${new URLSearchParams({ dataset: "historical", q: question, llm: "0" })}`;
  result.hidden = false;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (button.disabled) return;
  const [earlier, later] = periods.map((select) => select.value);
  const labels = periods.map((select) => select.selectedOptions[0].textContent);
  const region = state.selectedOptions[0].textContent;
  const stateCode = state.value;
  errorText.hidden = true;
  result.hidden = true;
  if (earlier >= later) {
    statusText.textContent = "Choose two different quarters in chronological order.";
    errorText.textContent = "The later quarter must follow the earlier quarter.";
    errorText.hidden = false;
    periods[1].focus();
    return;
  }

  button.disabled = true;
  button.textContent = "Comparing…";
  statusText.textContent = "Reading the delivery data…";
  const parameters = new URLSearchParams({ earlier, later });
  if (stateCode) parameters.set("state", stateCode);
  try {
    const response = await fetch(`/v1/demo/late-deliveries?${parameters}`);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : "The comparison is temporarily unavailable.");
    }
    showResult(data, labels, region, stateCode);
  } catch (error) {
    statusText.textContent = "The comparison couldn’t run.";
    errorText.textContent = error.message || "Try again in a moment.";
    errorText.hidden = false;
  } finally {
    button.disabled = false;
    button.textContent = "Compare periods";
  }
});
