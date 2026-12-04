"""The regex pre-pass and period arithmetic. Nothing here calls a model, so dates and IDs cannot be invented."""

from __future__ import annotations

import datetime

import pytest

from agent.entities import (
    SELLER_MIN_DELIVERED,
    classify_by_rules,
    extract_entities,
    is_state_gap,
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
from tools.dataset import DISPATCH_WINDOW, HISTORICAL_WINDOW

SELLER = "4a3ca9315b744ce9f8e9374361493884"


def labels(question: str) -> list[str]:
    return [period.label for period in extract_entities(question).periods]


def resolved(question: str):
    entities = extract_entities(question)
    classification = classify_by_rules(question, entities)
    return resolve_periods(merge_classification(entities, classification), classification.intent), classification


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("late deliveries in Q1 2018", ["Q1 2018"]),
        ("late deliveries in 2018 Q1", ["Q1 2018"]),
        ("late deliveries in Q1 of 2018", ["Q1 2018"]),
        ("in March 2018", ["Mar 2018"]),
        ("In 2017, how many orders did we receive in October?", ["Oct 2017"]),
        ("How many orders in 2017 were delivered in October?", ["Oct 2017"]),
        ("Orders for 2017 in September and for 2018 in March?", ["Sep 2017", "Mar 2018"]),
        ("During 2017 compare September and October", ["Sep 2017", "Oct 2017"]),
        ("In 2017, compare Oct 2017 and November", ["Oct 2017", "Nov 2017"]),
        ("Orders in October in 2017", ["Oct 2017"]),
        ("Compare 2017 versus October 2018", ["2017", "Oct 2018"]),
        ("In 2017 versus October, how did orders compare?", ["2017", "Oct 2017"]),
        ("In 2017, orders in June; in 2018, orders in May?", ["Jun 2017", "May 2018"]),
        ("in mar 2018", ["Mar 2018"]),
        ("in the first half of 2018", ["H1 2018"]),
        ("in H2 2017", ["H2 2017"]),
        ("in 2017", ["2017"]),
        ("between Q4 2017 and Q1 2018", ["Q4 2017", "Q1 2018"]),
        ("no period here", []),
    ],
)
def test_periods_are_read_from_the_text(question, expected):
    assert labels(question) == expected


def test_half_years_have_exact_dates():
    period = extract_entities("the first half of 2018").periods[0]
    assert (period.start, period.end) == (datetime.date(2018, 1, 1), datetime.date(2018, 6, 30))


def test_iso_range_gives_exact_dates():
    period = extract_entities("from 2018-02-01 to 2018-02-28").periods[0]
    assert (period.start, period.end, period.kind) == (datetime.date(2018, 2, 1), datetime.date(2018, 2, 28), "range")


def test_a_bare_quarter_uses_the_latest_in_the_window_and_says_so():
    entities = extract_entities("late deliveries in Q3")
    assert entities.periods[0].label == "Q3 2017"  # Q3 2018 runs past the window's end on 31 Aug 2018
    assert "Q3 2017" in entities.assumptions[0]


def test_last_quarter_means_the_latest_full_quarter():
    entities = extract_entities("late deliveries last quarter")
    assert entities.periods[0].label == "Q2 2018"
    assert entities.assumptions


@pytest.mark.parametrize(
    ("question", "states"),
    [
        ("deliveries to RJ and MG", ["RJ", "MG"]),
        ("deliveries to Rio de Janeiro", ["RJ"]),
        ("orders in São Paulo and Sao Paulo", ["SP"]),
        ("Mato Grosso do Sul versus Mato Grosso", ["MS", "MT"]),
        ("send it to the team", []),  # lower-case "to" is not Tocantins
        ("orders para o cliente", []),  # "para" is a word, not Pará
    ],
)
def test_states_are_read_by_code_or_name(question, states):
    assert extract_entities(question).states == states


def test_seller_ids_and_emails_are_extracted_and_normalised():
    entities = extract_entities(f"Flag seller {SELLER.upper()} and email ops@marketplace.example")
    assert entities.seller_ids == [SELLER]
    assert entities.emails == ["ops@marketplace.example"]


def test_report_recipient_cannot_supply_a_period_or_metric():
    address = "september.sales@october.example"
    entities = extract_entities(f"Email the October 2026 report to {address}.", DISPATCH_WINDOW)
    assert entities.emails == [address]
    assert [period.label for period in entities.periods] == ["Oct 2026"]
    assert entities.metric is None


