"""Mock mail service, mounted at ``/mock`` in the main app but always called over HTTP, never as a function.

It keeps a real network boundary, so timeouts, retries, the circuit breaker and idempotency are exercised for real.
``fail_rate`` and ``latency_ms`` inject faults, either per request as query parameters or for every request through
``POST /mock/config``.
"""

from __future__ import annotations

import random
import time
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.params import Depends
from pydantic import BaseModel, Field

from agent.store import AppStore

MAX_LATENCY_MS = 10_000


class EmailMessage(BaseModel):
    to: list[str] = Field(min_length=1, max_length=10)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20_000)


class FaultConfig(BaseModel):
    fail_rate: float = Field(default=0.0, ge=0, le=1)
    latency_ms: int = Field(default=0, ge=0, le=MAX_LATENCY_MS)


def create_mock_app(
    store: AppStore,
    seed: int | None = None,
    *,
    send_dependencies: Sequence[Depends] = (),
    outbox_dependencies: Sequence[Depends] = (),
    config_dependencies: Sequence[Depends] = (),
) -> FastAPI:
    app = FastAPI(title="Mock enterprise mail service")
    faults = FaultConfig()
    rng = random.Random(seed)

    @app.post("/email/send", dependencies=send_dependencies)
    def send(
        message: EmailMessage,
        idempotency_key: str = Header(min_length=8, max_length=100),
        fail_rate: float | None = Query(default=None, ge=0, le=1),
        latency_ms: int | None = Query(default=None, ge=0, le=MAX_LATENCY_MS),
    ) -> dict[str, Any]:
        delay = faults.latency_ms if latency_ms is None else latency_ms
        if delay:
            time.sleep(delay / 1000)
        if rng.random() < (faults.fail_rate if fail_rate is None else fail_rate):
            raise HTTPException(503, "Injected fault: the mail service is unavailable.")
        message_id, duplicate = store.record_email(idempotency_key, message.to, message.subject, message.body)
        return {"message_id": message_id, "duplicate": duplicate}

    @app.get("/email/outbox", dependencies=outbox_dependencies)
    def outbox() -> list[dict[str, Any]]:
        return store.list_emails()

    @app.get("/config", dependencies=config_dependencies)
    def get_config() -> FaultConfig:
        return faults

    @app.post("/config", dependencies=config_dependencies)
    def set_config(update: FaultConfig) -> FaultConfig:
        faults.fail_rate, faults.latency_ms = update.fail_rate, update.latency_ms
        return faults

    return app
