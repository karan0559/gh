"""Evaluate the unfamiliar-header example against independently enumerated answers."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.graph import AgentDeps, run_question
from agent.llm import provider_from_env
from agent.schemas import ResponseStatus
from data.imports import ImportInput, inspect_import, materialize

# Expectations come from counting the nine sample rows by hand, including the one open shipment.
CASES: tuple[tuple[str, str, ResponseStatus, tuple[str, ...], str | None], ...] = (
    ("count", "How many delivered orders were there in October 2026?", "answered", ("compute_metric",), "4"),
    ("compare", "Compare September and October delivery performance.", "answered", ("compare_periods",), "75"),
    (
        "investigate",
        "Why did shipment performance decline last month?",
        "answered",
        ("compare_periods", "explain_rate_change"),
        "50",
    ),
    ("regions", "Show the October 2026 late-delivery rate by region.", "answered", ("compute_metric",), "100"),
    ("categories", "Show the October 2026 on-time rate by category.", "answered", ("compute_metric",), "50"),
    ("trend", "Show the late-delivery rate trend over time.", "answered", ("compute_metric",), "25"),
    ("missing", "What was the average review score in October?", "not_supported", (), None),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run uncached with the configured model and its quota.")
    args = parser.parse_args()
    provider = provider_from_env(cache_dir=None) if args.live else None
    if args.live and provider is None:
        parser.error("Export the model API key and model configuration for the evaluation process.")
    source = Path(__file__).resolve().parents[1] / "ui" / "import-example.csv"
    preview, rows = inspect_import(ImportInput(csv_text=source.read_text(encoding="utf-8")))
    assert preview.profile and not preview.issues
    times: list[float] = []
    outcomes = []
    with TemporaryDirectory() as directory:
        db = Path(directory) / "orders.db"
        materialize(db, json.dumps([row.model_dump(mode="json") for row in rows]))
        deps = AgentDeps(db, provider=provider, data_window=preview.profile.window, import_profile=preview.profile)
        for identifier, question, status, tools, number in CASES:
            start = time.perf_counter()
            record = run_question(question, deps, f"import-eval-{identifier}")
            times.append(time.perf_counter() - start)
            response = record.response
            successful = {call.tool for call in record.tool_calls if call.ok}
            references = {reference for finding in response.findings for reference in finding.evidence}
            grounded = response.groundedness_score == 1 and not response.needs_human_review
            tool_match = set(tools) <= successful
            text = " ".join([response.summary, *(finding.claim for finding in response.findings)])
            counts_match = number is None or any(value == float(number) for value in _numbers(text))
            passed = response.status == status and tool_match and grounded and counts_match
            if status == "answered":
                passed = passed and bool(references)
            outcomes.append(
                {
                    "case": identifier,
                    "passed": passed,
                    "mode": response.mode,
                    "status": response.status,
                    "expected_tools_used": tool_match,
                    "expected_number_present": counts_match,
                    "grounded": grounded,
                    "unsupported_claim_flag": response.needs_human_review,
                    "tokens": response.usage.prompt_tokens + response.usage.completion_tokens,
                    "summary": response.summary,
                }
            )
    print(
        json.dumps(
            {
                "cases": outcomes,
                "passed": sum(item["passed"] for item in outcomes),
                "tokens": sum(item["tokens"] for item in outcomes),
                "latency_p50_seconds": round(statistics.median(times), 2),
                "latency_p95_seconds": round(sorted(times)[math.ceil(0.95 * len(times)) - 1], 2),
            },
            indent=2,
        )
    )
    return 0 if all(item["passed"] for item in outcomes) else 1


def _numbers(text: str) -> list[float]:
    import re

    return [float(value) for value in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", text)]


if __name__ == "__main__":
    raise SystemExit(main())
