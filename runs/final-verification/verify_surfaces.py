"""Compare predeclared expected rates with raw CSVs and the local application."""

from __future__ import annotations

import csv
import os
import socket
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from api.app import DEMO_KEYS, Settings, create_app
from data.dispatch_scenario import build_dispatch_database

EXPECTED = {"dispatch": {"Oct 2026": "23.13%"}, "uploaded": {"Sep 2026": "25.00%", "Oct 2026": "75.00%"}}
ROOT = Path("runs/final-verification")
EXAMPLE = Path("ui/import-example.csv").resolve()


def rate(path, cohort, promise, delivered, month):
    with path.open(encoding="utf-8-sig", newline="") as source:
        dates = [
            (row[promise][:10], row[delivered][:10])
            for row in csv.DictReader(source)
            if row[cohort].startswith(month) and row[delivered]
        ]
    late = sum(actual > due for due, actual in dates)
    return late, len(dates), f"{late / len(dates):.2%}"


def browser_check(page, base, dataset):
    page.goto(f"{base}/?dataset={dataset}")
    if dataset == "uploaded":
        page.locator("#agent-csv").set_input_files(EXAMPLE)
        page.get_by_role("button", name="Preview mapping").click()
        page.get_by_role("button", name="Save dataset").click()
    page.locator("#question").fill("Compare the late-delivery rate in September 2026 and October 2026.")
    page.get_by_role("button", name="Run analysis").click()
    panel = page.locator("#answer-comparison")
    panel.wait_for()
    for label, value in EXPECTED[dataset].items():
        assert value in page.locator("#summary").inner_text(), (dataset, "chat", value)
        assert value in panel.locator(".comparison-row").filter(has_text=label).inner_text(), (dataset, "chart", value)
    panel.get_by_text("View source query", exact=True).click()
    evidence = panel.locator(".evidence table")
    evidence.wait_for()
    for label, value in EXPECTED[dataset].items():
        index = evidence.locator("th").all_text_contents().index(label)
        values = evidence.locator("tbody tr").first.locator("td").all_text_contents()
        assert values[index].rstrip("%") == value.rstrip("%"), (dataset, "evidence", values)
    with page.expect_download() as download:
        page.get_by_role("button", name="Download report CSV").click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    for label, value in EXPECTED[dataset].items():
        assert any(row[:2] == ["Period result", f"{label}: {value}"] for row in rows), (dataset, "csv")
    page.locator("#question").fill(
        "Email the late-delivery rate comparison for September 2026 and October 2026 to ops@marketplace.example."
    )
    page.get_by_role("button", name="Run analysis").click()
    report = page.locator('#actions .approval[data-status="pending"] .email-body')
    report.wait_for()
    for value in EXPECTED[dataset].values():
        assert value in report.inner_text(), (dataset, "report", value)
    print(dataset, EXPECTED[dataset], "matched chat, chart, evidence, CSV export and approval report", flush=True)


def main():
    run = ROOT / f"surface-{os.getpid()}"
    run.mkdir(exist_ok=True)
    raw = run / "raw-dispatch"
    build_dispatch_database(raw, run / "dispatch.db")
    checks = [
        (
            "dispatch",
            "Oct 2026",
            rate(
                raw / "olist_orders_dataset.csv",
                "order_purchase_timestamp",
                "order_estimated_delivery_date",
                "order_delivered_customer_date",
                "2026-10",
            ),
        ),
        ("uploaded", "Sep 2026", rate(EXAMPLE, "Delivery Due", "Delivery Due", "Actual Delivery Date", "2026-09")),
        ("uploaded", "Oct 2026", rate(EXAMPLE, "Delivery Due", "Delivery Due", "Actual Delivery Date", "2026-10")),
    ]
    for dataset, month, (late, delivered, actual) in checks:
        assert actual == EXPECTED[dataset][month], (dataset, month, actual)
        print(f"Raw {dataset} {month}: {late}/{delivered} = {actual}", flush=True)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    settings = Settings(
        db_path=Path("data/olist.db"),
        app_db=run / "app.db",
        checkpoint_db=run / "checkpoint.db",
        keys=DEMO_KEYS,
        demo_keys=True,
        public_url=base,
    )
    server = uvicorn.Server(uvicorn.Config(create_app(settings, load_env=False), port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 12
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            for dataset in EXPECTED:
                page = browser.new_page()
                page.set_default_timeout(15000)
                browser_check(page, base, dataset)
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)


if __name__ == "__main__":
    main()
