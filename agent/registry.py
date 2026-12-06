"""The fixed tool list: how the agent runs each tool, and the short digest of its result that the LLM reads.

The LLM can only name a tool listed here. Each call opens its own read-only connection, so tool calls stay
independent of the graph's thread. ``send_report_email`` is deliberately not on this list, so the LLM cannot call
it: the graph's share step proposes it, and it runs only after a human approves.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from tools.calc import CalcRequest, calc
from tools.db import open_readonly_database
from tools.delivery import DeliveryStageRequest, check_delivery_stage
from tools.errors import ToolError
from tools.explain import ExplainRequest, explain_rate_change
from tools.glossary import GlossaryRequest, lookup_glossary
from tools.metrics import ComparisonRequest, MetricRequest, compare_periods, compute_metric
from tools.schema import SchemaRequest, get_schema, load_column_policy
from tools.sql_guard import RunSqlRequest, run_sql

AGENT_MAX_SQL_ROWS = 200
MAX_DIGEST_ROWS = 12
MAX_DIGEST_SQL_ROWS = 20
MAX_DIGEST_CONTRIBUTIONS = 8
MAX_DIGEST_DOC_CHARS = 900
MAX_DIGEST_CELL_CHARS = 80
MAX_ERROR_CHARS = 300


class ToolCall(BaseModel):
    """One executed step. ``result`` is the tool's full output. The LLM only ever reads a digest of it."""

    tool: str
    args: dict[str, Any]
    why: str = ""
    ok: bool
    evidence_id: str | None = None
    result: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    retryable: bool = False
    duration_ms: int = 0
    uses_values_from: list[str] = []
    attempts: int = 1


@dataclass(frozen=True)
class ToolSpec:
    name: str
    request_model: type[BaseModel]
    handler: Callable[..., BaseModel]
    needs_database: bool
    signature: str


REGISTRY: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            "compute_metric",
            MetricRequest,
            compute_metric,
            True,
            "compute_metric(metric, period, filters?, group_by?, min_delivered?, top_n?): one governed metric. "
            "Metrics: late_delivery_rate, on_time_rate, avg_days_late, avg_delivery_days, avg_review_score, "
            "low_review_rate, cancellation_rate, order_count, delivered_orders, gmv, freight_share, "
            "late_hand_over_rate. Filters: "
            "customer_state, seller_id, seller_state. group_by: customer_state, seller, seller_state, month, quarter, "
            "lateness. Compare sellers with min_delivered 30. Example args: "
            '{"metric":"late_delivery_rate","period":{"start":"2018-01-01","end":"2018-03-31"},'
            '"group_by":"customer_state"}',
        ),
        ToolSpec(
            "compare_periods",
            ComparisonRequest,
            compare_periods,
            True,
            "compare_periods(metric, period_a, period_b, filters?, group_by?, min_delivered?): change is period_b "
            "minus period_a, overall and by group, in points for a percentage.",
        ),
        ToolSpec(
            "explain_rate_change",
            ExplainRequest,
            explain_rate_change,
            True,
            "explain_rate_change(metric, period_a, period_b, dimension, filters?, top_n?): splits the change in a rate "
            "into mix and rate effects by customer_state, seller or seller_state. They sum to the total change. "
            "Shows where, not why.",
        ),
        ToolSpec(
            "check_delivery_stage",
            DeliveryStageRequest,
            check_delivery_stage,
            True,
            "check_delivery_stage(period, filters?, group_by?, states?, min_delivered?): where late orders lose time: "
            "late hand-over share, carrier leg days, promised days and distance, for single-seller delivered orders. "
            "group_by: customer_state, seller or seller_state. states: a list of codes such as RJ and MG.",
        ),
        ToolSpec(
            "run_sql",
            RunSqlRequest,
            run_sql,
            True,
            "run_sql(query): one read-only SELECT on allowed columns, for evidence the metric tools cannot give. Name "
            "columns explicitly. No comments, UNION or SELECT *. Prefer order_facts and order_seller_facts, and never "
            "recompute a governed metric here.",
        ),
        ToolSpec(
            "lookup_glossary",
            GlossaryRequest,
            lookup_glossary,
            False,
            "lookup_glossary(term): search definitions, policies and the analysis playbook.",
        ),
        ToolSpec(
            "calc",
            CalcRequest,
            calc,
            False,
            "calc(expression): arithmetic on numbers from tool results. Use it for any derived number, like a gap.",
        ),
        ToolSpec(
            "get_schema",
            SchemaRequest,
            get_schema,
            True,
            "get_schema(table?): tables and columns, with PII flags and whether each column can be read.",
        ),
    )
}


def tool_catalogue(allowed: frozenset[str] | None = None) -> str:
    return "\n".join(f"- {spec.signature}" for name, spec in REGISTRY.items() if allowed is None or name in allowed)


