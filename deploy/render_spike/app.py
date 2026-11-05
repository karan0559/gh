"""Throwaway M2 deploy test: does the planned stack run on Render's free tier? M7 replaces this.

Imports the real dependencies so the memory figures are meaningful, and reads the limits the
container actually sees. Serves synthetic figures only and holds no secrets.
"""

from __future__ import annotations

import json
import platform
import resource
import time
from pathlib import Path
from typing import TypedDict

import fastapi
import langgraph.graph
import pydantic
import sqlglot

from tools.db import execute_readonly, open_readonly_database

DB_PATH = Path("data/sales.db")
TRUTH_PATH = Path("data/ground_truth.json")
STARTED_AT = time.time()
NORTH_Q2_2026_NET_SQL = """
    WITH clean AS (
        SELECT o.*
        FROM orders o
        JOIN (SELECT MIN(order_id) AS keep_id FROM orders WHERE status = 'completed' GROUP BY order_ref) d
          ON d.keep_id = o.order_id
    ),
    refunds AS (SELECT order_id, SUM(refund_amount) AS refund FROM returns GROUP BY order_id)
    SELECT ROUND(SUM(revenue - discount_amount - COALESCE(refund, 0)), 2)
    FROM clean LEFT JOIN refunds USING (order_id)
    WHERE region_id = 1 AND order_date BETWEEN '2026-04-01' AND '2026-06-30'
"""

app = fastapi.FastAPI(title="InsightPilot deploy test")


class _State(TypedDict):
    count: int


def _read_text(path: str) -> str | None:
    """Return a stripped file's text, or None where the platform does not expose it."""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _memory() -> dict[str, float]:
    status = _read_text("/proc/self/status") or ""
    current_kb = next((int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS:")), 0)
    return {
        "rss_mb": round(current_kb / 1024, 1),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
    }


def _small_graph_runs() -> bool:
    """Compile and run a one-node graph, so LangGraph's runtime is loaded and not just imported."""
    graph = langgraph.graph.StateGraph(_State)
    graph.add_node("step", lambda state: {"count": state["count"] + 1})
    graph.set_entry_point("step")
    graph.add_edge("step", langgraph.graph.END)
    return graph.compile().invoke({"count": 0})["count"] == 1


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "uptime_s": round(time.time() - STARTED_AT, 1), **_memory()}


@app.get("/probe")
def probe() -> dict:
    """Exercise the stack once and report timings, memory and the limits the container sees."""
    started = time.perf_counter()
    connection = open_readonly_database(DB_PATH)
    try:
        net = execute_readonly(connection, NORTH_Q2_2026_NET_SQL)[0][0]
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        connection.close()
    query_ms = round((time.perf_counter() - started) * 1000)
    expected = json.loads(TRUTH_PATH.read_text(encoding="utf-8"))["north_q2_2026_net_revenue"]
    return {
        "python": platform.python_version(),
        "versions": {
            "fastapi": fastapi.__version__,
            "pydantic": pydantic.VERSION,
            "sqlglot": sqlglot.__version__,
        },
        "query_ms": query_ms,
        "north_q2_2026_net": net,
        "matches_committed_truth": net == expected,
        "journal_mode": journal_mode,
        "sidecar_files": sorted(path.name for path in DB_PATH.parent.glob("sales.db-*")),
        "db_dir_writable": _dir_is_writable(DB_PATH.parent),
        "sqlglot_parses": sqlglot.parse_one("SELECT 1").sql() == "SELECT 1",
        "langgraph_runs": _small_graph_runs(),
        "cgroup_memory_max": _read_text("/sys/fs/cgroup/memory.max"),
        "cgroup_cpu_max": _read_text("/sys/fs/cgroup/cpu.max"),
        **_memory(),
    }


def _dir_is_writable(directory: Path) -> bool:
    probe_file = directory / ".write_probe"
    try:
        probe_file.touch()
    except OSError:
        return False
    probe_file.unlink()
    return True
