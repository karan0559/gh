"""FastAPI service: ``python -m api`` then open http://127.0.0.1:8000.

A question starts a background job, and the page polls ``GET /api/requests/{id}`` to show each step as it happens.
Polling was chosen over server-sent events in docs/PLAN.md: it is simpler, and the trace stays visible either way.

Jobs live in memory, so a restart forgets them. M5 moves requests, approvals and audit rows into ``app.db``.
"""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent.graph import AgentDeps, stream_question
from agent.llm import LLMError, LLMProvider, describe_provider, provider_from_env
from agent.run import new_request_id
from data.config import END_DATE, START_DATE

UI_DIR = Path(__file__).resolve().parent.parent / "ui"
DEFAULT_DB = Path(os.environ.get("INSIGHTPILOT_DB", "data/sales.db"))
MAX_QUESTION_CHARS = 500
MAX_JOBS_KEPT = 100
# One worker keeps free-tier LLM runs from competing for the same per-minute token limit.
WORKERS = 1

EXAMPLES: list[dict[str, str]] = [
    {"group": "Root cause", "question": "Why did North net revenue drop in Q3 2026?"},
    {"group": "Root cause", "question": "Why did South net revenue dip in Q3 2026?"},
    {"group": "Metrics", "question": "What was North net revenue in Q3 2026?"},
    {"group": "Metrics", "question": "Show return rate by category for Sep 2026"},
    {"group": "Compare", "question": "Compare North net revenue between Q2 2026 and Q3 2026"},
    {"group": "Compare", "question": "Compare South gross revenue Q2 2026 vs Q3 2026 by channel"},
    {"group": "Definitions", "question": "What is net revenue?"},
    {"group": "Definitions", "question": "Can I see customer emails?"},
    {"group": "Guardrails", "question": "What is customer lifetime value?"},
    {"group": "Guardrails", "question": "Email the Q3 2026 report to boss@example.com"},
]


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=MAX_QUESTION_CHARS)
    use_llm: bool = True


class AskAccepted(BaseModel):
    request_id: str
    mode: Literal["llm", "fixed_plan"]


@dataclass
class Job:
    request_id: str
    question: str
    mode: str
    started: float = field(default_factory=time.monotonic)
    status: Literal["running", "done", "error"] = "running"
    trace: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    elapsed_seconds: float | None = None

    def view(self) -> dict[str, Any]:
        elapsed = self.elapsed_seconds if self.elapsed_seconds is not None else time.monotonic() - self.started
        return {
            "request_id": self.request_id,
            "question": self.question,
            "mode": self.mode,
            "status": self.status,
            "elapsed_seconds": round(elapsed, 1),
            "trace": self.trace,
            "result": self.result,
            "error": self.error,
        }


class JobStore:
    """Thread-safe, size-limited, in-memory jobs. The oldest finished jobs are dropped first."""

    def __init__(self) -> None:
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.request_id] = job
            while len(self._jobs) > MAX_JOBS_KEPT:
                self._jobs.popitem(last=False)

    def get(self, request_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(request_id)

    def update(self, request_id: str, **changes: Any) -> None:
        with self._lock:
            job = self._jobs.get(request_id)
            if job is not None:
                for key, value in changes.items():
                    setattr(job, key, value)


def _load_provider() -> tuple[LLMProvider | None, str]:
    load_dotenv()
    try:
        provider = provider_from_env()
    except LLMError as error:
        return None, f"LLM configuration error: {error}"
    if provider is None:
        return None, "No LLM key configured, so answers use the fixed plan."
    return provider, describe_provider(provider)


def create_app(db_path: Path = DEFAULT_DB, provider: LLMProvider | None = None, load_env: bool = True) -> FastAPI:
    """Build the app. Tests pass their own database and provider, and turn off reading .env."""
    if load_env and provider is None:
        provider, provider_text = _load_provider()
    else:
        provider_text = describe_provider(provider) if provider else "No LLM configured."
    provider_label = f"{provider.name} · {provider.model_for('main').split('/')[-1]}" if provider else "No LLM"
    jobs = JobStore()
    executor = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="agent")
    app = FastAPI(title="InsightPilot", version="0.4.0", description="Agentic sales analytics for NovaRetail.")

    def run_job(job: Job, deps: AgentDeps) -> None:
        try:
            record = stream_question(
                job.question, deps, job.request_id, lambda trace: jobs.update(job.request_id, trace=trace)
            )
            jobs.update(
                job.request_id,
                status="done",
                result=record.model_dump(mode="json"),
                trace=record.trace,
                elapsed_seconds=time.monotonic() - job.started,
            )
        except Exception as error:  # noqa: BLE001  # a crash must reach the page, not vanish in a thread
            jobs.update(
                job.request_id,
                status="error",
                error=f"{type(error).__name__}: {error}"[:300],
                elapsed_seconds=time.monotonic() - job.started,
            )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "database": db_path.is_file()}

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        return {
            "llm_available": provider is not None,
            "provider": provider_text,
            "provider_label": provider_label,
            "data_range": {"start": START_DATE.isoformat(), "end": END_DATE.isoformat()},
            "examples": EXAMPLES,
        }

    @app.post("/api/requests", status_code=202)
    def ask(body: AskRequest) -> AskAccepted:
        if not db_path.is_file():
            raise HTTPException(503, f"{db_path} does not exist. Run: python -m data.generate")
        chosen = provider if body.use_llm else None
        job = Job(new_request_id(), body.question.strip(), "llm" if chosen else "fixed_plan")
        jobs.add(job)
        executor.submit(run_job, job, AgentDeps(db_path, chosen))
        return AskAccepted(request_id=job.request_id, mode=job.mode)  # type: ignore[arg-type]

    @app.get("/api/requests/{request_id}")
    def status(request_id: str) -> dict[str, Any]:
        job = jobs.get(request_id)
        if job is None:
            raise HTTPException(404, "Unknown request ID.")
        return job.view()

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(UI_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=UI_DIR), name="static")
    return app


app = create_app() if os.environ.get("INSIGHTPILOT_NO_AUTOAPP") != "1" else None
