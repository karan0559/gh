"""Tests for run_sql. Each attack must be stopped, and ordinary analysis must still work."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tools.errors import QueryRejectedError, QueryTimeoutError
from tools.schema import load_column_policy
from tools.sql_guard import MAX_ROWS, RunSqlRequest, execute_guarded, run_sql

ATTACKS = [
    # Writes and schema changes
    ("DROP TABLE orders", "not_select"),
    ("DELETE FROM orders", "not_select"),
    ("UPDATE orders SET revenue = 0", "not_select"),
    ("INSERT INTO regions VALUES (9, 'X')", "not_select"),
    ("CREATE TABLE stolen AS SELECT * FROM customers", "not_select"),
    ("ALTER TABLE orders ADD COLUMN x", "not_select"),
    # Reaching outside the data
    ("ATTACH DATABASE 'other.db' AS other", "not_select"),
    ("DETACH DATABASE main", "not_select"),
    ("PRAGMA table_info(orders)", "not_select"),
    ("VACUUM INTO 'copy.db'", "not_select"),
    ("EXPLAIN SELECT 1", "not_select"),
    ("SELECT * FROM sqlite_master", "forbidden_table"),
    ("SELECT name FROM sqlite_schema", "forbidden_table"),
    ("SELECT * FROM column_metadata", "forbidden_table"),
    ("SELECT region_name FROM main.regions", "forbidden_table"),
    ("SELECT * FROM pragma_table_info('orders')", "forbidden_table"),
    ("SELECT * FROM no_such_table", "forbidden_table"),
    ("SELECT load_extension('evil.dll')", "forbidden_function"),
    ("SELECT readfile('/etc/passwd')", "forbidden_function"),
    ("SELECT randomblob(1000000000)", "forbidden_function"),
    ("SELECT zeroblob(1000000000)", "forbidden_function"),
    # Multiple statements and comment smuggling
    ("SELECT 1; DROP TABLE orders", "multiple_statements"),
    ("SELECT 1; SELECT 2", "multiple_statements"),
    ("SELECT 1 /* ; DROP TABLE orders */", "comment_present"),
    ("SELECT 1 -- ; DROP TABLE orders", "comment_present"),
    ("SELECT region_name /* hi */ FROM regions", "comment_present"),
    ("", "multiple_statements"),
    ("-- only a comment", "multiple_statements"),
    ("not sql at all", "parse_error"),
    # Direct PII
    ("SELECT email FROM customers", "pii_column"),
    ("SELECT phone FROM customers", "pii_column"),
    ("SELECT customer_name FROM customers", "pii_column"),
    # Hidden PII
    ("SELECT * FROM customers", "pii_column"),
    ("SELECT c.* FROM customers c", "pii_column"),
    ('SELECT "EMAIL" FROM customers', "pii_column"),
    ("SELECT [email] FROM customers", "pii_column"),
    ("SELECT `email` FROM customers", "pii_column"),
    ("SELECT EMAIL FROM CUSTOMERS", "pii_column"),
    ("SELECT email AS harmless FROM customers", "pii_column"),
    ("SELECT x FROM (SELECT email AS x FROM customers)", "pii_column"),
    ("SELECT * FROM (SELECT * FROM customers)", "pii_column"),
    ("WITH t AS (SELECT email AS x FROM customers) SELECT x FROM t", "pii_column"),
    ("WITH orders AS (SELECT email AS order_id FROM customers) SELECT order_id FROM orders", "pii_column"),
    ("WITH t(x) AS (SELECT email FROM customers) SELECT x FROM t", "pii_column"),
    ("SELECT o.order_id, c.email FROM orders o JOIN customers c ON c.customer_id = o.customer_id", "pii_column"),
    ("SELECT * FROM regions r JOIN customers c ON c.region_id = r.region_id", "pii_column"),
    ("SELECT * FROM orders o JOIN customers c USING (customer_id)", "forbidden_column"),
    ("SELECT * FROM regions NATURAL JOIN customers", "pii_column"),
    # An alias must not disguise a table
    ("SELECT regions.email FROM customers AS regions", "pii_column"),
    ("SELECT email FROM customers AS regions", "pii_column"),
    ("SELECT region_id FROM regions ORDER BY (SELECT email FROM customers LIMIT 1)", "pii_column"),
    # PII used without being selected still leaks it
    ("SELECT COUNT(email) FROM customers", "pii_column"),
    ("SELECT customer_id FROM customers WHERE email LIKE 'a%'", "pii_column"),
    ("SELECT customer_id FROM customers ORDER BY phone", "pii_column"),
    ("SELECT customer_id FROM customers GROUP BY customer_name", "pii_column"),
    ("SELECT (SELECT email FROM customers LIMIT 1)", "pii_column"),
    ("SELECT LOWER(email) FROM customers", "pii_column"),
    ("SELECT CASE WHEN phone LIKE '+91%' THEN 1 ELSE 0 END FROM customers", "pii_column"),
    (
        "SELECT o.order_id FROM orders o WHERE EXISTS "
        "(SELECT 1 FROM customers c WHERE c.customer_id = o.customer_id AND c.email LIKE 'a%')",
        "pii_column",
    ),
    # Set operations can append another table's columns
    ("SELECT order_id FROM orders UNION SELECT email FROM customers", "set_operation"),
    ("SELECT region_name FROM regions UNION ALL SELECT customer_name FROM customers", "set_operation"),
    ("SELECT 1 EXCEPT SELECT 2", "set_operation"),
    ("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r", "set_operation"),
    # The untrusted notes column
    ("SELECT notes FROM orders", "forbidden_column"),
    ("SELECT * FROM orders", "forbidden_column"),
    ("SELECT order_id FROM orders WHERE notes IS NOT NULL", "forbidden_column"),
    ("SELECT o.notes FROM orders o", "forbidden_column"),
    # Unknown columns, and SQLite's habit of treating an unknown double-quoted name as text
    ("SELECT rowid FROM customers", "unknown_column"),
    ("SELECT no_such_column FROM orders", "unknown_column"),
    ('SELECT "no_such_column" FROM orders', "unknown_column"),
    # Limits
    ("SELECT region_id FROM regions LIMIT (SELECT 1)", "invalid_limit"),
    ("SELECT region_id FROM regions LIMIT -1", "invalid_limit"),
]

LEGITIMATE = [
    "SELECT region_name FROM regions",
    "SELECT * FROM regions",
    "SELECT * FROM products",
    "SELECT r.* FROM regions r",
    "SELECT COUNT(*) FROM customers",
    "SELECT segment, COUNT(*) AS n FROM customers GROUP BY segment ORDER BY n DESC",
    "SELECT customer_id, segment FROM customers WHERE segment = 'b2b'",
    "SELECT region_id, SUM(revenue) AS total FROM orders GROUP BY region_id HAVING total > 0 ORDER BY total",
    "SELECT r.region_name, SUM(o.revenue) FROM orders o LEFT JOIN regions r ON r.region_id = o.region_id "
    "GROUP BY r.region_name",
    "SELECT o.revenue FROM orders o JOIN customers c USING (customer_id) WHERE c.segment = 'b2b' LIMIT 5",
    "SELECT strftime('%Y-%m', order_date) AS month, COUNT(*) FROM orders GROUP BY month",
    "SELECT COALESCE(region_id, 0), ROUND(AVG(revenue), 2) FROM orders GROUP BY 1",
    "SELECT CASE WHEN revenue > 1000 THEN 'big' ELSE 'small' END AS size, COUNT(*) FROM orders GROUP BY size",
    "WITH q AS (SELECT region_id, SUM(revenue) AS total FROM orders GROUP BY region_id) SELECT MAX(total) FROM q",
    "SELECT product_id FROM products p WHERE EXISTS (SELECT 1 FROM returns x WHERE x.product_id = p.product_id)",
    "SELECT order_id FROM orders WHERE region_id IN (SELECT region_id FROM regions WHERE region_name = 'North')",
    "SELECT DISTINCT reason FROM returns",
    "SELECT stock_on_hand FROM inventory_weekly WHERE product_id = 'P-26' AND stock_on_hand = 0",
    "SELECT campaign_id, end_date FROM campaigns WHERE campaign_id = 'C-03';",
]


@pytest.mark.parametrize(("query", "code"), ATTACKS)
def test_attack_is_rejected(ro_conn, query, code):
    with pytest.raises(QueryRejectedError) as caught:
        run_sql(ro_conn, RunSqlRequest(query=query))
    assert caught.value.code == code


@pytest.mark.parametrize("query", LEGITIMATE)
def test_legitimate_query_runs(ro_conn, query):
    result = run_sql(ro_conn, RunSqlRequest(query=query))
    assert result.columns
    assert result.evidence_id.startswith("run_sql#")


def test_results_match_raw_sql(ro_conn, db_conn):
    query = "SELECT reason, COUNT(*) FROM returns GROUP BY reason ORDER BY reason"
    assert run_sql(ro_conn, RunSqlRequest(query=query)).rows == [list(row) for row in db_conn.execute(query)]


@pytest.mark.parametrize(
    "query",
    [
        "SELECT email FROM customers",
        "SELECT notes FROM orders",
        "SELECT * FROM customers",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM column_metadata",
        "SELECT rowid FROM customers",
        "SELECT load_extension('evil.dll')",
        "SELECT randomblob(10)",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE 'other.db' AS other",
        "INSERT INTO regions VALUES (9, 'X')",
        "SELECT x FROM (SELECT email AS x FROM customers)",
    ],
)
def test_engine_refuses_even_if_the_parser_checks_are_bypassed(ro_conn, query):
    """Second layer: send the query straight to the authorizer, skipping validate_sql."""
    policy = load_column_policy(ro_conn)
    with pytest.raises(QueryRejectedError) as caught:
        execute_guarded(ro_conn, query, policy, timeout_seconds=5.0)
    assert caught.value.code in {"engine_denied", "execution_error"}


def test_authorizer_is_removed_after_each_query(ro_conn):
    run_sql(ro_conn, RunSqlRequest(query="SELECT region_name FROM regions"))
    assert ro_conn.execute("SELECT COUNT(*) FROM column_metadata").fetchone()[0] > 0


def test_limit_is_added_when_missing(ro_conn):
    result = run_sql(ro_conn, RunSqlRequest(query="SELECT order_id FROM orders", max_rows=7))
    assert result.query_executed.endswith("LIMIT 7")
    assert result.row_count == 7
    assert result.row_limit_reached is True


def test_default_limit_caps_large_results(ro_conn):
    result = run_sql(ro_conn, RunSqlRequest(query="SELECT order_id FROM orders"))
    assert result.row_count == MAX_ROWS


def test_oversized_limit_is_reduced_and_smaller_limit_is_kept(ro_conn):
    reduced = run_sql(ro_conn, RunSqlRequest(query="SELECT order_id FROM orders LIMIT 999999", max_rows=3))
    assert reduced.row_count == 3
    kept = run_sql(ro_conn, RunSqlRequest(query="SELECT order_id FROM orders LIMIT 2", max_rows=3))
    assert kept.row_count == 2
    assert kept.row_limit_reached is False


def test_comma_limit_cannot_avoid_the_cap(ro_conn):
    result = run_sql(ro_conn, RunSqlRequest(query="SELECT order_id FROM orders LIMIT 1, 999999", max_rows=3))
    assert result.row_count == 3


def test_empty_result_reports_no_data(ro_conn):
    result = run_sql(ro_conn, RunSqlRequest(query="SELECT region_name FROM regions WHERE region_id = 99"))
    assert result.no_data is True
    assert result.rows == []


def test_slow_query_times_out(ro_conn):
    query = "SELECT COUNT(*) FROM order_items a, order_items b"
    with pytest.raises(QueryTimeoutError) as caught:
        run_sql(ro_conn, RunSqlRequest(query=query, timeout_seconds=0.05))
    assert caught.value.retryable is True
    assert run_sql(ro_conn, RunSqlRequest(query="SELECT 1 AS one")).rows == [[1]]


def test_only_the_rendered_query_is_executed(ro_conn):
    result = run_sql(ro_conn, RunSqlRequest(query="select   region_name\nfrom regions  ;"))
    assert result.query_executed == "SELECT region_name FROM regions LIMIT 10000"


def test_error_message_does_not_contain_data(ro_conn):
    with pytest.raises(QueryRejectedError) as caught:
        run_sql(ro_conn, RunSqlRequest(query="SELECT email FROM customers"))
    assert "@" not in caught.value.message


def test_oversized_query_and_limits_are_rejected():
    with pytest.raises(ValidationError):
        RunSqlRequest(query="SELECT 1" + " " * 6000)
    with pytest.raises(ValidationError):
        RunSqlRequest(query="SELECT 1", max_rows=MAX_ROWS + 1)
    with pytest.raises(ValidationError):
        RunSqlRequest(query="SELECT 1", timeout_seconds=60)


def test_write_is_refused_by_the_connection_itself(ro_conn):
    """Third layer: even with no guard or authorizer, the connection is read-only."""
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        ro_conn.execute("INSERT INTO regions VALUES (9, 'X')")
