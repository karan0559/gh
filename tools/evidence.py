"""Evidence IDs let every number in an answer be traced to the tool call that produced it."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def evidence_id(tool: str, payload: dict[str, Any]) -> str:
    """Return a stable ID, such as ``compute_metric#1a2b3c4d``, for this tool call and its arguments."""
    canonical = json.dumps(payload, sort_keys=True, default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{tool}#{digest[:8]}"
