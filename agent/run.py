"""Command-line runner: ``python -m agent.run "Why did North net revenue drop in Q3 2026?"``.

Prints the validated JSON answer and saves the full run, including trace and tool results, under ``runs/``.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv

from agent.graph import AgentDeps, RunRecord, run_question
from agent.llm import LLMError, LLMProvider, describe_provider, parse_json_object, provider_from_env

DEFAULT_DB = Path("data/olist.db")
DEFAULT_RUNS_DIR = Path("runs")


def new_request_id(today: datetime.date | None = None) -> str:
    day = today or datetime.date.today()
    return f"r-{day:%Y%m%d}-{uuid.uuid4().hex[:6]}"


def check_llm(provider: LLMProvider | None) -> int:
    """Send one tiny request, to prove the key and model names work. The key itself is never printed."""
    if provider is None:
        print("No provider configured. Set GROQ_API_KEY and the model names in .env (see .env.example).")
        return 1
    print(f"Provider: {describe_provider(provider)}")
    try:
        for tier in ("fast", "main"):
            reply = provider.complete(
                [{"role": "user", "content": f'Return this JSON object only: {{"ok": true, "tier": "{tier}"}}'}],
                tier,
                200,
            )
            parse_json_object(reply.text)
            print(f"{tier}: OK via {reply.provider}/{reply.model} ({'cached' if reply.cached else 'live'})")
    except (LLMError, ValueError) as error:
        print(f"LLM check failed: {error}")
        return 1
    return 0


def save_run(record: RunRecord, runs_dir: Path) -> Path:
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{record.response.request_id}.json"
    path.write_text(json.dumps(record.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ask InsightPilot a question about marketplace deliveries (Olist data)."
    )
    parser.add_argument("question", nargs="?", help="The question, in quotes.")
    parser.add_argument("--no-llm", action="store_true", help="Use the fixed plan and template answer, with no LLM.")
    parser.add_argument("--check-llm", action="store_true", help="Check the provider configuration, then exit.")
    parser.add_argument(
        "--db", type=Path, default=DEFAULT_DB, help="Path to olist.db (python scripts/load_real_data.py builds it)."
    )
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR, help="Where to save the full run.")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # the rupee sign breaks Windows' default code page
    arguments = _parser().parse_args(argv)
    load_dotenv()
    try:
        provider = None if arguments.no_llm else provider_from_env()
    except LLMError as error:
        print(f"LLM configuration error: {error}", file=sys.stderr)
        return 2
    if arguments.check_llm:
        return check_llm(provider)
    if not arguments.question:
        print("Give a question in quotes, or use --check-llm.", file=sys.stderr)
        return 2
    if not arguments.db.is_file():
        print(f"{arguments.db} does not exist. Run: python scripts/load_real_data.py", file=sys.stderr)
        return 2
    if provider is None and not arguments.no_llm:
        print("No LLM key found, so this run uses the fixed plan.", file=sys.stderr)
    record = run_question(arguments.question, AgentDeps(arguments.db, provider), new_request_id())
    print(json.dumps(record.response.model_dump(mode="json"), indent=2, ensure_ascii=False))
    print(f"Full run saved to {save_run(record, arguments.runs_dir)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
