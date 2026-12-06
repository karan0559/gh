"use strict";

(() => {
  const pane = $("import-workbench");
  const input = $("agent-csv");
  const saved = $("saved-dataset");
  const save = $("save-import");
  const previewButton = $("preview-import");
  const generate = $("generate-import");
  const error = $("import-error");
  const status = $("import-status");
  const confirmDelete = $("dataset-delete-confirm");
  const fields = {
    order_id: "Order ID", promised_date: "Promised delivery", delivered_date: "Actual delivery",
    order_date: "Order date", destination: "Destination", category: "Category", status: "Order status",
  };
  let latest = null;
  let choices = [];
  let running = false;
  let loading = false;

  function reportError(problem) {
    status.textContent = "";
    error.textContent = problem.message || "The dataset operation failed.";
    error.hidden = false;
  }

  function selectDataset() {
    confirmDelete.hidden = true;
    $("delete-dataset").disabled = !saved.value;
    const selected = choices.find((value) => value.dataset_id === saved.value) || null;
    selectImportedDataset(selected);
    const profile = selected?.profile;
    datasetOverview.drawDeliveries($("import-trend"), profile?.monthly || [], profile?.cohort.replaceAll("_", " "));
  }

  async function refresh(preferred = importedDataset?.dataset_id) {
    if (pane.hidden || loading) return;
    $("import-sign-in").hidden = auth.signedIn;
    $("import-controls").hidden = !auth.signedIn;
    if (!auth.signedIn) return;
    loading = true;
    try {
      choices = await api("/v1/datasets");
      saved.replaceChildren(el("option", { text: "Select a saved dataset", attrs: { value: "" } }), ...choices.map(
        (dataset) => el("option", { text: dataset.name, attrs: { value: dataset.dataset_id } }),
      ));
      saved.value = choices.some((dataset) => dataset.dataset_id === preferred) ? preferred : choices[0]?.dataset_id || "";
      selectDataset();
      if (!choices.length) $("new-import").open = true;
    } catch (problem) {
      reportError(problem);
    } finally {
      loading = false;
    }
  }

  function currentMapping() {
    const selects = $("import-mapping").querySelectorAll("select");
    return selects.length ? Object.fromEntries([...selects].map((select) => [select.dataset.field, select.value || null])) : null;
  }

  function resetPreview() {
    latest = null;
    $("import-preview").hidden = true;
    datasetOverview.drawDeliveries($("import-preview-trend"), [], "");
    clear($("import-mapping"));
    clear($("import-quality"));
    save.disabled = true;
    error.hidden = true;
  }

  function displayPreview(preview) {
    const mapping = clear($("import-mapping"));
    for (const [role, title] of Object.entries(fields)) {
      const select = el("select", { className: "input", attrs: { "data-field": role } }, [
        el("option", { text: "Choose a column", attrs: { value: "" } }),
        ...preview.columns.map((column) => el("option", { text: column, attrs: { value: column } })),
      ]);
      select.value = preview.mapping[role] || "";
      select.addEventListener("change", invalidate);
      mapping.append(field(title, select, `import-column-${role}`));
    }

    const quality = clear($("import-quality"));
    if (preview.issues.length) {
      quality.append(alertBox("warning", "Review the CSV", [
        ...(preview.invalid_rows ? [`${count(preview.invalid_rows)} invalid ${preview.invalid_rows === 1 ? "row" : "rows"}${preview.duplicate_orders
          ? `, including ${count(preview.duplicate_orders)} duplicate order ${preview.duplicate_orders === 1 ? "ID" : "IDs"}` : ""}.`] : []),
        ...preview.issues,
      ]));
    }
    $("adjust-import").open = Boolean(preview.issues.length);
    $("detected-import").textContent = preview.issues.length
      ? "Review the fields and validation issues before saving. For sales charts, choose CSV charts · browser only."
      : "Review the detected columns, then save to use the delivery agent.";
    const profile = preview.profile;
    datasetOverview.drawDeliveries($("import-preview-trend"), preview.issues.length ? [] : profile?.monthly || [],
      profile?.cohort.replaceAll("_", " "));
    if (profile) {
      quality.append(el("p", { text: `${count(profile.orders)} usable orders · ${count(profile.delivered)} delivered · ${count(profile.late)} late.` }));
      quality.append(dataTable("Normalized preview", [
        { label: "Analysis date" }, { label: "Promised" }, { label: "Delivered" }, { label: "Destination" }, { label: "Category" },
      ], preview.preview.map((row) => [row.cohort, row.promised, row.delivered || "—", row.destination || "—", row.category || "—"])));
    }
    const columns = el("details", { className: "upload-format" }, [
      el("summary", { text: "Column types and missing values" }),
      dataTable("Column quality", [{ label: "Column" }, { label: "Inferred type" }, { label: "Missing" }],
        preview.columns.map((column) => [column, preview.column_quality[column].type, count(preview.column_quality[column].missing)])),
    ]);
    quality.append(columns);
    $("import-preview").hidden = false;
    save.disabled = !profile || preview.issues.length > 0;
  }

  function invalidate() {
    latest = null;
    save.disabled = true;
    datasetOverview.drawDeliveries($("import-preview-trend"), [], "");
    status.textContent = "Preview the mapping again to validate your changes.";
  }

  async function operation(task) {
    if (running) return;
    running = true;
    const controls = [input, previewButton, generate, save, $("import-date-order"), ...$("import-mapping").querySelectorAll("select")];
    controls.forEach((control) => { control.disabled = true; });
    error.hidden = true;
    try { await task(); } catch (problem) { reportError(problem); }
    finally {
      running = false;
      controls.forEach((control) => { control.disabled = false; });
      save.disabled = !latest || !latest.profile || latest.issues.length > 0;
    }
  }

  async function payload() {
    const file = input.files[0];
    if (!file || file.size > 1000000) throw new Error("Select a UTF-8 CSV of 1 MB or less.");
    let text;
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
    catch (_) { throw new Error("Save the spreadsheet as a UTF-8 CSV and try again."); }
    return JSON.stringify({ csv_text: text, name: $("import-name").value.trim() || "Delivery import",
      date_order: $("import-date-order").value, mapping: currentMapping() });
  }

  document.addEventListener("import-dataset-view", () => refresh());
  $("import-sign-in").addEventListener("click", async () => { await offerAccess(); await refresh(); });
  saved.addEventListener("change", selectDataset);
  input.addEventListener("change", () => {
    resetPreview();
    $("import-date-order").value = "auto";
    status.textContent = "";
    $("import-name").value = (input.files[0]?.name || "").replace(/\.csv$/i, "").slice(0, 80);
    if (input.files.length) previewImport();
  });
  $("import-date-order").addEventListener("change", () => { if (!$("import-preview").hidden) invalidate(); });
  function previewImport() {
    return operation(async () => {
      latest = null;
      status.textContent = "Checking the file and its columns…";
      latest = await api("/v1/datasets/preview", { method: "POST", body: await payload() });
      displayPreview(latest);
      status.textContent = latest.issues.length ? "Review the issues before saving." : "Preview ready.";
    });
  }
  previewButton.addEventListener("click", previewImport);
  save.addEventListener("click", () => operation(async () => {
    const dataset = await api("/v1/datasets", { method: "POST", body: await payload() });
    resetPreview();
    input.value = "";
    $("new-import").open = false;
    await refresh(dataset.dataset_id);
    status.textContent = "Dataset saved. You can now ask the agent a question.";
  }));
  generate.addEventListener("click", () => operation(async () => {
    status.textContent = "Generating and saving fictional delivery records…";
    const dataset = await api("/v1/datasets", { method: "POST", body: JSON.stringify({
      csv_text: datasetOverview.generatePracticeCsv(), name: "Fictional delivery practice",
    }) });
    resetPreview();
    input.value = "";
    $("new-import").open = false;
    await refresh(dataset.dataset_id);
    status.textContent = "Practice dataset created. Use the trend to choose a month to investigate.";
  }));
  $("delete-dataset").addEventListener("click", () => { confirmDelete.hidden = false; });
  $("cancel-dataset-delete").addEventListener("click", () => { confirmDelete.hidden = true; });
  $("confirm-dataset-delete").addEventListener("click", async (event) => {
    const control = event.currentTarget;
    control.disabled = true;
    error.hidden = true;
    try {
      await api(`/v1/datasets/${encodeURIComponent(saved.value)}`, { method: "DELETE" });
      await refresh();
      status.textContent = "Dataset deleted.";
    } catch (problem) {
      reportError(problem);
    } finally {
      control.disabled = false;
    }
  });
})();
