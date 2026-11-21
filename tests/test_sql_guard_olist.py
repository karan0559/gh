"""run_sql and get_schema against the Olist access policy (column_metadata written by the loader)."""

from __future__ import annotations

import pytest

from tools.errors import NotFoundError, QueryRejectedError
from tools.schema import SchemaRequest, get_schema
from tools.sql_guard import RunSqlRequest, run_sql

BLOCKED = [
    ("SELECT review_comment_message FROM order_reviews", "forbidden_column"),
    ("SELECT review_id FROM order_reviews WHERE review_comment_title LIKE '%x%'", "forbidden_column"),
    ("SELECT customer_unique_id FROM customers", "pii_column"),
    ("SELECT customer_city, COUNT(*) FROM customers GROUP BY 1", "pii_column"),
    ("SELECT customer_zip_prefix FROM order_facts", "pii_column"),
    ("SELECT zip_prefix FROM zip_centroids", "forbidden_table"),
    ("SELECT rows_total FROM geolocation_profile", "forbidden_table"),
    ("SELECT table_name FROM load_manifest", "forbidden_table"),
    ("SELECT table_name FROM column_metadata", "forbidden_table"),
]
ALLOWED = [
    "SELECT customer_state, COUNT(*) AS orders, AVG(is_late) AS late FROM order_facts GROUP BY customer_state",
    "SELECT seller_state, COUNT(DISTINCT seller_id) AS sellers FROM sellers GROUP BY seller_state",
    "SELECT review_score, COUNT(*) AS n FROM order_reviews GROUP BY review_score",
    "SELECT c.customer_state, COUNT(*) AS n FROM orders o JOIN customers c ON c.customer_id = o.customer_id"
    " GROUP BY c.customer_state",
]


@pytest.mark.parametrize(("query", "code"), BLOCKED)
def test_blocked(olist_ro, query, code):
    with pytest.raises(QueryRejectedError) as raised:
        run_sql(olist_ro, RunSqlRequest(query=query))
    assert raised.value.code == code


@pytest.mark.parametrize("query", ALLOWED)
def test_allowed(olist_ro, query):
    result = run_sql(olist_ro, RunSqlRequest(query=query))
    assert result.row_count > 0


def test_schema_shows_review_text_and_pii_as_unreadable(olist_ro):
    tables = {table.name: table for table in get_schema(olist_ro, SchemaRequest()).tables}
    reviews = {column.name: column for column in tables["order_reviews"].columns}
    assert not reviews["review_comment_message"].readable and reviews["review_score"].readable
    customers = {column.name: column for column in tables["customers"].columns}
    assert customers["customer_unique_id"].is_pii and not customers["customer_unique_id"].readable
    assert "zip_centroids" not in tables and "geolocation" not in tables


def test_unknown_table_in_schema_request(olist_ro):
    with pytest.raises(NotFoundError):
        get_schema(olist_ro, SchemaRequest(table="geolocation"))
