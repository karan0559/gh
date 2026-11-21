"""Freeze the evaluation's expected values: ``python -m eval.freeze [--db data/olist.db]``.

Runs the independent reference SQL on the real database and writes eval/cases.json: every case, its reference SQL,
its expected values, the dataset's file hashes (from load_manifest) and a hash of the case definitions. This runs
BEFORE any agent run. If a frozen expected value would change, it refuses unless --allow-change is given, and then
the change must be explained in docs/LEARNING_LOG.md: expected answers are never adjusted to match agent output.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from eval.cases import CASES
from eval.reference import reference_sql, reference_top_group, reference_value, top_group_sql

CASES_FILE = Path(__file__).resolve().parent / "cases.json"
DEFAULT_DB = Path("data/olist.db")


def definitions_sha256(cases: list[dict[str, Any]] = CASES) -> str:
    canonical = json.dumps(cases, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def rendered_case(item: dict[str, Any], connection: sqlite3.Connection) -> dict[str, Any]:
    numbers = {
        name: round(reference_value(connection, reference_sql(spec)), 6) for name, spec in item["numbers"].items()
    }
    groups = {}
    for name, spec in item.get("groups", {}).items():
        group, value = reference_top_group(connection, top_group_sql(spec))
        groups[name] = {"group": group, "value": round(value, 6)}
    sql = [reference_sql(spec) for spec in item["numbers"].values()]
    sql += [top_group_sql(spec) for spec in item.get("groups", {}).values()]
    return {**item, "reference_sql": sql, "expected": {"numbers": numbers, "groups": groups}}


def dataset_hashes(connection: sqlite3.Connection) -> dict[str, str]:
    return {table: digest for table, digest in connection.execute("SELECT table_name, sha256 FROM load_manifest")}


def load_frozen(path: Path = CASES_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_cases(path: Path = CASES_FILE) -> list[dict[str, Any]]:
    return load_frozen(path)["cases"]


def frozen_file_sha256(path: Path = CASES_FILE) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def changed_values(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    before = {item["id"]: item["expected"] for item in old.get("cases", [])}
    return [item["id"] for item in new["cases"] if item["id"] in before and before[item["id"]] != item["expected"]]


def freeze(db_path: Path, allow_change: bool = False, out: Path = CASES_FILE) -> dict[str, Any]:
    connection = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        frozen = {
            "frozen_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
            "dataset_sha256": dataset_hashes(connection),
            "definitions_sha256": definitions_sha256(),
            "cases": [rendered_case(item, connection) for item in CASES],
        }
    finally:
        connection.close()
    if out.exists() and not allow_change:
        changed = changed_values(load_frozen(out), frozen)
        if changed:
            raise SystemExit(
                f"Expected values would change for {', '.join(changed)}. They are frozen. If the data or a definition "
                "changed on purpose, rerun with --allow-change and record why in docs/LEARNING_LOG.md."
            )
    out.write_text(json.dumps(frozen, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return frozen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--allow-change", action="store_true")
    arguments = parser.parse_args(argv)
    if not arguments.db.is_file():
        print(f"{arguments.db} does not exist. Run: python scripts/load_real_data.py", file=sys.stderr)
        return 2
    frozen = freeze(arguments.db, arguments.allow_change)
    counts: dict[str, int] = {}
    for item in frozen["cases"]:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    print(f"froze {len(frozen['cases'])} cases {counts} at {frozen['frozen_at']} into {CASES_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