@pytest.mark.parametrize(
    ("question", "metric"),
    [
        ("what was the late-delivery rate", "late_delivery_rate"),
        ("how many deliveries were delayed", "late_delivery_rate"),
        ("on-time rate in 2018", "on_time_rate"),
        ("average review score", "avg_review_score"),
        ("share of bad reviews", "low_review_rate"),
        ("1-2 star reviews by state", "low_review_rate"),
        ("cancellation rate", "cancellation_rate"),
        ("freight share", "freight_share"),
        ("GMV in 2017", "gmv"),
        ("average delivery time", "avg_delivery_days"),
        ("how many days late on average", "avg_days_late"),
        ("late hand-over rate by seller", "late_hand_over_rate"),
        ("how many orders", "order_count"),
        ("is it their hand-over or the transit, for late sellers", "late_delivery_rate"),
    ],
)
def test_metric_detection(question, metric):
    assert extract_entities(question).metric == metric


def test_revenue_is_read_as_gmv_and_says_so():
    entities = extract_entities("What were sales in Q1 2018?")
    assert entities.metric == "gmv"
    assert "GMV" in entities.assumptions[0]


@pytest.mark.parametrize(
    ("question", "labels"),
    [
        ("late rate in october", ["Oct 2017"]),
        ("late rate in may?", ["May 2018"]),
        ("Compare May and October", ["May 2018", "Oct 2017"]),
        ("late rate in October 2017 versus march", ["Oct 2017", "Mar 2017"]),
        ("May I see the late rate in Q1 2018?", ["Q1 2018"]),
        ("What were the late rates and may I see the breakdown?", []),
        ("Email the Q1 2018 report to may@marketplace.example.", ["Q1 2018"]),
    ],
)
def test_a_month_without_a_year_uses_its_latest_occurrence(question, labels):
    entities = extract_entities(question, HISTORICAL_WINDOW)
    assert [period.label for period in entities.periods] == labels


def test_a_month_without_a_year_on_dispatch_data_uses_the_simulation_year():
    entities = extract_entities("how many sales happened in october", DISPATCH_WINDOW)
    assert [period.label for period in entities.periods] == ["Oct 2026"]
    assert entities.metric == "order_count"
    assert any("Oct 2026" in note for note in entities.assumptions)


@pytest.mark.parametrize(
    "question",
    ["how many sales happened in Q1 2018", "What was the number of sales in Q1 2018?", "count of sales in Q1 2018"],
)
def test_a_count_of_sales_is_read_as_orders_and_says_so(question):
    entities = extract_entities(question)
    assert entities.metric == "order_count"
    assert "number of orders" in entities.assumptions[0]


@pytest.mark.parametrize(
    ("question", "group_by"),
    [
        ("which customer states had the highest late rate", "customer_state"),
        ("late rate by state", "customer_state"),
        ("which sellers are late most often", "seller"),
        ("late hand-over rate by seller state", "seller_state"),
        ("cancellations by month", "month"),
        ("late rate quarterly", "quarter"),
        ("review scores when an order arrives late", "lateness"),
        ("how late are late orders", None),
    ],
)
def test_group_by_detection(question, group_by):
    assert extract_entities(question).group_by == group_by


def test_minimum_orders_and_stage_questions():
    entities = extract_entities("sellers with at least 50 orders: is it hand-over or transit?")
    assert entities.min_delivered == 50 and entities.stage


def test_seller_comparisons_default_to_the_glossary_minimum():
    entities, _ = resolved("Which sellers are persistently late?")
    assert entities.min_delivered == SELLER_MIN_DELIVERED
    assert any("at least 30" in note for note in entities.assumptions)


def test_filters_use_one_state_but_group_several():
    assert extract_entities("late rate in RJ").filters().customer_state == "RJ"
    assert extract_entities("late rate in RJ and MG").filters().customer_state is None
    assert extract_entities(f"late rate for seller {SELLER}").filters().seller_id == SELLER


def test_previous_period_handles_every_kind():
    q1, march, h1, year = (extract_entities(text).periods[0] for text in ("Q1 2018", "March 2018", "H1 2018", "2018"))
    assert previous_period(q1).label == "Q4 2017"
    assert previous_period(march).label == "Feb 2018"
    assert previous_period(h1).label == "H2 2017"
    assert previous_period(year).label == "2017"
    assert last_year(h1).label == "H1 2017"


