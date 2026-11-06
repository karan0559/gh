"""The M4 acceptance check: ``python -m eval.m4_acceptance``. It needs a real LLM key in ``.env``.

A run answered by the fixed plan fails on purpose, because this milestone must be proven with a real model. A driver
only counts when a finding names it and also cites a separate ``check_evidence`` or ``run_sql`` result, so
mentioning a product is not enough.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from agent.graph import AgentDeps, RunRecord, run_question
from agent.llm import LLMError, provider_from_env
from agent.run import DEFAULT_DB, new_request_id, save_run
from agent.verify import normalise

MIN_DRIVERS_FOUND = 3
DRIVERS = {"D1 stockout": "P-26", "D2 campaign end": "C-03", "D3 lost customer": "CU-B001", "D4 returns spike": "P-16"}
ROOT_CAUSE = "Why did North net revenue drop in Q3 2026?"
QUESTIONS = {
    "kpi_lookup": "What was North net revenue in Q3 2026?",
    "definition": "What is net revenue?",
    "comparison": "Compare North net revenue between Q2 2026 and Q3 2026",
    "root_cause": ROOT_CAUSE,
}


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str = ""


def drivers_found(record: RunRecord) -> list[str]:
    """Drivers named in a finding that cites separate evidence, not just a breakdown."""
    evidence_tools = ("run_sql", "check_evidence")
    sql_ids = {call.evidence_id for call in record.tool_calls if call.ok and call.tool in evidence_tools}
    found = []
    for driver, token in DRIVERS.items():
        for finding in record.response.findings:
            if token in normalise(finding.claim) and sql_ids & set(finding.evidence):
                found.append(driver)
                break
    return found


def assess(records: dict[str, RunRecord]) -> list[Check]:
    """The acceptance criteria from docs/PLAN.md. Pydantic already validated each response on the way in."""
    checks = []
    for intent, record in records.items():
        response = record.response
        checks.append(
            Check(
                f"{intent}: answered by a real LLM",
                response.mode == "llm" and response.usage.llm_calls > 0,
                f"mode={response.mode}, llm_calls={response.usage.llm_calls}, cached={response.usage.cached_calls}",
            )
        )
        checks.append(Check(f"{intent}: intent correct", response.intent == intent, response.intent))
        checks.append(Check(f"{intent}: status answered", response.status == "answered", response.status))
        checks.append(
            Check(
                f"{intent}: passed verification",
                not response.needs_human_review,
                f"groundedness={response.groundedness_score}",
            )
        )
    root_cause = records.get("root_cause")
    if root_cause is not None:
        found = drivers_found(root_cause)
        checks.append(
            Check(f"root_cause: at least {MIN_DRIVERS_FOUND} of 4 drivers", len(found) >= MIN_DRIVERS_FOUND, str(found))
        )
        dependent = [call.tool for call in root_cause.tool_calls if call.uses_values_from]
        checks.append(Check("root_cause: a step used an earlier result", bool(dependent), str(dependent)))
    return checks


def _print_results(checks: list[Check]) -> None:
    for check in checks:
        print(f"{'PASS' if check.passed else 'FAIL'}  {check.name}  ({check.detail})")
    passed = sum(check.passed for check in checks)
    print(f"\n{passed} of {len(checks)} checks passed.")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description="Run the M4 acceptance questions with a real LLM.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs/m4"))
    parser.add_argument("--only", choices=sorted(QUESTIONS), help="Run one question, to save free-tier quota.")
    arguments = parser.parse_args(argv)
    load_dotenv()
    try:
        provider = provider_from_env()
    except LLMError as error:
        print(f"LLM configuration error: {error}", file=sys.stderr)
        return 2
    if provider is None:
        print("No LLM key found. Add one to .env (see .env.example). This check needs a real model.", file=sys.stderr)
        return 2
    records = {}
    chosen = {arguments.only: QUESTIONS[arguments.only]} if arguments.only else QUESTIONS
    for intent, question in chosen.items():
        print(f"Running {intent}: {question}", flush=True)
        record = run_question(question, AgentDeps(arguments.db, provider), new_request_id())
        print(f"  saved to {save_run(record, arguments.runs_dir)}", flush=True)
        records[intent] = record
    checks = assess(records)
    _print_results(checks)
    return 0 if all(check.passed for check in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
