"""Browser smoke test of the web page: ask, watch the steps, read the answer and its evidence, approve, see the audit.

It drives the installed Chrome through Playwright against a real server on the fixture data (no LLM, no network
beyond localhost). It is skipped when Playwright or Chrome is not available, so the rest of the suite never needs a
browser. It also runs axe-core on the answer and the approvals screens and fails on any WCAG A or AA violation.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from api.app import DEMO_KEYS, Settings, create_app

playwright_sync = pytest.importorskip("playwright.sync_api")
uvicorn = pytest.importorskip("uvicorn")

SHARE = "Email the Q1 2018 late-delivery report to cfo@marketplace.example"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture()
def base_url(tmp_path: Path, olist_db_path: Path, request: pytest.FixtureRequest) -> Iterator[str]:
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    settings = Settings(
        db_path=olist_db_path,
        app_db=tmp_path / "app.db",
        checkpoint_db=tmp_path / "checkpoints.db",
        keys=DEMO_KEYS,
        demo_keys=getattr(request, "param", True),
        public_url=url,
    )
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings, provider=None, load_env=False), port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline:
            pytest.fail("the test server did not start")
        time.sleep(0.05)
    yield url
    server.should_exit = True
    thread.join(10)


@pytest.fixture()
def page(base_url: str):
    with playwright_sync.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome")
        except Exception as error:  # noqa: BLE001 - any launch failure means no usable browser here
            pytest.skip(f"Chrome is not available to Playwright: {error}")
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base_url + "/?dataset=historical")
        yield page
        browser.close()
        assert not errors, f"JavaScript errors on the page: {errors}"


def ask(page, question: str) -> None:
    page.fill("#question", question)
    page.click("#ask-button")
    page.wait_for_function("!document.getElementById('ask-button').disabled", timeout=60_000)


def axe_violations(page) -> list[str]:
    axe = pytest.importorskip("axe_playwright_python.sync_playwright")
    result = axe.Axe().run(page, options={"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21aa"]}})
    return [f"{item['id']} ({len(item['nodes'])})" for item in result.response["violations"]]


def test_overview_opens_the_workspace_and_supports_mobile_navigation(page, base_url):
    page.set_viewport_size({"width": 390, "height": 844})
    response = page.goto(base_url + "/overview")
    assert response is not None and response.ok
    assert page.get_by_role("heading", name="Find where deliveries fell behind.").is_visible()
    assert page.locator(".browser-frame img").evaluate(
        "async image => { await image.decode(); return image.currentSrc.endsWith('-mobile.png'); }"
    )

    menu = page.locator("#mobile-menu")
    menu.locator("summary").press("Enter")
    assert menu.evaluate("(detail) => detail.open")
    menu.locator("summary").press("Escape")
    assert not menu.evaluate("(detail) => detail.open")
    menu.locator("summary").click()
    menu.get_by_role("link", name="FAQ").click()
    assert page.url.endswith("#faq")
    assert not menu.evaluate("(detail) => detail.open")
    page.get_by_text("Which dataset does InsightPilot use?", exact=True).click()
    assert page.locator(".faq-list details[open]").count() == 2
    assert axe_violations(page) == []

    page.locator(".hero").get_by_role("link", name="Open workspace").click()
    assert page.get_by_role("heading", name="Delivery analysis").is_visible()


def test_visitors_can_change_a_live_comparison_and_see_its_evidence(page, base_url):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(base_url + "/overview")
    page.get_by_role("link", name="Try a live comparison").click()
    assert page.get_by_role("heading", name="Did more deliveries arrive late?").is_visible()
    page.get_by_role("button", name="Compare periods").click()
    results = page.locator("#comparison-result")
    results.wait_for()
    original = page.locator("#result-bars").inner_text()
    page.get_by_label("Customer state").select_option("RJ")
    page.get_by_role("button", name="Compare periods").click()
    results.wait_for()
    assert "Rio de Janeiro" in results.inner_text()
    assert page.locator("#result-bars").inner_text() != original
    page.get_by_text("See the source query", exact=True).click()
    assert "SELECT" in page.locator("#query-sql").inner_text()
    assert "RJ" in page.locator("#query-parameters").inner_text()
    assert axe_violations(page) == []


def test_dispatch_scenario_shows_verified_results_and_the_actual_workflow(page, base_url):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(base_url + "/overview")
    page.get_by_role("link", name="Investigate a sample incident").click()
    assert page.get_by_role("heading", name="Where did deliveries get stuck?").is_visible()
    run = page.get_by_role("button", name="Run investigation")
    run.click()
    page.get_by_text("23.36%", exact=True).wait_for()
    assert page.get_by_text("Verify the draft", exact=True).is_visible()
    assert "76.83% of late deliveries" in page.locator("#dispatch-answer").inner_text()
    page.get_by_label("Delivery destination").select_option("DL")
    run.click()
    page.get_by_text("36.88%", exact=True).wait_for()
    assert "5.69 days" in page.locator("#dispatch-answer").inner_text()
    page.get_by_text("See the delivery-stage evidence", exact=True).click()
    assert "2026-10-01, 2026-10-31, DL" in page.locator("#dispatch-sql").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    assert axe_violations(page) == []


def test_workspace_defaults_to_dispatch_and_can_prepare_a_report(page, base_url):
    page.goto(base_url + "/")
    page.get_by_text("Bengaluru dispatch simulation", exact=True).wait_for()
    assert page.get_by_label("Choose a dataset").input_value() == "dispatch"
    page.get_by_role("button", name="Why did late deliveries to Pune increase in October 2026?").click()
    page.wait_for_selector("#summary:visible")
    assert "23.36%" in page.locator("#summary").inner_text()
    page.get_by_role("button", name="Prepare report").click()
    page.wait_for_selector("#actions .approval[data-status=pending]")
    assert "[Dispatch simulation]" in page.locator("#actions").inner_text()
    assert axe_violations(page) == []


@pytest.mark.parametrize("base_url", [False], indirect=True)
def test_first_visit_lets_a_visitor_choose_and_remembers_the_demo_role(page):
    page.set_viewport_size({"width": 390, "height": 844})
    welcome = page.locator("#access-dialog")
    welcome.wait_for()
    assert welcome.get_by_role("button", name="Use a workspace key").is_visible()
    assert axe_violations(page) == []
    welcome.get_by_role("button", name="Start as analyst").click()
    welcome.wait_for(state="hidden")
    assert page.is_disabled("#use-llm")
    ask(page, SHARE)
    page.wait_for_selector("#actions .approval[data-status=pending]")
    page.get_by_role("button", name="Approver", exact=True).click()
    page.wait_for_function("document.querySelector('[data-role=approver]').getAttribute('aria-pressed') === 'true'")
    page.reload()
    page.wait_for_function("document.querySelector('[data-role=approver]').getAttribute('aria-pressed') === 'true'")
    assert not welcome.is_visible()
    page.locator('.nav-link[data-view="approvals"]').click()
    page.wait_for_selector("#approval-list .approval[data-status=pending]")
    page.get_by_role("button", name="Exit demo").click()
    welcome.wait_for()
    welcome.get_by_role("button", name="Use a workspace key").click()
    page.locator("#key-dialog").wait_for()
    page.locator("#key-input").fill(DEMO_KEYS["analyst"])
    page.locator("#key-form button[type=submit]").click()
    page.get_by_role("button", name="Switch access").wait_for()


def test_ask_see_steps_and_evidence_then_approve_and_audit(page):
    page.wait_for_selector(".example-group button")
    assert page.is_disabled("#use-llm")  # no LLM configured, so the fixed plan answers
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.locator("#data-range").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
    assert axe_violations(page) == []
    page.set_viewport_size({"width": 1280, "height": 900})

    # Ask; the live step list appears, then the answer with its verification status.
    page.fill("#question", "What was the late-delivery rate in Q1 2018?")
    page.click("#ask-button")
    page.wait_for_selector("#stepper .step")
    page.wait_for_function("!document.getElementById('ask-button').disabled", timeout=60_000)
    assert page.inner_text("#banners .alert-title") == "Evidence checks passed"
    assert "%" in page.inner_text("#summary")

    # Evidence opens inline under the claim, with the result table and the SQL it ran.
    toggle = page.locator("#tab-findings .ev-toggle").first
    toggle.click()
    assert toggle.get_attribute("aria-expanded") == "true"
    evidence = page.locator("#tab-findings .evidence").first
    assert "Late-delivery rate" in evidence.inner_text()  # the value, with its plain-language name
    assert evidence.locator("dl.kv").count() == 2  # the query facts, then the result
    evidence.get_by_text("Query and parameters").click()
    assert "SELECT" in evidence.locator("pre.code").first.inner_text()
    assert "Parameters, in order: 2018-01-01, 2018-03-31" in evidence.inner_text()

    # The Steps tab lists the finished run, including the verifier.
    page.click("#tab-btn-trace")
    assert "Completed evidence checks" in page.inner_text("#tab-trace")
    assert axe_violations(page) == []

    # A period comparison uses the actual tool result and links to the query behind it.
    ask(page, "Compare the late-delivery rate in Q4 2017 and Q1 2018")
    chart = page.locator("#answer-comparison figure")
    assert chart.is_visible()
    assert chart.locator("meter").count() == 2
    assert "Q4 2017" in chart.inner_text() and "Q1 2018" in chart.inner_text()
    page.set_viewport_size({"width": 390, "height": 844})
    chart.locator(".ev-toggle").click()
    assert chart.locator("table").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
    page.set_viewport_size({"width": 1280, "height": 900})

    # A share request waits for approval; the analyst cannot decide.
    ask(page, SHARE)
    page.wait_for_selector("#actions .approval[data-status=pending]")
    assert "Only an approver can decide" in page.inner_text("#actions")

    # The approver approves, confirms, and the card records who decided and the message ID.
    page.click(".segmented button[data-role=approver]")
    page.click(".nav-link[data-view=approvals]")
    card = page.locator("#approval-list .approval[data-status=pending]").first
    card.get_by_role("button", name="Approve and send").click()
    assert "cfo@marketplace.example" in card.locator(".confirm").inner_text()
    card.get_by_role("button", name="Send email").click()
    sent = page.locator("#approval-list .approval[data-status=sent]").first
    deadline = time.monotonic() + 30
    while not sent.count():  # the agent resumes and sends in the background; reload the list as a user would
        assert time.monotonic() < deadline, "the approved email was not sent within 30 s"
        page.wait_for_timeout(1000)
        page.click(".nav-link[data-view=approvals]")
        page.wait_for_selector("#approval-list .approval")
    assert "Approved by approver" in sent.inner_text()
    assert "Message reference m-" in sent.inner_text()
    assert "cfo@marketplace.example" in page.inner_text("#outbox")
    assert axe_violations(page) == []

    # The audit log shows the request, the decision and the send.
    page.click(".nav-link[data-view=audit]")
    page.wait_for_selector("#audit-list table")
    audit = page.inner_text("#audit-list")
    for event in ("Question asked", "Approval requested", "Approved", "Email sent"):
        assert event in audit
