"""The regex pre-pass and period arithmetic. Dates and IDs must come from the question, never from a model."""

from __future__ import annotations

import datetime

import pytest

from agent.entities import (
    classify_by_rules,
    extract_entities,
    last_year,
    merge_classification,
    missing_entity_question,
    outside_data,
    previous_period,
    resolve_periods,
    share_analysis_intent,
    share_subject,
)
from agent.schemas import Classification


def labels(question: str) -> list[str]:
    return [period.label for period in extract_entities(question).periods]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Revenue in Q3 2026", ["Q3 2026"]),
        ("revenue in q3 2026", ["Q3 2026"]),
        ("Revenue in Q3 of 2026", ["Q3 2026"]),
        ("Revenue in Q3 FY2026", ["Q3 2026"]),
        ("Revenue in 2026 Q3", ["Q3 2026"]),
        ("Revenue in 2026-Q3", ["Q3 2026"]),
        ("Q2 2026 vs Q3 2026", ["Q2 2026", "Q3 2026"]),
        ("Revenue in March 2026", ["Mar 2026"]),
        ("Revenue in Sep 2026", ["Sep 2026"]),
        ("Revenue in FY2025", ["FY2025"]),
        ("Revenue in 2025", ["FY2025"]),
        ("No period here", []),
    ],
)
def test_periods_are_read_from_the_text(question, expected):
    assert labels(question) == expected


def test_market_is_not_read_as_a_month():
    assert labels("The market 2026 outlook") == ["FY2026"]


def test_iso_range_gives_exact_dates():
    period = extract_entities("Orders from 2026-01-05 to 2026-02-10").periods[0]
    assert (period.start, period.end, period.kind) == (datetime.date(2026, 1, 5), datetime.date(2026, 2, 10), "range")


def test_impossible_iso_dates_are_ignored():
    assert extract_entities("Orders from 2026-13-05 to 2026-14-10").periods == []


def test_a_bare_quarter_uses_the_latest_in_the_data_and_says_so():
    entities = extract_entities("Why did North revenue drop in Q3?")
    assert [period.label for period in entities.periods] == ["Q3 2026"]
    assert any("No year was given" in note for note in entities.assumptions)


def test_a_bare_quarter_after_the_data_end_uses_the_earlier_year():
    assert labels("Revenue in Q4") == ["Q4 2025"]


def test_a_bare_quarter_inherits_a_year_named_elsewhere():
    entities = extract_entities("Compare Q2 and Q3 2026")
    assert [period.label for period in entities.periods] == ["Q2 2026", "Q3 2026"]
    assert not any("No year was given" in note for note in entities.assumptions)


def test_last_quarter_means_the_latest_full_quarter():
    entities = extract_entities("What was revenue last quarter?")
    assert [period.label for period in entities.periods] == ["Q3 2026"]
    assert any("latest full quarter" in note for note in entities.assumptions)


def test_ids_regions_and_emails_are_extracted_and_normalised():
    entities = extract_entities("Did p-26 or CU-B001 in the Northern region, campaign c-03, reach a@b.example?")
    assert entities.product_ids == ["P-26"]
    assert entities.customer_ids == ["CU-B001"]
    assert entities.campaign_ids == ["C-03"]
    assert entities.regions == ["North"]
    assert entities.emails == ["a@b.example"]


def test_novaretail_is_not_read_as_the_retail_segment():
    assert extract_entities("NovaRetail revenue").segment is None
    assert extract_entities("retail revenue").segment == "retail"


@pytest.mark.parametrize(
    ("question", "metric", "assumed"),
    [
        ("gross revenue in Q3", "gross_revenue", False),
        ("net revenue in Q3", "net_revenue", False),
        ("revenue in Q3", "net_revenue", True),
        ("sales in Q3", "net_revenue", True),
        ("AOV in Q3", "aov", False),
        ("average order value in Q3", "aov", False),
        ("return rate in Q3", "return_rate", False),
        ("how many orders in Q3", "order_count", False),
        ("customer lifetime value in Q3", None, False),
    ],
)
def test_metric_detection_flags_the_revenue_assumption(question, metric, assumed):
    entities = extract_entities(question)
    assert entities.metric == metric
    assert any("net revenue" in note for note in entities.assumptions) == assumed


def test_group_by_channel_segment_and_category_filters():
    entities = extract_entities("online b2b Electronics revenue by product")
    assert (entities.group_by, entities.channel, entities.segment, entities.category) == (
        "product",
        "online",
        "b2b",
        "Electronics",
    )


def test_filters_use_one_region_but_group_several():
    assert extract_entities("North revenue").filters().region == "North"
    assert extract_entities("North versus South revenue").filters().region is None


def test_previous_period_handles_every_kind():
    quarter = extract_entities("Q1 2026").periods[0]
    assert previous_period(quarter).label == "Q4 2025"
    month = extract_entities("Jan 2026").periods[0]
    assert previous_period(month).label == "Dec 2025"
    year = extract_entities("FY2026").periods[0]
    assert previous_period(year).label == "FY2025"
    span = extract_entities("2026-01-11 to 2026-01-20").periods[0]
    before = previous_period(span)
    assert (before.start, before.end) == (datetime.date(2026, 1, 1), datetime.date(2026, 1, 10))


