"""Run the frozen Groq evaluation with the existing free-tier pacing and a fresh cap."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import time
from pathlib import Path

import httpx

from eval import final_submission as run

from .groq_paced import PacedBudgetTransport


def main() -> int:
    output = Path("runs/final-verification/groq-retest")
    if output.exists():
        print("Retest output already exists. Preserving the previous run.", flush=True)
        return 2
    key = getpass.getpass("Groq key (hidden): ").strip()
    if not key:
        print("The Groq key is empty.", flush=True)
        return 2
    try:
        response = httpx.get(f"{run.GROQ_BASE_URL}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20.0)
    except httpx.HTTPError as error:
        print(f"Groq authentication check failed: {type(error).__name__}.", flush=True)
        return 2
    print(f"Groq models authentication check: HTTP {response.status_code}.", flush=True)
    if response.status_code != 200:
        return 2
    model = "openai/gpt-oss-20b"
    if model not in {entry["id"] for entry in response.json()["data"]}:
        print(f"Groq key has no access to {model}.", flush=True)
        return 2

    cap = 150_000
    used: list[PacedBudgetTransport] = []

    def transport(token_cap: int) -> PacedBudgetTransport:
        paced = PacedBudgetTransport(token_cap)
        used.append(paced)
        return paced

    run.BudgetTransport = transport
    os.environ["GROQ_API_KEY"] = key
    started = time.monotonic()
    try:
        return run.evaluate(argparse.Namespace(live=True, token_cap=cap, output=output))
    finally:
        os.environ.pop("GROQ_API_KEY", None)
        if used:
            budget = used[0]
            stats = {
                "cap": budget.cap,
                "peak_reservation": budget.peak_reservation,
                "reserved": budget.reserved,
                "provider_reported_tokens": budget.reported,
                "http_attempts": budget.http_attempts,
                "rate_rejections": budget.rate_rejections,
                "paced_wait_seconds": round(budget.wait_seconds, 2),
                "elapsed_seconds": round(time.monotonic() - started, 2),
            }
            output.mkdir(parents=True, exist_ok=True)
            (output / "transport.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
            print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