def schema_hint(db_path: str | Path) -> str:
    """The readable, non-PII columns, in one short line per table, so planning needs no get_schema call."""
    connection = open_readonly_database(db_path)
    try:
        policy = load_column_policy(connection)
    finally:
        connection.close()
    lines = []
    for table in sorted(policy.columns_by_table):
        columns = [
            column
            for column in sorted(policy.columns_by_table[table])
            if policy.is_allowed(table, column) and (table, column) not in policy.pii_columns
        ]
        if columns:
            lines.append(f"{table}({', '.join(columns)})")
    return "\n".join(lines)


def _prepare_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool == "run_sql":
        return {"max_rows": AGENT_MAX_SQL_ROWS, **args}
    return args


def _run(spec: ToolSpec, db_path: str | Path, request: BaseModel) -> BaseModel:
    if not spec.needs_database:
        return spec.handler(request)
    connection = open_readonly_database(db_path)
    try:
        return spec.handler(connection, request)
    finally:
        connection.close()


def execute_tool(db_path: str | Path, tool: str, args: dict[str, Any], why: str = "") -> ToolCall:
    """Run one tool. Expected failures come back as data, so the agent can react instead of crashing."""
    started = time.perf_counter()

    def failed(code: str, message: str, retryable: bool = False) -> ToolCall:
        return ToolCall(
            tool=tool,
            args=args,
            why=why,
            ok=False,
            error_code=code,
            error_message=message[:MAX_ERROR_CHARS],
            retryable=retryable,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )

    spec = REGISTRY.get(tool)
    if spec is None:
        return failed("unknown_tool", f"There is no tool called {tool}.")
    try:
        request = spec.request_model.model_validate(_prepare_args(tool, args))
        result = _run(spec, db_path, request)
    except ValidationError as error:
        details = "; ".join(f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors())
        return failed("invalid_request", details)
    except ToolError as error:
        return failed(error.code, error.message, error.retryable)
    except sqlite3.Error as error:
        return failed("database_error", str(error))
    payload = result.model_dump(mode="json")
    return ToolCall(
        tool=tool,
        args=args,
        why=why,
        ok=True,
        evidence_id=payload["evidence_id"],
        result=payload,
        duration_ms=round((time.perf_counter() - started) * 1000),
    )


MAX_TOOL_ATTEMPTS = 3


def execute_with_retries(
    db_path: str | Path, tool: str, args: dict[str, Any], why: str = "", inject_fault: Callable[[], bool] | None = None
) -> ToolCall:
    """Run a tool, retrying errors marked retryable, such as timeouts. ``inject_fault`` simulates failures for tests."""
    call = None
    for attempt in range(1, MAX_TOOL_ATTEMPTS + 1):
        if inject_fault is not None and inject_fault():
            call = ToolCall(
                tool=tool,
                args=args,
                why=why,
                ok=False,
                error_code="injected_fault",
                error_message="A simulated tool failure.",
                retryable=True,
            )
        else:
            call = execute_tool(db_path, tool, args, why)
        call.attempts = attempt
        if call.ok or not call.retryable:
            return call
    assert call is not None
    return call


