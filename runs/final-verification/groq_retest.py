"""Run the frozen Groq evaluation with the existing free-tier pacing and a fresh cap."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx

from eval import final_submission as run

from .groq_paced import PacedBudgetTransport


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-cap", type=int, default=150_000)
    parser.add_argument("--output", type=Path, help="An unused directory. Defaults to a new directory per run.")
    args = parser.parse_args()
    if args.token_cap <= 0:
        parser.error("--token-cap must be positive.")
    if args.output is not None and args.output.exists():
        parser.error("Use a new output directory to preserve the existing evidence.")
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key and sys.stdin.isatty():
        key = getpass.getpass("Groq key (hidden): ").strip()
    if not key:
        print("Set GROQ_API_KEY in the process environment.", flush=True)
        return 2
    try:
        response = httpx.get(f"{run.GROQ_BASE_URL}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20.0)
    except httpx.HTTPError as error:
        print(f"Groq authentication check failed: {type(error).__name__}.", flush=True)
        return 2
    print(f"Groq models authentication check: HTTP {response.status_code}.", flush=True)
    if response.status_code != 200:
        return 2
    models = run.groq_models()
    missing = set(models.values()) - {entry["id"] for entry in response.json()["data"]}
    if missing:
        print(f"Groq key has no access to {', '.join(sorted(missing))}.", flush=True)
        return 2

    try:
        output = run.new_live_output(args.output)
    except FileExistsError:
        parser.error("Use a new output directory to preserve the existing evidence.")
    print(f"Live results: {output}, models: {models}, token cap: {args.token_cap}", flush=True)
    used: list[PacedBudgetTransport] = []

    def transport(token_cap: int) -> PacedBudgetTransport:
        paced = PacedBudgetTransport(token_cap)
        used.append(paced)
        return paced

    started = time.monotonic()
    try:
        with patch.object(run, "BudgetTransport", transport), patch.dict(os.environ, GROQ_API_KEY=key):
            return run.evaluate(argparse.Namespace(live=True, token_cap=args.token_cap, output=output))
    finally:
        if used:
            budget = used[0]
            stats = {
                "cap": budget.cap,
                "models": models,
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
