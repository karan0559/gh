"""Local pacing wrapper for the frozen submission evaluation. The manifest and scoring stay untouched."""

from __future__ import annotations

import getpass
import json
import os
import sys
import time
from pathlib import Path

import httpx

from agent.llm import _retry_after_seconds
from eval import final_submission as run


class PacedBudgetTransport(run.BudgetTransport):
    def __init__(self, cap: int) -> None:
        super().__init__(cap)
        self.deadline = time.monotonic() + 12 * 60
        self.remaining_tokens: int | None = None
        self.remaining_at = 0.0
        self.tokens_per_minute = 8000
        self.wait_seconds = 0.0
        self.http_attempts = 0
        self.rate_rejections = 0
        self.peak_reservation = 0

    def stop(self, reason: str) -> httpx.Response:
        self.stop_reason = reason
        return httpx.Response(400, json={"error": {"message": reason}})

    def pause(self, delay: float) -> bool:
        if time.monotonic() + delay >= self.deadline:
            return False
        if delay >= 4:
            print(f"Groq free-tier pacing: waiting {delay:.1f}s", flush=True)
        if delay > 0:
            time.sleep(delay)
            self.wait_seconds += delay
        return True

    def manage_headers(self, response: httpx.Response) -> None:
        try:
            self.tokens_per_minute = int(response.headers["x-ratelimit-limit-tokens"])
            self.remaining_tokens = int(response.headers["x-ratelimit-remaining-tokens"])
            self.remaining_at = time.monotonic()
        except (KeyError, ValueError):
            self.remaining_tokens = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        max_output = int(json.loads(request.content)["max_tokens"])
        allowance = len(request.content) + 1024 + max_output
        if self.stop_reason or self.reserved + allowance > self.cap:
            return self.stop(self.stop_reason or "Evaluation token budget exhausted.")
        if time.monotonic() >= self.deadline:
            return self.stop("Paced evaluation time limit reached.")
        if self.remaining_tokens is not None:
            refill = max(1, self.tokens_per_minute) / 60
            estimate = min(self.tokens_per_minute, len(request.content) // 3 + max_output)
            available = self.remaining_tokens + (time.monotonic() - self.remaining_at) * refill
            if available < estimate and not self.pause((estimate - available) / refill + 0.5):
                return self.stop("Paced evaluation time limit reached.")

        for _ in range(4):
            if self.reserved + allowance > self.cap or time.monotonic() >= self.deadline:
                return self.stop("Paced evaluation budget or deadline reached.")
            self.reserved += allowance
            self.peak_reservation = max(self.peak_reservation, self.reserved)
            self.http_attempts += 1
            response = self.transport.handle_request(request)
            response.read()
            self.manage_headers(response)
            try:
                usage = response.json().get("usage") or {}
                reported = int(usage["prompt_tokens"]) + int(usage["completion_tokens"])
            except (AttributeError, KeyError, ValueError, TypeError):
                reported = None
            if reported is not None:
                self.reported += reported
                self.reserved += reported - allowance
                if reported > allowance or self.reserved > self.cap:
                    return self.stop("Provider-reported usage exceeded the preflight reservation.")

            if response.status_code == 429:
                self.rate_rejections += 1
                if reported is None:
                    self.reserved -= allowance  # Provider rejected this call before generation.
                delay = _retry_after_seconds(response)
                if delay > 65 or not self.pause(delay + 1):
                    return self.stop(f"Groq free-tier rate limit requires a wait of {delay:.1f}s.")
                continue
            if response.status_code in (401, 402, 403):
                return self.stop(f"Provider returned HTTP {response.status_code}. Evaluation stopped.")
            return response
        return self.stop("Groq rate-limited four successive attempts on the same request.")


def main() -> int:
    os.environ["GROQ_API_KEY"] = getpass.getpass("Groq key (hidden): ")
    used: list[PacedBudgetTransport] = []

    def transport(cap: int) -> PacedBudgetTransport:
        paced = PacedBudgetTransport(cap)
        used.append(paced)
        return paced

    run.BudgetTransport = transport
    output = Path("runs/final-verification/groq-paced")
    sys.argv = [sys.argv[0], "--live", "--token-cap", "99284", "--output", str(output)]
    try:
        return run.main()
    finally:
        if used:
            budget = used[0]
            output.mkdir(parents=True, exist_ok=True)
            stats = {
                "previous_reservation": 50716,
                "remaining_cap": budget.cap,
                "peak_total_reservation": 50716 + budget.peak_reservation,
                "paced_run_reserved": budget.reserved,
                "paced_run_reported": budget.reported,
                "http_attempts": budget.http_attempts,
                "rate_rejections": budget.rate_rejections,
                "paced_wait_seconds": round(budget.wait_seconds, 2),
            }
            (output / "transport.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
            print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    sys.exit(main())