def _trim_cell(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_DIGEST_CELL_CHARS:
        return f"{value[:MAX_DIGEST_CELL_CHARS]}..."
    return value


def _period_text(period: dict[str, str]) -> str:
    return f"{period['start']}..{period['end']}"


def _active_filters(filters: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in filters.items() if value is not None}


def _grain(result: dict[str, Any]) -> dict[str, Any]:
    return {"grain_note": result["grain_note"]} if result.get("grain") == "order_seller" else {}


def _digest_metric(result: dict[str, Any]) -> dict[str, Any]:
    digest = {
        "metric": result["metric"],
        "unit": result["unit"],
        "period": _period_text(result["period"]),
        "filters": _active_filters(result["filters"]),
        "value": result["value"],
        "delivered": result["delivered"],
        "group_by": result["group_by"],
        "columns": ["group", "value", "delivered"],
        "rows": [[row["group"], row["value"], row["delivered"]] for row in result["rows"][:MAX_DIGEST_ROWS]],
        "rows_total": result["rows_total"],
        "no_data": result["no_data"],
        **_grain(result),
    }
    if result["min_delivered"]:
        digest["min_delivered"] = result["min_delivered"]
        digest["groups_below_minimum"] = result["groups_below_minimum"]
    return digest


def _digest_comparison(result: dict[str, Any]) -> dict[str, Any]:
    total = result["total"]
    return {
        "metric": result["metric"],
        "unit": result["unit"],
        "change_unit": result["change_unit"],
        "a": _period_text(result["period_a"]),
        "b": _period_text(result["period_b"]),
        "filters": _active_filters(result["filters"]),
        "total": [total["value_a"], total["value_b"], total["change"], total["pct_change"]],
        "columns": ["group", "value_a", "value_b", "change", "pct_change"],
        "rows": [
            [row["group"], row["value_a"], row["value_b"], row["change"], row["pct_change"]]
            for row in result["rows"][:MAX_DIGEST_ROWS]
        ],
        "rows_total": result["rows_total"],
        "no_data": result["no_data"],
        **_grain(result),
    }


_EXPLAIN_COLUMNS = ("group", "share_a", "share_b", "rate_a", "rate_b", "mix_effect", "rate_effect", "contribution")


def _digest_explain(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "metric": result["metric"],
        "change_unit": result["change_unit"],
        "a": _period_text(result["period_a"]),
        "b": _period_text(result["period_b"]),
        "dimension": result["dimension"],
        "filters": _active_filters(result["filters"]),
        "total": result["total"],
        "columns": list(_EXPLAIN_COLUMNS),
        "rows": [
            [row[key] for key in _EXPLAIN_COLUMNS] for row in result["contributions"][: MAX_DIGEST_CONTRIBUTIONS + 1]
        ],
        "groups_total": result["groups_total"],
        "groups_rising": result["groups_rising"],
        "groups_falling": result["groups_falling"],
        "largest_group_share_of_change": result["largest_group_share_of_change"],
        "explanation": result["explanation"],
        "no_data": result["no_data"],
        **_grain(result),
    }


_STAGE_COLUMNS = (
    "delivered",
    "late_pct",
    "late_hand_over_pct",
    "late_orders_with_late_hand_over_pct",
    "avg_hand_over_days",
    "avg_carrier_leg_days",
    "avg_promised_days",
    "avg_distance_km",
)


def _digest_stage(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "period": _period_text(result["period"]),
        "filters": _active_filters(result["filters"]),
        "states": result["states"],
        "population": result["population"],
        "columns": ["group", *_STAGE_COLUMNS],
        "total": [result["total"][key] for key in _STAGE_COLUMNS],
        "rows": [[row["group"], *(row[key] for key in _STAGE_COLUMNS)] for row in result["rows"][:MAX_DIGEST_ROWS]],
        "rows_total": result["rows_total"],
        "no_data": result["no_data"],
    }


def _digest_sql(result: dict[str, Any]) -> dict[str, Any]:
    digest = {
        "columns": result["columns"],
        "rows": [[_trim_cell(cell) for cell in row] for row in result["rows"][:MAX_DIGEST_SQL_ROWS]],
        "row_count": result["row_count"],
        "no_data": result["no_data"],
    }
    if result["row_count"] > MAX_DIGEST_SQL_ROWS:
        # Found in a real run: a model read 20 of many rows and concluded something about all of them.
        digest["warning"] = (
            f"Only {MAX_DIGEST_SQL_ROWS} of {result['row_count']} rows are shown. Do not draw conclusions about the "
            "rows not shown. Re-run the query with COUNT, SUM, MIN or MAX and GROUP BY."
        )
    return digest


def _digest_glossary(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "match": result["match"],
        "hits": [
            {"citation": hit["citation"], "title": hit["title"], "text": hit["text"][:MAX_DIGEST_DOC_CHARS]}
            for hit in result["hits"]
        ],
    }


def _digest_schema(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "tables": {
            table["name"]: [
                column["name"] for column in table["columns"] if column["readable"] and not column["is_pii"]
            ]
            for table in result["tables"]
        }
    }


def _digest_calc(result: dict[str, Any]) -> dict[str, Any]:
    return {"expression": result["expression"], "value": result["value"]}


_DIGESTERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "compute_metric": _digest_metric,
    "compare_periods": _digest_comparison,
    "explain_rate_change": _digest_explain,
    "check_delivery_stage": _digest_stage,
    "run_sql": _digest_sql,
    "lookup_glossary": _digest_glossary,
    "get_schema": _digest_schema,
    "calc": _digest_calc,
}


def digest_call(call: ToolCall, aliases: Mapping[str, dict[str, str]] | None = None) -> str:
    """A compact view of one call. Results keep their evidence ID, and failures keep their typed error."""
    if not call.ok or call.result is None:
        return json.dumps(
            {
                "tool": call.tool,
                "args": call.args if aliases is None else {},
                "error": call.error_code,
                "message": call.error_message if aliases is None else None,
            },
            ensure_ascii=False,
            default=str,
        )
    body = {"evidence_id": call.evidence_id, "tool": call.tool, **_DIGESTERS[call.tool](call.result)}
    if aliases is not None:
        dimension = call.result.get("group_by") or call.result.get("dimension")
        if isinstance(dimension, str) and dimension in aliases:
            for row in body["rows"]:
                row[0] = aliases[dimension].get(row[0], "Unlabelled group")
        for field, value in body.get("filters", {}).items():
            if field in aliases:
                body["filters"][field] = aliases[field].get(value, "Unlabelled group")
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))
