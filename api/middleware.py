"""ASGI middleware: the request ID and access log, the same-origin rule, and the request body size limit."""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, MutableMapping
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException

from api.observability import current_request_id, log_event, request_context

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]

SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
INTERNAL_PREFIX = "/mock"  # the agent's own calls to the mock service pass the run's ID along


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return None


async def _send_json(send: Send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode("ascii"))]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class ObservabilityMiddleware:
    """Gives every HTTP request an ID, returns it as ``X-Request-ID``, and writes one access-log line."""

    def __init__(self, app: App) -> None:
        self.app = app

    def _request_id(self, scope: Scope) -> str:
        inbound = _header(scope, b"x-request-id")
        if inbound and scope["path"].startswith(INTERNAL_PREFIX) and SAFE_ID.match(inbound):
            return inbound
        return f"h-{uuid.uuid4().hex[:12]}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                request_id = (current_request_id() or "").encode("latin-1")
                message["headers"] = [*message.get("headers", []), (b"x-request-id", request_id)]
            await send(message)

        with request_context(self._request_id(scope)):
            try:
                await self.app(scope, receive, send_with_id)
            finally:
                log_event(
                    "http_request",
                    method=scope["method"],
                    path=scope["path"],
                    status=status,
                    latency_ms=round((time.monotonic() - started) * 1000, 1),
                )


class OriginGuardMiddleware:
    """Refuses cross-origin browser requests. A request with no ``Origin`` header is not a cross-origin browser call."""

    def __init__(self, app: App, allowed_origins: Collection[str] = ()) -> None:
        self.app = app
        self.allowed_origins = set(allowed_origins)

    def _allowed(self, origin: str, host: str | None) -> bool:
        return origin in self.allowed_origins or urlsplit(origin).netloc == host

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        origin = _header(scope, b"origin") if scope["type"] == "http" else None
        if origin is not None and not self._allowed(origin, _header(scope, b"host")):
            await _send_json(send, 403, "Cross-origin requests are not allowed.")
            return
        await self.app(scope, receive, send)


class BodyLimitMiddleware:
    """Refuses bodies over the limit, whether they declare a length or are sent in chunks."""

    def __init__(self, app: App, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    @property
    def detail(self) -> str:
        return f"Request body is over the {self.max_bytes} byte limit."

    def _declared_too_large(self, scope: Scope) -> bool:
        declared = _header(scope, b"content-length")
        return declared is not None and declared.isdigit() and int(declared) > self.max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if self._declared_too_large(scope):
            await _send_json(send, 413, self.detail)
            return
        seen = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    raise HTTPException(413, self.detail)  # FastAPI re-raises this type while reading a body
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            response_started = response_started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except HTTPException as error:
            if error.status_code != 413 or response_started:
                raise
            await _send_json(send, 413, self.detail)
