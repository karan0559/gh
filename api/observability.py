"""Structured JSON logs that carry the request ID, plus the small helpers behind per-request metrics.

The request ID lives in a context variable holding a mutable object. Handlers run on copies of the context, but a
copy still points at the same object, so a handler can rebind the ID and the access-log line sees the change.
"""

from __future__ import annotations

import datetime
import json
import logging
import math
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

LOGGER = logging.getLogger("insightpilot")
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
TOKENS_PER_PRICE_UNIT = 1_000_000


@dataclass
class RequestContext:
    request_id: str


_context: ContextVar[RequestContext | None] = ContextVar("insightpilot_request", default=None)


def current_request_id() -> str | None:
    context = _context.get()
    return context.request_id if context else None


def bind_request_id(request_id: str) -> None:
    """Attach the current HTTP request to a run, so its log lines and response header carry the run's ID."""
    context = _context.get()
    if context is not None:
        context.request_id = request_id


@contextmanager
def request_context(request_id: str) -> Iterator[RequestContext]:
    context = RequestContext(request_id)
    token = _context.set(context)
    try:
        yield context
    finally:
        _context.reset(token)


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Every line has a ``request_id`` key, null outside any request."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.datetime.fromtimestamp(record.created, datetime.timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": current_request_id(),
        }
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Send everything, uvicorn's own lines included, to stdout as JSON."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # the middleware writes an access line with the request ID
    logging.getLogger("httpx").setLevel(logging.WARNING)


def log_event(event: str, **fields: Any) -> None:
    LOGGER.info(event, extra={"fields": fields})


def estimate_cost(prompt_tokens: int, completion_tokens: int, price_in: float, price_out: float) -> float:
    """Cost in USD. Prices are USD per million tokens, and both are 0 on the free tier."""
    return (prompt_tokens * price_in + completion_tokens * price_out) / TOKENS_PER_PRICE_UNIT


def cost_formula(price_in: float, price_out: float) -> str:
    return f"(prompt_tokens * {price_in} + completion_tokens * {price_out}) / {TOKENS_PER_PRICE_UNIT}"


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Nearest-rank percentile, so the result is always a latency that really happened."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(pct / 100 * len(ordered)) - 1, 0)]
