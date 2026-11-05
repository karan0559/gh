"""Tests for the calc and get_schema tools."""

from __future__ import annotations

import pytest

from tools.calc import CalcRequest, calc
from tools.errors import InvalidRequestError, NotFoundError
from tools.schema import SchemaRequest, get_schema


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("10 / 4", 2.5),
        ("-5 + 2", -3),
        ("+5", 5),
        ("2 ** 10", 1024),
        ("7 % 3", 1),
        ("(167633938.29 - 245136489.41) / 245136489.41 * 100", -31.6161),
    ],
)
def test_arithmetic(expression, expected):
    assert calc(CalcRequest(expression=expression)).value == pytest.approx(expected, abs=0.0001)


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo hacked')",
        "open('/etc/passwd')",
        "os.getcwd()",
        "x + 1",
        "().__class__",
        "(1).real",
        "'a' * 3",
        "[1, 2]",
        "True + 1",
        "1j",
        "lambda: 1",
        "1 if 1 else 2",
        "1 == 1",
        "1 << 100",
        "9 ** 9 ** 9",
        "10 ** 1000",
        "1 / 0",
        "1 % 0",
        "1.5e308 * 10",
        "1 +",
        "",
    ],
)
def test_anything_but_arithmetic_is_rejected(expression):
    with pytest.raises(InvalidRequestError):
        calc(CalcRequest(expression=expression))


def test_too_long_expression_is_rejected():
    with pytest.raises(InvalidRequestError):
        calc(CalcRequest(expression="+".join(["1"] * 90)))
    with pytest.raises(ValueError):
        CalcRequest(expression="1" * 500)


def test_calc_has_stable_evidence_id():
    assert calc(CalcRequest(expression="1+1")).evidence_id == calc(CalcRequest(expression="1+1")).evidence_id
    assert calc(CalcRequest(expression="1+1")).evidence_id.startswith("calc#")


def test_schema_lists_tables_without_internal_metadata(ro_conn):
    result = get_schema(ro_conn, SchemaRequest())
    names = {table.name for table in result.tables}
    assert {"orders", "customers", "regions"} <= names
    assert "column_metadata" not in names
    assert result.evidence_id.startswith("get_schema#")


def test_schema_flags_pii_and_unreadable_columns(ro_conn):
    customers = get_schema(ro_conn, SchemaRequest(table="customers")).tables[0]
    columns = {column.name: column for column in customers.columns}
    assert columns["email"].is_pii is True
    assert columns["email"].readable is False
    assert columns["segment"].is_pii is False
    assert columns["segment"].readable is True
    orders = get_schema(ro_conn, SchemaRequest(table="ORDERS")).tables[0]
    assert {column.name: column.readable for column in orders.columns}["notes"] is False


@pytest.mark.parametrize("table", ["column_metadata", "sqlite_master", "nope"])
def test_schema_rejects_unknown_or_internal_tables(ro_conn, table):
    with pytest.raises(NotFoundError):
        get_schema(ro_conn, SchemaRequest(table=table))
