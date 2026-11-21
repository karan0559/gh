"""Tests for the glossary documents and lookup_glossary, on both search engines."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tools.glossary import (
    GlossaryRequest,
    build_index,
    fts5_available,
    get_document,
    load_documents,
    lookup_glossary,
)

EXPECTED_DOCUMENT = [
    ("late delivery rate", "late_delivery_rate"),
    ("What is the late-delivery rate?", "late_delivery_rate"),
    ("on-time rate", "late_delivery_rate"),
    ("review score", "review_score"),
    ("bad reviews", "review_score"),
    ("low review rate", "review_score"),
    ("cancellation rate", "cancellation_rate"),
    ("unavailable orders", "cancellation_rate"),
    ("GMV", "orders_and_gmv"),
    ("freight share", "orders_and_gmv"),
    ("order count", "orders_and_gmv"),
    ("delivery time", "delivery_time"),
    ("promised days", "delivery_time"),
    ("late hand-over rate", "delivery_stages"),
    ("shipping limit", "delivery_stages"),
    ("data window", "data_window"),
    ("which months are in Q3", "data_window"),
    ("seller comparison", "sellers_and_states"),
    ("state codes", "sellers_and_states"),
    ("who can receive reports", "data_sharing_policy"),
    ("data sharing policy", "data_sharing_policy"),
    ("PII", "pii_rules"),
    ("can I see customer emails", "pii_rules"),
    ("customer city", "pii_rules"),
    ("why did late deliveries rise", "analysis_playbook"),
    ("how to investigate a spike", "analysis_playbook"),
    ("dataset licence", "data_source"),
]


@pytest.fixture(params=["fts5", "keyword"])
def index(request):
    if request.param == "fts5" and not fts5_available():
        pytest.skip("FTS5 is not available in this SQLite build")
    return build_index(load_documents(), use_fts5=request.param == "fts5")


@pytest.mark.parametrize(("term", "doc_id"), EXPECTED_DOCUMENT)
def test_lookup_returns_the_expected_document_first(index, term, doc_id):
    result = lookup_glossary(GlossaryRequest(term=term), index)
    assert result.hits, term
    assert result.hits[0].citation == f"glossary:{doc_id}"


def test_default_engine_matches_what_sqlite_supports():
    expected = "fts5" if fts5_available() else "keyword"
    assert lookup_glossary(GlossaryRequest(term="late delivery rate")).engine == expected


def test_engine_is_reported(index):
    assert lookup_glossary(GlossaryRequest(term="late delivery rate"), index).engine == index[0].engine


def test_undefined_metric_is_not_a_full_match(index):
    """The policy check relies on this: a metric the glossary does not define must not look defined."""
    result = lookup_glossary(GlossaryRequest(term="customer lifetime value"), index)
    assert result.match != "all_terms"


def test_unknown_term_reports_no_data(index):
    result = lookup_glossary(GlossaryRequest(term="quantum flux capacitor"), index)
    assert result.no_data is True
    assert result.match == "none"
    assert result.hits == []


@pytest.mark.parametrize(
    "term",
    ['net" OR "1"="1', "NEAR(net revenue)", "title:net", "net*", "(((", "-net", "'; DROP TABLE docs; --", '"'],
)
def test_search_syntax_in_user_text_cannot_break_the_query(index, term):
    assert lookup_glossary(GlossaryRequest(term=term), index).term == term


def test_punctuation_only_term_finds_nothing(index):
    assert lookup_glossary(GlossaryRequest(term="?!"), index).no_data is True


def test_limit_and_evidence(index):
    result = lookup_glossary(GlossaryRequest(term="late orders delivery", limit=2), index)
    assert len(result.hits) == 2
    assert result.evidence_id.startswith("lookup_glossary#")
    assert result.hits[0].text


def test_requests_are_validated():
    with pytest.raises(ValidationError):
        GlossaryRequest(term="")
    with pytest.raises(ValidationError):
        GlossaryRequest(term="x" * 201)


def test_every_document_is_complete_and_uses_a_known_type():
    documents = load_documents()
    assert len(documents) >= 8
    for document in documents:
        assert document.title
        assert document.body
        assert document.doc_type in {"definition", "reference", "policy", "playbook"}


def test_sharing_policy_states_allowed_domains():
    assert get_document("data_sharing_policy").metadata["allowed_recipient_domains"] == "marketplace.example"


def test_every_metric_name_finds_a_document_with_a_full_match():
    from tools.metrics import METRICS

    for metric in METRICS:
        result = lookup_glossary(GlossaryRequest(term=metric.replace("_", " ")))
        assert result.match == "all_terms", metric


@pytest.mark.parametrize("figure", [r"\d+\.\d+ ?%", r"\d{2,}\.\d+", r"\d{3,}"])
def test_documents_hold_no_data_figures(figure):
    """Numbers in a cited document count as evidence for the verifier, so documents state rules, never results."""
    import re

    for document in load_documents():
        text = re.sub(r"(?:2017|2018)", "", document.body)
        assert not re.search(figure, text), (document.doc_id, figure)
