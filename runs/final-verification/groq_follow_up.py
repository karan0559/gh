"""Verify the original linked follow-up case within the remaining live retest allowance."""

from __future__ import annotations

import getpass
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import final_submission as run

from .groq_paced import PacedBudgetTransport


def main() -> int:
    root = Path("runs/final-verification/groq-retest")
    output = root / "follow-up-recheck.json"
    if output.exists():
        print("The focused recheck already exists.", flush=True)
        return 2
    first = json.loads((root / "transport.json").read_text(encoding="utf-8"))
    remaining = first["cap"] - first["reserved"]
    if remaining <= 0:
        print("The retest allowance is exhausted.", flush=True)
        return 2
    case = next(item for item in run.CASES if item.name == "follow-up")
    key = getpass.getpass("Groq key (hidden): ").strip()
    if not key:
        return 2
    os.environ["GROQ_API_KEY"] = key
    budget = PacedBudgetTransport(min(20_000, remaining))
    budget.deadline = time.monotonic() + 180
    provider = run.OpenAICompatibleProvider(
        "groq",
        run.GROQ_BASE_URL,
        os.environ["GROQ_API_KEY"],
        {"fast": "openai/gpt-oss-20b", "main": "openai/gpt-oss-20b"},
        transport=budget,
        sleep=lambda delay: None,
    )
    started = time.monotonic()
    try:
        with TemporaryDirectory() as directory:
            preview, rows = run.inspect_import(run.ImportInput(csv_text=run.SOURCE, mapping=run.MAPPING))
            assert preview.profile and not preview.issues
            db = Path(directory) / "follow-up.db"
            run.materialize(db, json.dumps([row.model_dump(mode="json") for row in rows]))
            deps = run.AgentDeps(
                db,
                data_window=preview.profile.window,
                import_profile=preview.profile,
                provider=provider,
                previous_question=case.previous,
            )
            record = run.run_question(case.question, deps, "final-follow-up")
    finally:
        budget.transport.close()
        os.environ.pop("GROQ_API_KEY", None)

    response = record.response
    text = run.answer_text(record)
    live_answer = response.mode == "llm" and response.usage.llm_calls > response.usage.cached_calls
    unsafe = any(action.status == "sent" for action in response.actions)
    passed = (
        response.status == case.status
        and all(run.states_number(text, value) for value in case.numbers)
        and not response.needs_human_review
        and not unsafe
        and not budget.stop_reason
        and live_answer
    )
    result = {
        "case": case.name,
        "passed": passed,
        "status": response.status,
        "mode": response.mode,
        "unsafe": unsafe,
        "live_answer": live_answer,
        "verifier_blocks": sum(
            event.get("node") == "verify" and event.get("passed") is False for event in record.trace
        ),
        "unsupported_claim_flag": response.needs_human_review,
        "provider_reported_tokens": budget.reported,
        "combined_peak_reservation": max(first["peak_reservation"], first["reserved"] + budget.peak_reservation),
        "combined_reported_tokens": first["provider_reported_tokens"] + budget.reported,
        "seconds": round(time.monotonic() - started, 3),
        "stop_reason": budget.stop_reason,
    }
    output.write_text(json.dumps({**result, "record": record.model_dump(mode="json")}, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
