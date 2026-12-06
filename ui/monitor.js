"use strict";

(() => {
  const form = $("monitor-form");
  const select = $("monitor-dataset");
  const status = $("monitor-status");
  const error = $("monitor-error");
  const result = $("monitor-result");
  const recipient = $("monitor-recipient");
  let sources = new Map();
  let version = 0;
  const input = (part) => $(`monitor-${part}`);

  function selectPeriod() {
    const { first, last } = sources.get(select.value);
    const lastMonthStart = last.slice(0, 7) + "-01";
    const before = new Date(lastMonthStart);
    before.setUTCDate(0);
    const earlierEnd = before.toISOString().slice(0, 10);
    const earlierStart = earlierEnd.slice(0, 7) + "-01";
    const defaults = earlierEnd >= first
      ? [earlierStart < first ? first : earlierStart, earlierEnd, lastMonthStart, last]
      : ["", "", first, last];
    form.querySelectorAll('input[type="date"]').forEach((control, index) => {
      control.min = first;
      control.max = last;
      control.value = defaults[index];
    });
    $("monitor-window").textContent = `Available dates ${first} to ${last} (inclusive).`;
    result.hidden = true;
    error.hidden = true;
  }

  async function load() {
    const view = ++version;
    const allowed = auth.signedIn && !auth.visitor && !auth.evaluator && auth.role === "analyst";
    $("monitor-access").hidden = allowed;
    form.hidden = result.hidden = error.hidden = true;
    recipient.value = "";
    status.textContent = allowed ? "Loading workspace datasets…" : "";
    if (!allowed) return;
    try {
      const [uploads, inbox] = await Promise.all([api("/v1/datasets"), api("/v1/inbox-config")]);
      if (view !== version) return;
      sources = new Map(Object.entries(config.datasets).filter(([, info]) => info?.data_range).map(([id, info]) =>
        [id, { name: id === "dispatch" ? "Dispatch simulation · fictional" : "Historical Olist orders",
          first: info.data_range.start, last: info.data_range.end }]));
      for (const upload of uploads) {
        const { dataset_id: id, name, profile } = upload;
        sources.set(id, { name: `${name} · uploaded`, first: profile.first, last: profile.last, upload });
      }
      select.replaceChildren(...[...sources].map(([id, source]) => el("option", { text: source.name, attrs: { value: id } })));
      select.value = activeDataset === "uploaded" && importedDataset && sources.has(importedDataset.dataset_id)
        ? importedDataset.dataset_id : sources.has(activeDataset) ? activeDataset : "dispatch";
      recipient.placeholder = inbox.recipient || "ops-leads@marketplace.example";
      $("monitor-recipient-hint").textContent = inbox.recipient
        ? `Use ${inbox.recipient} to queue a report for approval.`
        : "An authorized demo address queues a report for approval after a breach.";
      selectPeriod();
      form.hidden = false;
      status.textContent = "";
    } catch (problem) {
      if (view !== version) return;
      status.textContent = "";
      result.replaceChildren(errorAlert(problem, load));
      result.hidden = false;
    }
  }

  function display(outcome, selected) {
    const { total, period_a: earlier, period_b: later } = outcome.comparison;
    const headings = { no_data: "Insufficient delivery data", within_threshold: "Within threshold",
      exception: "Threshold reached", investigation_queued: "Investigation queued", already_queued: "Investigation already queued" };
    const message = outcome.status === "no_data" ? "Both periods need delivered orders."
      : outcome.request_id ? "An approver must review the report before release."
      : outcome.breached ? "The increase reached the threshold. Add a recipient to queue an investigation."
      : "The increase was below the threshold.";
    const actions = outcome.request_id ? [button("Open investigation", () => {
      const source = sources.get(selected);
      if (source?.upload) selectImportedDataset(source.upload);
      setDataset(source?.upload ? "uploaded" : selected);
      openRun(outcome.request_id);
    })] : [];
    const values = [
      ["Earlier late rate", valueText(total.value_a, "percent")],
      ["Later late rate", valueText(total.value_b, "percent")],
      ["Change (points)", fixed(total.change)],
      ["Threshold (points)", fixed(outcome.threshold_pp)],
    ];
    result.replaceChildren(
      alertBox(outcome.breached ? "warning" : "info", headings[outcome.status], [message], actions),
      el("dl", { className: "upload-metrics" }, values.map(([label, value]) =>
        el("div", {}, [el("dt", { text: label }), el("dd", { text: value })]))),
      el("p", { className: "muted", text: `${periodLabel(earlier)} had ${count(total.delivered_a)} deliveries. ${periodLabel(later)} had ${count(total.delivered_b)}.` }),
    );
    result.hidden = false;
  }

  $("monitor-key").addEventListener("click", () => askForKey("Enter your private InsightPilot analyst key."));
  document.addEventListener("monitor-view", load);
  select.addEventListener("change", selectPeriod);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const view = version;
    const selected = select.value;
    const uploaded = selected.startsWith("ds-");
    const period = (name) => ({ start: input(`${name}-start`).value, end: input(`${name}-end`).value });
    error.hidden = result.hidden = true;
    status.textContent = "Checking delivery rates…";
    [...form.elements].forEach((control) => { control.disabled = true; });
    try {
      const outcome = await api("/v1/monitor/check", { method: "POST", body: JSON.stringify({
        dataset: uploaded ? "uploaded" : selected, dataset_id: uploaded ? selected : null,
        earlier: period("earlier"), later: period("later"), threshold_pp: input("threshold").valueAsNumber,
        recipient: recipient.value.trim() || null,
      }) });
      if (view === version) {
        display(outcome, selected);
        status.textContent = "Check complete.";
      }
    } catch (problem) {
      if (view === version) {
        error.textContent = problem.message;
        error.hidden = false;
        status.textContent = "";
      }
    } finally {
      [...form.elements].forEach((control) => { control.disabled = false; });
    }
  });
})();
