"""Prompts for the three LLM decisions. Kept short, because free-tier limits are counted in tokens per minute.

The system prompts live in ``agent/prompt_files/``, so a prompt change is a reviewable text diff.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agent import import_analysis
from agent.entities import Entities, NamedPeriod, without_email_addresses
from agent.registry import ToolCall, digest_call, tool_catalogue
from agent.verify import Problem

PROMPT_DIR = Path(__file__).resolve().parent / "prompt_files"
PROMPT_FILES = ("interpret.txt", "planning.txt", "planning_import.txt", "draft.txt")


def _load(name: str) -> str:
    """Read a prompt file. Universal newlines, so a Windows checkout with CRLF gives the same prompt."""
    return (PROMPT_DIR / name).read_text(encoding="utf-8").removesuffix("\n")


INTERPRET_SYSTEM = _load("interpret.txt")
_PLANNING_RULES = _load("planning.txt")  # a template: {catalogue} and {schema} are filled in per run
_IMPORT_PLANNING_RULES = _load("planning_import.txt")
DRAFT_SYSTEM = _load("draft.txt")
# Changes whenever any prompt text changes. Each trace records it, and the LLM cache is keyed on the text itself.
PROMPT_VERSION = hashlib.sha256("\0".join(_load(name) for name in PROMPT_FILES).encode("utf-8")).hexdigest()[:12]


def planning_system(schema: str, allowed: frozenset[str] | None = None) -> str:
    template = _IMPORT_PLANNING_RULES if allowed is not None else _PLANNING_RULES
    return template.format(catalogue=tool_catalogue(allowed), schema=schema)


def _period_fact(period: NamedPeriod | None) -> dict[str, str] | None:
    if period is None:
        return None
    return {"label": period.label, "start": period.start.isoformat(), "end": period.end.isoformat()}


def facts_block(intent: str, entities: Entities) -> str:
    """What code has established, including exact dates. A null period means it is outside the data."""
    facts: dict[str, Any] = {
        "intent": intent,
        "metric": entities.metric,
        "states": entities.states,
        "filters": entities.filters().model_dump(exclude_none=True),
        "group_by": entities.group_by,
        "target_period": _period_fact(entities.target),
        "baseline_period": _period_fact(entities.baseline),
        "same_period_last_year": _period_fact(entities.last_year_target),
        "baseline_last_year": _period_fact(entities.last_year_baseline),
        "sellers": entities.seller_ids,
        "min_delivered": entities.min_delivered,
        "asks_about_delivery_stage": entities.stage or None,
    }
    return json.dumps({key: value for key, value in facts.items() if value not in (None, [], {})}, ensure_ascii=False)


def documents_block(calls: Sequence[ToolCall]) -> str:
    parts = [digest_call(call) for call in calls if call.ok and call.tool == "lookup_glossary"]
    return "\n".join(parts) if parts else "none"


def results_block(calls: Sequence[ToolCall], include_documents: bool = False, *, uploaded: bool = False) -> str:
    aliases = import_analysis.group_aliases(calls) if uploaded else None
    parts = [digest_call(call, aliases) for call in calls if include_documents or call.tool != "lookup_glossary"]
    return "\n".join(parts) if parts else "none yet"


def interpret_user(question: str) -> str:
    return f"Question: {without_email_addresses(question)}"


def plan_user(question: str, intent: str, entities: Entities, calls: Sequence[ToolCall], steps_per_turn: int) -> str:
    return (
        f"{interpret_user(question)}\nFACTS: {facts_block(intent, entities)}\n"
        f"Documents:\n{documents_block(calls)}\n"
        f"Plan the first steps, at most {steps_per_turn}. Steps can run together if none needs another's result."
    )


def reflect_user(
    question: str,
    intent: str,
    entities: Entities,
    calls: Sequence[ToolCall],
    steps_per_turn: int,
    turns_left: int,
    calls_left: int,
) -> str:
    groups = "periods or groups" if entities.upload_dimensions is not None else "states or sellers"
    return (
        f"{interpret_user(question)}\nFACTS: {facts_block(intent, entities)}\n"
        f"Documents:\n{documents_block(calls)}\n"
        f"Results so far:\n{results_block(calls, uploaded=entities.upload_dimensions is not None)}\n"
        f"Budget: {turns_left} more turns and {calls_left} more tool calls.\n"
        "Reflect: is the question answered, did a step fail, is more evidence needed? In assessment, say what the "
        f"results show and what is still unchecked, naming specific {groups} from the results. "
        f"If more is needed, set done to false and give up to {steps_per_turn} steps that use those results. "
        "Fix a failed step only if the error can be fixed. Otherwise set done to true with no steps."
    )


def draft_user(
    question: str,
    intent: str,
    entities: Entities,
    calls: Sequence[ToolCall],
    problems: Sequence[Problem] = (),
) -> str:
    uploaded = entities.upload_dimensions is not None
    text = (
        f"{interpret_user(question)}\nFACTS: {facts_block(intent, entities)}\n"
        f"Assumptions to state: {entities.assumptions}\n"
        f"Results:\n{results_block(calls, include_documents=True, uploaded=uploaded)}"
    )
    if problems:
        listed = "; ".join(
            f"{problem.location}: {problem.kind}"
            if uploaded
            else f"{problem.location}: {problem.kind} '{problem.text}' is not in its evidence"
            for problem in problems
        )
        text += f"\nYour previous draft failed verification: {listed}. Remove or correct those items."
    return text
