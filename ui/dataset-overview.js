"use strict";

const datasetOverview = (() => {
  const graphs = new Map();
  const monthLabel = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
  const ticks = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
  const monthText = (month) => monthLabel.format(new Date(`${month}-01T00:00:00Z`));
  const monthIndex = (month) => Number(month.slice(0, 4)) * 12 + Number(month.slice(5, 7));
  const rate = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });

  function lateRate(months) {
    return months.map(({ month, late, delivered }) => [month, delivered ? late * 100 / delivered : null]);
  }

  function draw(canvas) {
    const chart = graphs.get(canvas);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!chart || !width || !height) return;
    const { points, percent } = chart;
    const pixelRatio = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = width * pixelRatio;
    canvas.height = height * pixelRatio;
    const ctx = canvas.getContext("2d");
    ctx.scale(pixelRatio, pixelRatio);
    const style = getComputedStyle(canvas);
    const token = (name) => style.getPropertyValue(name).trim();
    const left = 54, right = width - 16, top = 14, bottom = height - 28;
    const numbers = points.map(([, value]) => value).filter(Number.isFinite);
    const low = Math.min(0, ...numbers);
    const high = percent ? Math.max(20, 20 * Math.ceil(Math.max(...numbers) / 20)) : Math.max(1, ...numbers);
    const start = monthIndex(points[0][0]);
    const span = monthIndex(points.at(-1)[0]) - start;
    const x = (month) => span ? left + (monthIndex(month) - start) / span * (right - left) : (left + right) / 2;
    const y = (value) => bottom - (value - low) / (high - low) * (bottom - top);
    ctx.font = `12px ${token("--font")}`;
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    ctx.fillStyle = token("--text-2");
    ctx.strokeStyle = token("--divider");
    for (let step = 0; step <= 4; step++) {
      const value = low + (high - low) * step / 4;
      const at = y(value);
      ctx.beginPath();
      ctx.moveTo(left, at);
      ctx.lineTo(right, at);
      ctx.stroke();
      ctx.fillText(percent ? `${value}%` : ticks.format(value), left - 8, at);
    }
    ctx.textAlign = "center";
    const labels = Math.min(points.length, width < 420 ? 3 : 6);
    let priorLabel = -Infinity;
    for (let index = 0; index < labels; index++) {
      const [month] = points[labels === 1 ? 0 : Math.round(index * (points.length - 1) / (labels - 1))];
      const at = Math.min(width - 28, x(month));
      if (at - priorLabel < 64) continue;
      ctx.fillText(monthText(month), at, bottom + 16);
      priorLabel = at;
    }
    ctx.strokeStyle = ctx.fillStyle = token("--accent");
    ctx.lineWidth = 2.5;
    let previous = null;
    for (const [month, value] of points) {
      if (!Number.isFinite(value)) { previous = null; continue; }
      const at = x(month), level = y(value);
      if (previous && monthIndex(month) === monthIndex(previous[0]) + 1) {
        ctx.beginPath();
        ctx.moveTo(x(previous[0]), y(previous[1]));
        ctx.lineTo(at, level);
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(at, level, 3.5, 0, Math.PI * 2);
      ctx.fill();
      previous = [month, value];
    }
  }

  const resize = new ResizeObserver((entries) => entries.forEach(({ target }) => draw(target)));
  new MutationObserver(() => graphs.forEach((_, canvas) => draw(canvas)))
    .observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  function render(panel, { title, note, series, format, percent = false }) {
    for (const canvas of panel.querySelectorAll("canvas")) { resize.unobserve(canvas); graphs.delete(canvas); }
    panel.replaceChildren();
    const points = series.slice(-24);
    panel.hidden = !points.some(([, value]) => Number.isFinite(value));
    if (panel.hidden) return;
    const caption = el("figcaption", {}, [el("strong", { text: title }), el("p", { className: "muted", text: note })]);
    const canvas = el("canvas", { attrs: { role: "img", "aria-label": `${title}. Exact values are listed below.` } });
    const rows = points.map(([month, value]) => [monthText(month), value === null ? "No data" : format(value)]);
    const details = el("details", { className: "upload-format" }, [el("summary", { text: "View monthly values" }),
      dataTable(title, [{ label: "Month" }, numberColumn(percent ? "Late rate" : "Value")], rows)]);
    panel.append(caption, canvas, details);
    graphs.set(canvas, { points, percent });
    resize.observe(canvas);
    draw(canvas);
  }

  function drawDeliveries(panel, months, cohort) {
    const coverage = months.length >= 24 ? " Latest 24 months with records." : "";
    render(panel, { title: "Monthly late-delivery rate", note: `By ${cohort}. Uses delivered orders.${coverage}`,
      series: lateRate(months), format: (value) => rate.format(value / 100), percent: true });
  }

  function generatePracticeCsv(current = new Date()) {
    const rows = ["Tracking Number,Order Date,Delivery Due,Actual Delivery Date,Region,Product Group,Shipment Status"];
    const destinations = ["Pune", "Delhi", "Hyderabad"];
    const groups = ["Standard", "Priority", "Bulk"];
    const dateAt = (month, day) => {
      return new Date(Date.UTC(current.getUTCFullYear(), current.getUTCMonth() - 6 + month, day)).toISOString().slice(0, 10);
    };
    for (let month = 0; month < 6; month++) {
      for (let index = 0; index < 60; index++) {
        const orderDay = 1 + Math.floor(Math.random() * 20);
        const area = destinations[index % destinations.length];
        const promised = orderDay + 4;
        const lateRate = area === "Pune" && month >= 4 ? 0.32 + (month - 4) * 0.23 : 0.12;
        const isLate = Math.random() < lateRate;
        const delivered = Math.random() > 0.04;
        const deliveredOn = promised + (isLate ? 1 + Math.floor(Math.random() * 4) : -Math.floor(Math.random() * 3));
        rows.push([`PRACTICE-${month * 60 + index + 1}`, dateAt(month, orderDay), dateAt(month, promised),
          delivered ? dateAt(month, deliveredOn) : "", area, groups[Math.floor(index / 3) % groups.length],
          delivered ? "delivered" : "pending"].join(","));
      }
    }
    return rows.join("\n") + "\n";
  }

  return { render, drawDeliveries, generatePracticeCsv };
})();
