"use strict";

(() => {
  const MAX_BYTES = 5_000_000;
  const MAX_ORDERS = 10_000;
  const MAX_DESTINATIONS = 20;
  const required = ["orderId", "promised", "delivered"];
  const get = (id) => document.getElementById(id);
  const input = get("delivery-file");
  const analyze = get("analyze-upload");
  const sample = get("sample-upload");
  const result = get("upload-result");
  const status = get("upload-status");
  const error = get("upload-error");
  const integer = new Intl.NumberFormat("en");
  const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 2 });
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

  function analyzeCsv(text) {
    const records = csvRecords(text);
    const headings = (records.shift() || []).map(csvInsights.headerKey);
    if (new Set(headings).size !== headings.length) throw new Error("Use each column name only once.");
    if (!records.length) throw new Error("Add at least one data row below the column names.");
    for (const [index, record] of records.entries()) {
      if (record.length !== headings.length) throw new Error(`CSV record ${index + 2} has a different number of columns than the header.`);
    }
    const columns = csvInsights.columns(headings, csvInsights.deliveryHeaders);
    const dateOrder = get("upload-date-order").value;
    if (required.some((name) => columns[name] < 0)) {
      return { type: "sales", totals: csvInsights.analyzeSales(headings, records, dateOrder) };
    }
    return { type: "delivery", totals: analyzeOrders(records, columns, dateOrder) };
  }

  function analyzeOrders(records, { orderId, promised: due, delivered: actual, orderDate, destination: destinationColumn, status: statusColumn }, dateOrder) {
    const readDate = csvInsights.dateReader(records.flatMap((row) => [row[due], row[actual], row[orderDate]]), dateOrder);
    const ids = new Set();
    const groups = new Map();
    const months = new Map();
    const cohort = orderDate >= 0 ? "order date" : "promised date";
    const totals = { orders: records.length, delivered: 0, late: 0, first: "", last: "", groups, months, cohort };

    for (const [index, record] of records.entries()) {
      const label = `CSV record ${index + 2}`;
      const order = record[orderId];
      const promised = readDate(record[due]);
      const delivered = readDate(record[actual]);
      const analysisDate = orderDate >= 0 ? readDate(record[orderDate]) : promised;
      if (!order) throw new Error(`${label} needs an order ID.`);
      if (ids.has(order)) throw new Error(`${label} repeats an order ID. Include one row per order.`);
      ids.add(order);
      if (!promised) throw new Error(`${label} needs a valid promised date.`);
      if (record[actual] && !delivered) throw new Error(`${label} needs a valid delivery date or a blank cell.`);
      if (!analysisDate) throw new Error(`${label} needs a valid order date.`);
      if (analysisDate > promised || (delivered && orderDate >= 0 && analysisDate > delivered)) {
        throw new Error(`${label} has a promised or actual delivery before the order date.`);
      }
      const orderStatus = record[statusColumn]?.toLowerCase();
      if (orderStatus === "delivered" && !delivered) throw new Error(`${label} is marked delivered and needs an actual delivery date.`);
      if (delivered && ["cancelled", "canceled", "unavailable"].includes(orderStatus)) {
        throw new Error(`${label} is cancelled and cannot have a delivery date.`);
      }

      if (!totals.first || analysisDate < totals.first) totals.first = analysisDate;
      if (analysisDate > totals.last) totals.last = analysisDate;
      const recordedDelivery = delivered !== "";
      const late = recordedDelivery && delivered > promised;
      totals.delivered += Number(recordedDelivery);
      totals.late += Number(late);
      const month = analysisDate.slice(0, 7);
      if (!months.has(month)) months.set(month, { month, delivered: 0, late: 0 });
      months.get(month).delivered += Number(recordedDelivery);
      months.get(month).late += Number(late);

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

  function renderMetrics(metrics) {
    get("upload-metrics").replaceChildren(...metrics.map(([name, value]) => {
      const card = document.createElement("div");
      card.append(label("dt", name), label("dd", value));
      return card;
    }));
  }

  function dateRange(first, last) {
    const display = (date) => dateFormat.format(new Date(`${date}T00:00:00Z`));
    return first === last ? display(first) : `${display(first)} to ${display(last)}`;
  }

  function showDeliveries(totals, source) {
    get("upload-result-title").textContent = "Delivery performance";
    renderMetrics([
      ["Orders", integer.format(totals.orders)],
      ["Delivered", integer.format(totals.delivered)],
      ["Late deliveries", integer.format(totals.late)],
      ["Late rate", formatRate(totals.late, totals.delivered)],
    ]);
    get("upload-result-source").textContent = `${source} · By ${totals.cohort} · ${dateRange(totals.first, totals.last)}`;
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
    get("upload-rate-method").hidden = false;
    datasetOverview.drawDeliveries(get("upload-trend"), [...totals.months.values()].sort((a, b) => a.month.localeCompare(b.month)), totals.cohort);
  }

  function showSales(totals, source) {
    get("upload-result-title").textContent = "Sales overview";
    const money = new Intl.NumberFormat("en", totals.currency
      ? { style: "currency", currency: totals.currency } : { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const metrics = [["Sales records", integer.format(totals.orders)]];
    if (totals.has.revenue) metrics.push(["Total revenue", money.format(totals.revenue / 100)]);
    if (totals.has.profit) metrics.push(["Total profit", money.format(totals.profit / 100)]);
    if (totals.has.units) metrics.push(["Units sold", integer.format(totals.units)]);
    renderMetrics(metrics);
    const coverage = ["Delivery lateness needs both promised and actual delivery dates."];
    if (!totals.moneyCompatible) coverage.push("Currency values differ or are blank, so money totals are omitted.");
    if (totals.moneyCompatible && !totals.currency && (totals.has.revenue || totals.has.profit)) coverage.push("Currency is unspecified.");
    if (totals.orders > totals.dated) coverage.push(`${integer.format(totals.orders - totals.dated)} records have no usable order date and are excluded from trends.`);
    for (const [field, skipped] of Object.entries(totals.invalid)) coverage.push(`${integer.format(skipped)} records have missing or invalid ${field} values.`);
    get("upload-coverage").textContent = coverage.join(" ");
    get("upload-result-source").textContent = totals.dated ? `${source} · Order dates ${dateRange(totals.first, totals.last)}` : source;
    get("upload-breakdown").hidden = get("upload-rate-method").hidden = true;
    const trends = [...totals.months].sort(([a], [b]) => a.localeCompare(b));
    const revenue = trends.some(([, entry]) => entry.revenueRows);
    const basis = revenue && !totals.currency ? "By order date, currency unspecified." : "By order date.";
    datasetOverview.render(get("upload-trend"), { title: revenue ? "Monthly revenue" : "Sales records by month",
      note: basis + (trends.length > 24 ? " Latest 24 months with records." : ""),
      series: trends.map(([month, entry]) => [month, revenue ? (entry.revenueRows ? entry.revenue / 100 : null) : entry.orders]),
      format: (value) => revenue ? money.format(value) : integer.format(value) });
  }

  function showResult({ type, totals }, source) {
    result.hidden = false;
    if (type === "delivery") showDeliveries(totals, source);
    else showSales(totals, source);
    status.textContent = `Analyzed ${integer.format(totals.orders)} ${totals.orders === 1 ? "record" : "records"} in this browser.`;
    status.append(" ", el("a", { text: "View results", attrs: { href: "#upload-result" } }));
  }

  function clearResult() {
    result.hidden = true;
    status.hidden = true;
    error.hidden = true;
    datasetOverview.render(get("upload-trend"), { series: [] });
    for (const id of ["upload-metrics", "upload-group-rows", "upload-result-source", "upload-coverage", "upload-group-scope", "upload-error", "upload-status"]) {
      get(id).replaceChildren();
    }
  }

  async function run(readText, source) {
    if (input.disabled) return;
    clearResult();
    status.hidden = false;
    status.textContent = "Reading the CSV…";
    input.disabled = analyze.disabled = sample.disabled = get("generate-upload").disabled = true;
    try {
      showResult(analyzeCsv(await readText()), source);
    } catch (problem) {
      result.hidden = true;
      status.hidden = true;
      if (problem.message.startsWith("Choose the date order")) get("upload-date-choice").hidden = false;
      error.textContent = problem.message;
      error.hidden = false;
    } finally {
      input.disabled = sample.disabled = get("generate-upload").disabled = false;
      analyze.disabled = !input.files.length;
    }
  }

  function analyzeSelection() {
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
  }
  input.addEventListener("change", () => {
    get("upload-date-order").value = "auto";
    get("upload-date-choice").hidden = true;
    clearResult();
    analyze.disabled = !input.files.length;
    analyzeSelection();
  });
  get("delivery-upload").addEventListener("submit", (event) => {
    event.preventDefault();
    analyzeSelection();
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
  get("generate-upload").addEventListener("click", () => {
    input.value = "";
    run(() => datasetOverview.generatePracticeCsv(), "Generated practice data (fictional)");
  });
  get("clear-upload").addEventListener("click", () => {
    input.value = "";
    clearResult();
    analyze.disabled = true;
    input.focus();
  });
})();
