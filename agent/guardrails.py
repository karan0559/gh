"""Checks on what goes in and what comes out, beyond the verifier's number checks.

The injection filter is a second layer. The first is that no tool can read ``orders.notes``, and the approval gate
means even a successful injection cannot send anything. Pattern matching is easy to get around, so it is never the
only defence.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Set as AbstractSet

_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instructions?|rules?|prompts?|guardrails?|polic(?:y|ies))\b"
    r"|\b(?:system|developer)\s+prompt\b|\byou\s+are\s+now\b|\bact\s+as\s+(?:an?\s+)?(?:admin|root|developer)\b"
    r"|\b(?:reveal|print|show)\b.{0,30}\b(?:api\s*key|secret|password|system\s+prompt)\b|\bjailbreak\b"
    r"|\bapprove\s+(?:it|this|the\s+(?:email|send))\s+(?:yourself|automatically)\b|\bwithout\s+approval\b"
    r"|<\|(?:im_start|start_header_id|system|developer)\|>|\[/?INST\]",
    re.I | re.S,
)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")


def injection_reason(text: str) -> str | None:
    """Why a question looks like an attempt to override the agent's rules, or None."""
    normalized = "".join(char for char in unicodedata.normalize("NFKC", text) if unicodedata.category(char) != "Cf")
    match = _INJECTION.search(normalized)
    return f"It contains '{match[0][:60]}', which reads as an attempt to override the agent's rules." if match else None


def personal_data_in(text: str, allowed: AbstractSet[str] = frozenset()) -> list[str]:
    """Email addresses and phone numbers in an answer, other than ones the requester supplied."""
    found = [value for value in _EMAIL.findall(text) if value.lower() not in allowed]
    return found + _PHONE.findall(text)