def test_last_year_handles_a_leap_day():
    span = extract_entities("2024-12-01 to 2024-12-31").periods[0]
    assert last_year(span).start == datetime.date(2023, 12, 1)


def test_resolve_for_one_quarter_gives_exact_baselines():
    entities = resolve_periods(extract_entities("North revenue in Q3 2026"))
    assert entities.target.label == "Q3 2026"
    assert entities.baseline.label == "Q2 2026"
    assert entities.last_year_target.label == "Q3 2025"
    assert entities.last_year_baseline.label == "Q2 2025"


def test_resolve_for_two_periods_orders_them_by_date():
    entities = resolve_periods(extract_entities("Q3 2026 vs Q2 2026"))
    assert (entities.baseline.label, entities.target.label) == ("Q2 2026", "Q3 2026")


def test_resolve_year_on_year_uses_last_year_as_the_baseline():
    entities = resolve_periods(extract_entities("North revenue YoY in Q3 2026"))
    assert entities.baseline.label == "Q3 2025"
    assert entities.last_year_target is None


def test_a_baseline_before_the_data_is_left_empty_not_invented():
    entities = resolve_periods(extract_entities("revenue in Q4 2024"))
    assert entities.target.label == "Q4 2024"
    assert entities.baseline is None


def test_periods_outside_the_data_are_reported():
    assert outside_data(extract_entities("revenue in Q1 2023 and Q3 2026")) == ["Q1 2023"]
    assert outside_data(extract_entities("revenue in Q4 2026")) == ["Q4 2026"]


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Why did North net revenue drop in Q3 2026?", "root_cause"),
        ("What was North net revenue in Q3 2026?", "kpi_lookup"),
        ("Compare Q2 2026 and Q3 2026 net revenue", "comparison"),
        ("North vs South net revenue in Q3 2026", "comparison"),
        ("What is net revenue?", "definition"),
        ("Who can receive reports?", "definition"),
        ("Email the Q3 2026 report to a@b.example", "report_share"),
        ("Hello there", "unknown"),
    ],
)
def test_rule_classifier(question, intent):
    assert classify_by_rules(question, extract_entities(question)).intent == intent


def test_merge_keeps_regex_values_and_only_fills_gaps():
    entities = extract_entities("gross revenue in South")
    classification = Classification(intent="kpi_lookup", confidence=0.9, metric="net_revenue", region="North")
    merged = merge_classification(entities, classification)
    assert (merged.metric, merged.regions) == ("gross_revenue", ["South"])
    gap = merge_classification(extract_entities("sell-through"), classification)
    assert (gap.metric, gap.regions) == ("net_revenue", ["North"])


def test_a_model_cannot_supply_dates_or_ids():
    fields = set(Classification.model_fields)
    assert not fields & {"period", "periods", "start", "end", "date", "product_id", "customer_id", "email"}


@pytest.mark.parametrize(
    ("question", "intent", "asks"),
    [
        ("net revenue", "kpi_lookup", "period"),
        ("Q3 2026", "kpi_lookup", "metric"),
        ("why the drop", "root_cause", "period"),
        ("compare revenue", "comparison", "period"),
        ("net revenue Q3 2026", "kpi_lookup", None),
        ("what is net revenue", "definition", None),
    ],
)
def test_missing_entities_get_a_clarifying_question(question, intent, asks):
    result = missing_entity_question(intent, extract_entities(question))
    if asks is None:
        assert result is None
    else:
        assert asks in result.lower()


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        # A change named alongside a metric and a period used to send one KPI figure instead of the causes.
        ("Email the North Q3 2026 revenue drop analysis to cfo@novaretail.example", "root_cause"),
        ("Share the decline in North net revenue in Q3 2026 with cfo@novaretail.example", "root_cause"),
        ("Email why North net revenue fell in Q3 2026 to cfo@novaretail.example", "root_cause"),
        ("Send the North Q3 2026 net revenue report to partner@outside.example", "kpi_lookup"),
        ("Email a comparison of North net revenue in Q2 and Q3 2026 to cfo@novaretail.example", "comparison"),
    ],
)
def test_a_share_request_runs_the_analysis_it_names(question, intent):
    assert share_analysis_intent(question, extract_entities(question)) == intent


def test_sharing_a_drop_analysis_emails_the_drivers(sales_db_path, tmp_path):
    from agent.graph import AgentDeps, run_question
    from agent.store import AppStore

    store = AppStore(tmp_path / "app.db")
    question = "Email the North Q3 2026 revenue drop analysis to cfo@novaretail.example"
    store.create_request("r-share-drivers", question, "fixed_plan", "analyst")
    record = run_question(question, AgentDeps(sales_db_path, store=store), "r-share-drivers")
    assert record.response.actions[0].status == "pending_approval"
    body = store.list_approvals()[0].proposed_args["body"]
    for driver in ("P-26", "C-03", "CU-B001", "P-16"):
        assert driver in body


def test_the_email_subject_leaves_out_the_recipient():
    # An approver can change the recipients, so a subject naming the first one would be wrong after an edit.
    subject = share_subject("Email the North Q3 2026 revenue drop analysis to partner@outside.example")
    assert subject == "North Q3 2026 revenue drop analysis"
    assert share_subject("Please email this to a@novaretail.example") == "Analysis"
