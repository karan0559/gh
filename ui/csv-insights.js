"use strict";

const csvInsights = (() => {
  const deliveryHeaders = {
    orderId: ["order id", "order number", "shipment id", "tracking number", "order reference"],
    promised: ["promised date", "promised delivery date", "estimated delivery date", "delivery due", "eta"],
    delivered: ["delivered date", "delivered at", "actual delivery date", "delivery date", "received date"],
    orderDate: ["order date", "purchase date", "created at", "order created", "purchase timestamp"],
    destination: ["destination", "destination city", "destination region", "region", "city", "state", "market"],
    status: ["status", "order status", "shipment status", "delivery status"],
  };
  const salesHeaders = {
    orderDate: ["order date", "purchase date", "sale date", "sales date", "transaction date", "date"],
    revenue: ["total revenue", "sales revenue", "revenue", "sales amount", "net sales", "gross sales"],
    profit: ["total profit", "net profit", "profit"],
    units: ["units sold", "quantity sold", "sales quantity", "units", "quantity"],
    currency: ["currency", "currency code"],
  };

  function columns(headers, accepted) {
    return Object.fromEntries(Object.entries(accepted).map(([key, names]) => {
      const matches = names.map((name) => headers.indexOf(name)).filter((index) => index >= 0);
      return [key, matches.length === 1 ? matches[0] : -1];
    }));
  }

  function headerKey(text) {
    return text.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  function dateReader(values, choice) {
    const numericDate = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$/;
    let dayFirst = false;
    let monthFirst = false;
    let ambiguous = false;
    for (const value of values) {
      const match = numericDate.exec(value);
      if (!match) continue;
      const first = Number(match[1]);
      const second = Number(match[2]);
      dayFirst ||= first > 12 && second <= 12;
      monthFirst ||= second > 12 && first <= 12;
      ambiguous ||= first <= 12 && second <= 12 && first !== second;
    }
    if (choice === "auto" && dayFirst && monthFirst) {
      throw new Error("The file mixes day-first and month-first dates. Convert the dates to YYYY-MM-DD and try again.");
    }
    if (choice === "auto" && ambiguous && !dayFirst && !monthFirst) {
      throw new Error("Choose the date order for this CSV, then analyze it again.");
    }
    return (value) => {
      let candidate = /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : "";
      const match = numericDate.exec(value);
      if (match) {
        const first = Number(match[1]);
        const second = Number(match[2]);
        const dayBeforeMonth = choice === "day_first" || (choice === "auto" && (first > 12 || (dayFirst && !monthFirst)));
        const pad = (number) => String(number).padStart(2, "0");
        candidate = `${match[3]}-${pad(dayBeforeMonth ? second : first)}-${pad(dayBeforeMonth ? first : second)}`;
      }
      const parsed = new Date(`${candidate}T00:00:00Z`);
      return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === candidate ? candidate : "";
    };
  }

  function number(value, decimals) {
    const plain = value.trim();
    if (!/^-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?$/.test(plain)) return null;
    const amount = Math.round(Number(plain.replaceAll(",", "")) * 10 ** decimals);
    return Number.isSafeInteger(amount) && Math.abs(amount) <= 1e11 ? amount : null;
  }

  function analyzeSales(headings, records, choice) {
    const index = columns(headings, salesHeaders);
    if ([index.orderDate, index.revenue, index.profit, index.units].every((value) => value < 0)) {
      throw new Error("No recognized sales or delivery fields. Try a file with Order Date, Total Revenue, or promised and actual delivery dates.");
    }
    const readDate = dateReader(index.orderDate < 0 ? [] : records.map((row) => row[index.orderDate]), choice);
    const currencies = new Set(index.currency < 0 ? [] : records.map((row) => row[index.currency].toUpperCase()));
    const validCurrency = currencies.size === 1 && /^[A-Z]{3}$/.test([...currencies][0]);
    const moneyCompatible = index.currency < 0 || validCurrency;
    const totals = { orders: records.length, months: new Map(), revenue: 0, profit: 0, units: 0, has: {},
      invalid: {}, first: "", last: "", dated: 0, currency: validCurrency ? [...currencies][0] : null, moneyCompatible };
    for (const row of records) {
      const date = readDate(row[index.orderDate] || "");
      const month = date.slice(0, 7);
      if (date) {
        totals.first = !totals.first || date < totals.first ? date : totals.first;
        totals.last = date > totals.last ? date : totals.last;
        totals.dated++;
        if (!totals.months.has(month)) totals.months.set(month, { orders: 0, revenue: 0, revenueRows: 0 });
        totals.months.get(month).orders++;
      }
      for (const field of ["revenue", "profit", "units"]) {
        if (index[field] < 0 || (field !== "units" && !moneyCompatible)) continue;
        const amount = number(row[index[field]], field === "units" ? 0 : 2);
        if (amount === null || (field === "units" && (!/^\d+(?:,\d{3})*$/.test(row[index[field]]) || amount < 0))) {
          totals.invalid[field] = (totals.invalid[field] || 0) + 1;
          continue;
        }
        totals.has[field] = true;
        totals[field] += amount;
        if (date && field === "revenue") {
          totals.months.get(month).revenue += amount;
          totals.months.get(month).revenueRows++;
        }
      }
    }
    return totals;
  }

  return { deliveryHeaders, columns, headerKey, dateReader, analyzeSales };
})();
