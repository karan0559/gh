"""Signed browser sessions for the public demo."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

DEMO_COOKIE = "insightpilot_demo"
DEMO_SESSION_AGE = 7 * 24 * 60 * 60
Role = Literal["analyst", "approver"]
_FORMAT = re.compile(r"v1\.([0-9a-f]{32})\.(analyst|approver)\.([0-9]{1,12})\.([0-9a-f]{64})")


@dataclass(frozen=True)
class Access:
    role: Role
    demo_id: str | None = None
    evaluator: bool = False


class DemoSessions:
    def __init__(self, keys: Mapping[str, str], local_demo_keys: bool) -> None:
        # Both private keys are stable across deploys. Local demo keys are public, so use fresh entropy there.
        source = secrets.token_bytes(32) if local_demo_keys else "\0".join(keys[role] for role in sorted(keys)).encode()
        self._secret = hmac.digest(source, b"InsightPilot public demo session v1", hashlib.sha256)

    def _sign(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, role: Role, current: Access | None = None) -> str:
        workspace = (current.demo_id if current else None) or secrets.token_hex(16)
        expires = int(time.time()) + DEMO_SESSION_AGE
        payload = f"v1.{workspace}.{role}.{expires}"
        return f"{payload}.{self._sign(payload)}"

    def read(self, cookie: str) -> Access | None:
        match = _FORMAT.fullmatch(cookie)
        if match is None:
            return None
        workspace, role, expires, signature = match.groups()
        if int(expires) <= time.time() or not hmac.compare_digest(signature, self._sign(cookie.rsplit(".", 1)[0])):
            return None
        return Access("approver" if role == "approver" else "analyst", workspace)
