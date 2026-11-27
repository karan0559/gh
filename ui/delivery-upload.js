"use strict";

(() => {
  const MAX_BYTES = 5_000_000;
  const MAX_ORDERS = 10_000;
  const MAX_DESTINATIONS = 20;
  const required = ["order_id", "promised_date", "delivered_date"];
  const get = (id) => document.getElementById(id);
  const input = get("delivery-file");
  const analyze = get("analyze-upload");
  const sample = get("sample-upload");
  const result = get("upload-result");
  const status = get("upload-status");
  const error = get("upload-error");
  const integer = new Intl.NumberFormat("en");
  const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
  const dateFormat = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

  function csvRecords(text) {
    const records = [];
    let fields = [];
    let field = "";
    let state = "field";

    function finishField() {
      fields.push(field.trim());
      field = "";
      state = "field";
    }

    function finishRecord() {
      finishField();
      if (fields.length > 1 || fields[0]) records.push(fields);
      fields = [];
      if (records.length > MAX_ORDERS + 1) throw new Error("Split the file into CSVs with up to 10,000 orders each.");
    }

    function invalidQuotes() {
      return new Error(`Check the quotation marks in CSV record ${records.length + 1}.`);
    }

    for (let index = 0; index < text.length; index++) {
      const character = text[index];
      if (state === "quoted") {
        if (character !== '"') field += character;
        else if (text[index + 1] === '"') { field += '"'; index++; }
        else state = "closed";
      } else if (character === ",") {
        finishField();
      } else if (character === "\r" || character === "\n") {
        finishRecord();
        if (character === "\r" && text[index + 1] === "\n") index++;
      } else if (character === '"') {
        if (field || state === "closed") throw invalidQuotes();
        state = "quoted";
      } else if (state === "closed") {
        if (character !== " " && character !== "\t") throw invalidQuotes();
      } else {
        field += character;
      }
    }
    if (state === "quoted") throw invalidQuotes();
    finishRecord();
    return records;
  }

  function validDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const date = new Date(`${value}T00:00:00Z`);
    return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
  }

  function analyzeOrders(text) {
    const records = csvRecords(text);
    const headings = (records.shift() || []).map((item) => item.toLowerCase());
    const missing = required.filter((name) => !headings.includes(name));
    if (missing.length) throw new Error(`Add these CSV columns to the first row: ${missing.join(", ")}.`);
    if (new Set(headings).size !== headings.length) throw new Error("Use each column name only once.");
    if (!records.length) throw new Error("Add at least one order below the column names.");

    const [idColumn, promiseColumn, deliveredColumn] = required.map((name) => headings.indexOf(name));
    const destinationColumn = headings.indexOf("destination");
    const ids = new Set();
    const groups = new Map();
    const totals = { orders: records.length, delivered: 0, late: 0, first: records[0][promiseColumn], last: "", groups };

    for (const [index, record] of records.entries()) {
      const label = `CSV record ${index + 2}`;
      if (record.length !== headings.length) throw new Error(`${label} has a different number of columns than the header.`);
      const order = record[idColumn];
      const promised = record[promiseColumn];
      const delivered = record[deliveredColumn];
      if (!order) throw new Error(`${label} needs an order ID.`);
      if (ids.has(order)) throw new Error(`${label} repeats an order ID. Include one row per order.`);
      ids.add(order);
      if (!validDate(promised)) throw new Error(`${label} needs a valid promised date in YYYY-MM-DD form.`);
      if (delivered && !validDate(delivered)) throw new Error(`${label} needs a valid delivery date or a blank cell.`);

      if (promised < totals.first) totals.first = promised;
      if (promised > totals.last) totals.last = promised;
      const recordedDelivery = delivered !== "";
      const late = recordedDelivery && delivered > promised;
      totals.delivered += Number(recordedDelivery);
      totals.late += Number(late);

      if (destinationColumn >= 0) {
        const destination = record[destinationColumn] || "Unspecified";
        if (destination.length > 100) throw new Error(`${label} has a destination longer than 100 characters.`);
        if (!groups.has(destination)) groups.set(destination, { delivered: 0, late: 0 });
        const group = groups.get(destination);
        group.delivered += Number(recordedDelivery);
        group.late += Number(late);
      }
    }
    return totals;
  }

  function formatRate(late, delivered) {
    return delivered ? percent.format(late / delivered) : "—";
  }

  function label(tag, text, className = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = className;
    return node;
  }

  function showResult(totals, source) {
    const metrics = [
      ["Orders", integer.format(totals.orders)],
      ["Delivered", integer.format(totals.delivered)],
      ["Late deliveries", integer.format(totals.late)],
      ["Late rate", formatRate(totals.late, totals.delivered)],
    ];
    get("upload-metrics").replaceChildren(...metrics.map(([name, value]) => {
      const card = document.createElement("div");
      card.append(label("dt", name), label("dd", value));
      return card;
    }));
    const first = dateFormat.format(new Date(`${totals.first}T00:00:00Z`));
    const last = dateFormat.format(new Date(`${totals.last}T00:00:00Z`));
    const range = totals.first === totals.last ? first : `${first} to ${last}`;
    get("upload-result-source").textContent = `${source} · Promised dates ${range}`;
    const missing = totals.orders - totals.delivered;
    get("upload-coverage").textContent = missing === 0
      ? "All orders have a delivery date."
      : `${integer.format(missing)} ${missing === 1 ? "order has" : "orders have"} a blank delivery date. The late rate uses delivered orders only.`;

    const groups = [...totals.groups].sort(([nameA, a], [nameB, b]) => b.delivered - a.delivered || nameA.localeCompare(nameB));
    const shown = groups.slice(0, MAX_DESTINATIONS);
    get("upload-group-rows").replaceChildren(...shown.map(([destination, group]) => {
      const row = document.createElement("tr");
      const heading = label("th", destination);
      heading.scope = "row";
      row.append(heading, label("td", integer.format(group.delivered), "n"), label("td", integer.format(group.late), "n"),
        label("td", formatRate(group.late, group.delivered), "n"));
      return row;
    }));
    get("upload-breakdown").hidden = !groups.length;
    get("upload-group-scope").textContent = shown.length === groups.length
      ? "Sorted by delivered order count."
      : `Showing ${shown.length} of ${integer.format(groups.length)} destinations by delivered order count.`;
    result.hidden = false;
    status.textContent = `Analyzed ${integer.format(totals.orders)} ${totals.orders === 1 ? "order" : "orders"} in this browser.`;
  }

  function clearResult() {
    result.hidden = true;
    status.hidden = true;
    error.hidden = true;
    for (const id of ["upload-metrics", "upload-group-rows", "upload-result-source", "upload-coverage", "upload-group-scope", "upload-error", "upload-status"]) {
      get(id).replaceChildren();
    }
  }

  async function run(readText, source) {
    if (input.disabled) return;
    clearResult();
    status.hidden = false;
    status.textContent = "Reading the CSV…";
    input.disabled = analyze.disabled = sample.disabled = true;
    try {
      showResult(analyzeOrders(await readText()), source);
    } catch (problem) {
      status.hidden = true;
      error.textContent = problem.message;
      error.hidden = false;
    } finally {
      input.disabled = sample.disabled = false;
      analyze.disabled = !input.files.length;
    }
  }

  input.addEventListener("change", () => {
    clearResult();
    analyze.disabled = !input.files.length;
  });
  get("delivery-upload").addEventListener("submit", (event) => {
    event.preventDefault();
    const file = input.files[0];
    if (!file) return;
    run(async () => {
      if (file.size > MAX_BYTES) throw new Error("Choose a CSV of 5 MB or less.");
      try {
        return new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      } catch (_) {
        throw new Error("Save the file as a UTF-8 CSV and try again.");
      }
    }, file.name);
  });
  sample.addEventListener("click", () => {
    if (input.disabled) return;
    input.value = "";
    run(async () => {
      const response = await fetch("/static/delivery-template.csv");
      if (!response.ok) throw new Error("The sample is unavailable. Try the CSV template or your own file.");
      return response.text();
    }, "Sample delivery data");
  });
  get("clear-upload").addEventListener("click", () => {
    input.value = "";
    clearResult();
    analyze.disabled = true;
    input.focus();
  });
})();