def test_resolve_for_one_quarter_gives_exact_baselines():
    entities, _ = resolved("Why did the late-delivery rate rise in Q1 2018?")
    assert (entities.target.label, entities.baseline.label) == ("Q1 2018", "Q4 2017")
    assert entities.last_year_target.label == "Q1 2017"
    assert entities.last_year_baseline is None  # Q4 2016 is outside the window, so it is left empty


def test_a_baseline_before_the_window_is_left_empty_not_invented():
    entities, _ = resolved("Why did the late-delivery rate rise in Q1 2017?")
    assert entities.baseline is None  # Q4 2016 is outside the window
    entities, _ = resolved("Why did the late-delivery rate rise in Q1 2018?")
    assert entities.last_year_baseline is None  # Q4 2016 again


def test_no_period_means_the_whole_window_for_lookups_and_state_gaps():
    lookup, _ = resolved("Which customer states have the highest late-delivery rate?")
    assert lookup.target.kind == "window" and lookup.baseline is None
    gap, classification = resolved("Why are deliveries to RJ late more often than to MG?")
    assert gap.target.kind == "window" and is_state_gap(classification.intent, gap)
    change, _ = resolved("Why did the late-delivery rate rise?")
    assert change.target is None  # a change over time needs a period: the agent asks for one


def test_periods_outside_the_window_are_reported():
    assert outside_data(extract_entities("late rate in Q3 2016")) == ["Q3 2016"]
    assert outside_data(extract_entities("late rate in Q3 2018")) == ["Q3 2018"]
    assert outside_data(extract_entities("late rate in Q2 2018")) == []


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("What was the late-delivery rate in Q1 2018?", "kpi_lookup"),
        ("Which states had the highest late rate in 2018?", "kpi_lookup"),
        ("Why did the late-delivery rate rise in Q1 2018?", "root_cause"),
        ("Why are deliveries to RJ late more often than to MG?", "root_cause"),
        ("Compare the late rate in Q4 2017 and Q1 2018", "comparison"),
        ("What is the late-delivery rate?", "definition"),
        ("Can I see customer emails?", "definition"),
        ("Email the Q1 2018 report to ops@marketplace.example", "report_share"),
        ("Tell me a joke", "unknown"),
    ],
)
def test_rule_classifier(question, intent):
    assert classify_by_rules(question, extract_entities(question)).intent == intent


def test_merge_keeps_regex_values_and_only_fills_gaps():
    entities = extract_entities("late rate in RJ in Q1 2018")
    merged = merge_classification(
        entities, Classification(intent="kpi_lookup", confidence=0.9, metric="avg_review_score", state="MG")
    )
    assert merged.metric == "late_delivery_rate" and merged.states == ["RJ"]
    filled = merge_classification(
        extract_entities("how are we doing"), Classification(intent="kpi_lookup", confidence=0.9, state="BA")
    )
    assert filled.states == ["BA"]


def test_a_model_cannot_supply_dates_or_ids():
    fields = set(Classification.model_fields)
    assert not fields & {"periods", "seller_ids", "emails", "target", "baseline"}


@pytest.mark.parametrize(
    ("question", "intent", "asks"),
    [
        ("What was it in Q1 2018?", "kpi_lookup", "Which measure"),
        ("Compare the late rate", "comparison", "Which period"),
    ],
)
def test_missing_entities_get_a_clarifying_question(question, intent, asks):
    entities, _ = resolved(question)
    assert asks in missing_entity_question(intent, entities)


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Email the Q1 2018 late-delivery rise analysis to ops@marketplace.example", "root_cause"),
        ("Email the Q1 2018 late-delivery report to ops@marketplace.example", "kpi_lookup"),
        ("Send the late rate by state for Q1 2018 to ops@marketplace.example", "kpi_lookup"),
    ],
)
def test_a_share_request_runs_the_analysis_it_names(question, intent):
    assert share_analysis_intent(question, extract_entities(question)) == intent


def test_the_email_subject_leaves_out_the_recipient():
    subject = share_subject("Email the Q1 2018 late-delivery report to cfo@marketplace.example")
    assert subject == "Q1 2018 late-delivery report"
    assert share_subject("send it to cfo@marketplace.example") == "Analysis"


@pytest.mark.parametrize(
    ("question", "share"),
    [
        ("What was the freight share in the first half of 2018?", False),  # found by the first real evaluation run
        ("What is the share of late orders?", False),
        ("Share the Q1 2018 report with cfo@marketplace.example", True),
        ("Please email it to ops@marketplace.example", True),
    ],
)
def test_share_as_a_noun_is_not_a_request_to_send(question, share):
    from agent.entities import is_share_request

    assert is_share_request(question) is share
