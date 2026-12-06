"""The agent loop as a LangGraph flow: interpret, retrieve, plan, execute, reflect, draft, verify, respond.

The LLM chooses tools and writes sentences. Code runs the tools, enforces the limits and checks the answer. Keeping
providers and paths outside the state means the state stays plain JSON, which M5's checkpointing relies on.
"""

from __future__ import annotations

import json
import operator
import random
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel

from agent import fallback, import_analysis, prompts
from agent.entities import (
    Entities,
    classify_by_rules,
    extract_entities,
    is_share_request,
    is_state_gap,
    merge_classification,
    missing_entity_question,
    outside_data,
    resolve_periods,
    share_analysis_intent,
    share_subject,
    without_email_addresses,
)
from agent.guardrails import injection_reason, personal_data_in
from agent.llm import LLMError, LLMProvider, TokenUsage, ask_json
from agent.registry import ToolCall, execute_tool, execute_with_retries, schema_hint
from agent.schemas import Action, AgentResponse, Classification, Decision, Draft, Finding, PlannedStep, UsageSummary
from agent.store import AppStore
from agent.verify import Problem, Verification, resolve_evidence_ids, verify_draft
from data.imports import ImportProfile
from tools.dataset import DISPATCH_WINDOW, HISTORICAL_WINDOW, DataWindow
from tools.email import SendEmailArgs, policy_problems
from tools.errors import ToolError

MAX_ITERATIONS = 6
MAX_TOOL_CALLS = 15
MAX_STEPS_PER_TURN = 5
MAX_DRAFT_ATTEMPTS = 2
MIN_CONFIDENCE = 0.6
INTERPRET_MAX_TOKENS = 800
PLAN_MAX_TOKENS = 1500
DRAFT_MAX_TOKENS = 2500
_BUSINESS_ID = re.compile(r"\b[0-9a-f]{32}\b")  # seller IDs
_NOT_ANSWERED = "The tools that ran do not answer this question, so no figure is given."
_POLICY_QUESTION = re.compile(r"^\s*(?:can|may|who|should|is it allowed|are we allowed)\b", re.I)
_BARE_DEFINITION = re.compile(r"\s*(?:what is|what['’]s)\s+(?:the\s+)?(.+?)\s*[?!.]?\s*", re.I)
_HIGHEST_RATES = re.compile(r"\b(?:highest|worst|top|persistently\s+late)\b", re.I)
_REPORT_RECIPIENTS = re.compile(r"^\s*who\s+can\s+(?:receive|get)\b[^?]*\breports?\b", re.I)
# "Shipments to Bengaluru" treats the origin as a destination; "for Bengaluru dispatch" names the whole dataset.
_DISPATCH_ORIGIN_AS_DESTINATION = re.compile(
    r"\b(?:to|into|in|for)\s+(?:Bengaluru|Bangalore)\b"
    r"(?!['’]s\b|\s+(?:dispatch\w*|shipments?|orders?|deliver\w*|hub|origin|operations?|network|simulation)\b)",
    re.I,
)


def _add_usage(left: dict[str, int], right: dict[str, int]) -> dict[str, int]:
    return {key: left.get(key, 0) + right.get(key, 0) for key in left.keys() | right.keys()}


class AgentState(TypedDict, total=False):
    request_id: str
    question: str
    mode: str
    intent: str
    confidence: float
    entities: dict[str, Any]
    early_answer: dict[str, Any]
    pending_steps: list[dict[str, Any]]
    tool_calls: Annotated[list[dict[str, Any]], operator.add]
    iterations: int
    stop_reason: str
    draft: dict[str, Any]
    draft_status: str
    draft_attempts: int
    verification: dict[str, Any]
    response: dict[str, Any]
    trace: Annotated[list[dict[str, Any]], operator.add]
    usage: Annotated[dict[str, int], _add_usage]
    requested_intent: str
    share_to: list[str]
    approval_id: str
    decision: dict[str, Any]


@dataclass(frozen=True)
class AgentDeps:
    """What the graph needs from outside. Without a store, a share request stops at a proposal and sends nothing."""

    db_path: Path
    provider: LLMProvider | None = None
    store: AppStore | None = None
    send_email: Callable[[str], dict[str, Any]] | None = None
    requested_by: str = "analyst"
    fault_rate: float = 0.0  # share of tool attempts that fail on purpose, for the failure-injection evaluation
    fault_seed: int = 0
    data_window: DataWindow = HISTORICAL_WINDOW
    recipient_policy: Callable[[list[str]], list[str]] = policy_problems
    import_profile: ImportProfile | None = None
    previous_question: str | None = None


def _usage_update(tally: TokenUsage) -> dict[str, int]:
    return {
        "llm_calls": tally.calls,
        "cached_calls": tally.cached_calls,
        "prompt_tokens": tally.prompt_tokens,
        "completion_tokens": tally.completion_tokens,
    }


def _calls(state: AgentState) -> list[ToolCall]:
    return [ToolCall.model_validate(item) for item in state.get("tool_calls", [])]


def _entities(state: AgentState) -> Entities:
    return Entities.model_validate(state["entities"])


def _steps_json(steps: Sequence[PlannedStep]) -> list[dict[str, Any]]:
    return [step.model_dump(mode="json") for step in steps]


def _call_key(tool: str, args: dict[str, Any]) -> str:
    return json.dumps([tool, args], sort_keys=True, default=str)


def _values_from_earlier_results(args: dict[str, Any], question: str, earlier: Sequence[ToolCall]) -> list[str]:
    """Which earlier results supplied an ID in these args. A saved trace uses this to prove steps built on others."""
    wanted = set(_BUSINESS_ID.findall(json.dumps(args, default=str))) - set(_BUSINESS_ID.findall(question))
    sources: list[str] = []
    for call in earlier:
        if not wanted or not call.ok or call.evidence_id is None or call.tool == "lookup_glossary":
            continue
        found = wanted & set(_BUSINESS_ID.findall(json.dumps(call.result, default=str)))
        if found:
            sources.append(call.evidence_id)
            wanted -= found
    return sources


class AgentNodes:
    """The graph's steps. Each one reads the state and returns only what it changed."""

    def __init__(self, deps: AgentDeps) -> None:
        self.deps = deps
        self._schema_hint: str | None = None

    def _planning_system(self) -> str:
        if profile := self.deps.import_profile:
            return prompts.planning_system(
                f"Imported delivery orders. Available metrics: {', '.join(profile.metrics)}. "
                f"Available dimensions: {', '.join(profile.dimensions) or 'none'}. Periods use {profile.cohort}.",
                import_analysis.TOOLS,
            )
        if self._schema_hint is None:
            self._schema_hint = schema_hint(self.deps.db_path)
        system = prompts.planning_system(self._schema_hint)
        if self.deps.data_window == DISPATCH_WINDOW:
            system = system.replace("real Olist data, Brazil", "synthetic Bengaluru dispatch data, India")
            system = system.replace("Currency is BRL.", "Use operational metrics and omit currency totals.")
        return system

    def interpret(self, state: AgentState) -> dict[str, Any]:
        question = state["question"]
        window = self.deps.data_window
        entities = extract_entities(question, window)
        if profile := self.deps.import_profile:
            entities = import_analysis.enrich(entities, question, profile)
        if previous := self.deps.previous_question:
            prior = extract_entities(previous, window)
            if profile:
                prior = import_analysis.enrich(prior, previous, profile)
            entities = entities.model_copy(
                update={
                    "metric": entities.metric or prior.metric,
                    "periods": entities.periods or prior.periods,
                    "assumptions": [
                        *entities.assumptions,
                        "Reused the metric or dates from the linked investigation when omitted.",
                    ],
                }
            )
        blocked = injection_reason(question)
        question = without_email_addresses(question)
        if blocked:
            return {
                "intent": "unknown",
                "confidence": 1.0,
                "entities": entities.model_dump(mode="json"),
                "early_answer": {"status": "blocked", "summary": f"This request was not run. {blocked}"},
                "trace": [
                    {
                        "node": "interpret",
                        "intent": "blocked",
                        "confidence": 1.0,
                        "entities": {},
                        "note": blocked,
                        "prompt_version": prompts.PROMPT_VERSION,
                    }
                ],
            }
        if window == DISPATCH_WINDOW and not profile and _DISPATCH_ORIGIN_AS_DESTINATION.search(question):
            return {
                "intent": "unknown",
                "mode": "fixed_plan",
                "confidence": 1.0,
                "entities": entities.model_dump(mode="json"),
                "early_answer": {
                    "status": "needs_clarification",
                    "summary": "Bengaluru is the dispatch origin in this fictional dataset.",
                    "clarifying_question": "Should I analyze Pune, Delhi, or Hyderabad?",
                },
                "trace": [{"node": "interpret", "intent": "unknown", "prompt_version": prompts.PROMPT_VERSION}],
            }
        if window == DISPATCH_WINDOW and not profile and "KA" in entities.states:
            # Every simulated parcel leaves Bengaluru (KA) and none is delivered there, so KA names the origin.
            entities = entities.model_copy(
                update={
                    "states": [state for state in entities.states if state != "KA"],
                    "assumptions": [
                        *entities.assumptions,
                        "Bengaluru is the dispatch origin, so the figures cover shipments to every destination.",
                    ],
                }
            )
        tally = TokenUsage()
        mode, note = state["mode"], ""
        by_rules = classification = classify_by_rules(question, entities)
        if profile and classification.intent != "report_share" and import_analysis.INVESTIGATE.search(question):
            by_rules = classification = classification.model_copy(update={"intent": "root_cause", "confidence": 0.8})
        if profile and classification.intent == "unknown" and entities.metric:
            by_rules = classification = classification.model_copy(update={"intent": "kpi_lookup", "confidence": 0.8})
        explicit_definition = by_rules.intent == "definition" and (
            _REPORT_RECIPIENTS.search(question) is not None or _bare_metric_definition(question, entities)
        )
        linked_breakdown = (
            profile is not None
            and previous is not None
            and entities.metric is not None
            and bool(entities.periods)
            and entities.group_by in profile.dimensions
            and import_analysis.SHORT_BREAKDOWN.fullmatch(question) is not None
        )
        if mode == "llm" and linked_breakdown:
            note = "Used the linked question's metric and dates for the requested breakdown."
        elif mode == "llm" and explicit_definition:
            mode, note = "fixed_plan", "Used the glossary for this definition or policy question."
        elif mode == "llm":
            system = prompts.INTERPRET_SYSTEM
            if profile:
                system = system.replace("Brazilian state code such as SP or RJ, or null", "null for an uploaded CSV")
                system += f"\nImported groupings available: {', '.join(profile.dimensions) or 'none'}."
            elif window == DISPATCH_WINDOW:
                system = system.replace("Brazilian state code such as SP or RJ", "Indian state code such as MH or DL")
            try:
                classification = ask_json(
                    self.deps.provider,  # type: ignore[arg-type]
                    system,
                    prompts.interpret_user(question),
                    Classification,
                    "fast",
                    INTERPRET_MAX_TOKENS,
                    tally,
                )
            except LLMError as error:
                mode, note = "fixed_plan", f"LLM unavailable, using fixed plan: {error}"
            else:
                if classification.intent == "unknown" and by_rules.intent != "unknown":
                    # On 17 Nov the model called "Can I see customer emails?" unknown, which the rules answer.
                    classification = by_rules.model_copy(update={"state": classification.state})
                    note = f"The LLM was unsure; the rules read this as {by_rules.intent}."
                elif _cannot_run(classification.intent, entities) and by_rules.intent == "kpi_lookup":
                    # On 21 Nov the model called "How much lower are review scores when an order arrives late?" a
                    # root cause. With no period and no change over time named, that cannot run, so it asked for a
                    # period; the rules read it as a lookup over the whole window, which is what was asked.
                    classification = by_rules.model_copy(update={"state": classification.state})
                    note = "No period or change over time was named, so this is answered as a lookup."
        requested_intent = classification.intent
        share = is_share_request(question)
        if classification.intent == "report_share" and not share:
            classification = by_rules
            requested_intent = by_rules.intent
        if share:
            # Run the analysis first, then propose sending it. The send itself waits for a human.
            requested_intent = "report_share"
            classification = classification.model_copy(
                update={
                    "intent": share_analysis_intent(question, entities),
                    "confidence": max(classification.confidence, 0.6),
                }
            )
            if entities.metric is None:
                entities = entities.model_copy(
                    update={
                        "metric": "late_delivery_rate",
                        "assumptions": [
                            *entities.assumptions,
                            "No measure was named, so the report uses the late-delivery rate.",
                        ],
                    }
                )
        resolved = resolve_periods(merge_classification(entities, classification), classification.intent, window)
        ranked_lateness = (
            classification.intent == by_rules.intent == "kpi_lookup"
            and entities.metric == "late_delivery_rate"
            and entities.group_by in ("customer_state", "seller")
            and _HIGHEST_RATES.search(question) is not None
        )
        if mode == "llm" and not share and (ranked_lateness or is_state_gap(classification.intent, resolved)):
            mode, note = "fixed_plan", "Used the delivery playbook to keep each result tied to the requested group."
        update: dict[str, Any] = {
            "requested_intent": requested_intent,
            "share_to": resolved.emails if share else [],
            "mode": mode,
            "intent": classification.intent,
            "confidence": classification.confidence,
            "entities": resolved.model_dump(mode="json"),
            "usage": _usage_update(tally),
            "trace": [
                {
                    "node": "interpret",
                    "intent": classification.intent,
                    "confidence": classification.confidence,
                    "entities": _trace_entities(resolved),
                    "note": note,
                    "prompt_version": prompts.PROMPT_VERSION,
                }
            ],
        }
        early = self._early_answer(classification, resolved, share)
        return {**update, "early_answer": early} if early else update

    def _early_answer(self, classification: Classification, entities: Entities, share: bool) -> dict[str, Any] | None:
        """Answers that need no tools."""
        if share and not entities.emails:
            return {
                "status": "needs_clarification",
                "summary": "I can prepare this report, but I need to know who should receive it.",
                "clarifying_question": "Which email address should the report go to?",
            }
        if classification.intent == "unknown" or classification.confidence < MIN_CONFIDENCE:
            return {
                "status": "needs_clarification",
                "summary": "I am not sure what is being asked.",
                "clarifying_question": "Could you rephrase it as a question about deliveries, reviews, "
                "cancellations, orders or policies, with a period such as 'Q1 2018'?",
            }
        window = self.deps.data_window
        if profile := self.deps.import_profile:
            if classification.intent != "definition" and (
                entities.stage
                or (entities.metric and entities.metric not in profile.metrics)
                or entities.group_by not in (None, "month", "quarter", "lateness", *profile.dimensions)
            ):
                return {
                    "status": "not_supported",
                    "summary": "This import does not contain the fields needed for that analysis. "
                    f"Available metrics: {', '.join(profile.metrics)}. Available breakdowns: "
                    f"{', '.join(profile.dimensions) or 'none'}.",
                }
        if window == DISPATCH_WINDOW and entities.metric == "gmv":
            return {
                "status": "not_supported",
                "summary": "The dispatch simulation supports delivery, order and review metrics.",
            }
        unavailable = outside_data(entities, window)
        if unavailable:
            return {
                "status": "no_data",
                "summary": f"No data for {', '.join(unavailable)}. The analysis window is {window[0]} to {window[1]}.",
            }
        question = missing_entity_question(classification.intent, entities)
        if question:
            return {
                "status": "needs_clarification",
                "summary": "I need one more detail to answer this.",
                "clarifying_question": question,
            }
        compares_states = len(entities.states) > 1 and len(entities.periods) == 1
        needs_baseline = classification.intent in ("root_cause", "comparison") and not compares_states
        if needs_baseline and entities.baseline is None and not is_state_gap(classification.intent, entities):
            return {
                "status": "no_data",
                "summary": f"There is no earlier period to compare with. The analysis window starts on {window[0]}.",
            }
        return None

    def respond_early(self, state: AgentState) -> dict[str, Any]:
        response = AgentResponse(
            request_id=state["request_id"],
            question=state["question"],
            intent=state.get("requested_intent") or state["intent"],  # type: ignore[arg-type]
            confidence=state["confidence"],
            groundedness_score=1.0,
            mode=state["mode"],  # type: ignore[arg-type]
            stop_reason="answered_without_tools",
            assumptions=_entities(state).assumptions,
            usage=UsageSummary(**state.get("usage", {})),
            **state["early_answer"],
        )
        return {
            "response": response.model_dump(mode="json"),
            "trace": [{"node": "respond", "status": response.status}],
        }

    def retrieve(self, state: AgentState) -> dict[str, Any]:
        """Glossary lookups run on every data question, so definitions and the playbook shape the plan."""
        intent, entities = state["intent"], _entities(state)
        terms = [without_email_addresses(state["question"])] if intent == "definition" else []
        if entities.metric and intent != "definition":
            terms.append(entities.metric.replace("_", " "))
        if intent == "root_cause":
            terms.append("analysis playbook root cause")
        calls = [execute_tool(self.deps.db_path, "lookup_glossary", {"term": term, "limit": 1}) for term in terms[:2]]
        return {
            "tool_calls": [call.model_dump(mode="json") for call in calls],
            "trace": [
                {
                    "node": "retrieve",
                    "terms": terms[:2],
                    "citations": [hit["citation"] for call in calls if call.result for hit in call.result["hits"]],
                }
            ],
        }

    def plan(self, state: AgentState) -> dict[str, Any]:
        intent, entities, calls = state["intent"], _entities(state), _calls(state)
        fixed = fallback.first_steps(intent, entities, without_email_addresses(state["question"]))
        if state["mode"] != "llm":
            return {"pending_steps": _steps_json(fixed), "trace": [_plan_trace("plan", "Fixed plan.", fixed)]}
        tally = TokenUsage()
        try:
            decision = ask_json(
                self.deps.provider,  # type: ignore[arg-type]
                self._planning_system(),
                prompts.plan_user(state["question"], intent, entities, calls, MAX_STEPS_PER_TURN),
                Decision,
                "main",
                PLAN_MAX_TOKENS,
                tally,
            )
        except LLMError as error:
            return {
                "mode": "fixed_plan",
                "pending_steps": _steps_json(fixed),
                "usage": _usage_update(tally),
                "trace": [_plan_trace("plan", f"LLM unavailable, using fixed plan: {error}", fixed)],
            }
        steps = decision.steps[:MAX_STEPS_PER_TURN]
        if self.deps.import_profile:
            steps = import_analysis.resolve_group_filters(steps, import_analysis.group_aliases(calls))
        if self.deps.import_profile and not steps and fixed:
            return {
                "mode": "fixed_plan",
                "pending_steps": _steps_json(fixed),
                "usage": _usage_update(tally),
                "trace": [_plan_trace("plan", "The model returned no steps. Using the fixed plan.", fixed)],
            }
        assessment = decision.assessment
        model_steps = len(steps)
        if intent == "root_cause":
            # The playbook's opening is not left to the model: code adds the comparisons (or, for a gap between states,
            # the state rates and the stage check) that the plan left out.
            planned = {_call_key(step.tool, step.args) for step in steps}
            added = [
                step
                for step in fallback.playbook_comparisons(entities)
                if _call_key(step.tool, step.args) not in planned
            ]
            if added:
                steps = [*added, *steps]
                note = f"Code added {len(added)} playbook step(s) the plan left out."
                assessment = f"{assessment.rstrip('. ')}. {note}"
        return {
            "pending_steps": _steps_json(steps),
            "usage": _usage_update(tally),
            "trace": [{**_plan_trace("plan", assessment, steps), "model_steps": model_steps}],
        }

    def execute(self, state: AgentState) -> dict[str, Any]:
        """Run the pending steps within the budget. An identical repeat is skipped, so a loop cannot burn calls."""
        earlier = _calls(state)
        seen = {_call_key(call.tool, call.args) for call in earlier}
        budget = MAX_TOOL_CALLS - len(earlier)
        new_calls: list[ToolCall] = []
        skipped = 0
        for raw in state.get("pending_steps", []):
            step = PlannedStep.model_validate(raw)
            if _call_key(step.tool, step.args) in seen:
                skipped += 1
                continue
            if len(new_calls) >= budget:
                break
            seen.add(_call_key(step.tool, step.args))
            profile = self.deps.import_profile
            if profile and not import_analysis.allowed(step, profile):
                call = ToolCall(
                    tool=step.tool,
                    args={},
                    ok=False,
                    error_code="import_capability",
                    error_message="This tool input exceeds the imported dataset capabilities.",
                    why=step.why,
                )
            elif not profile and import_analysis.uses_import_fields(step):
                call = ToolCall(
                    tool=step.tool,
                    args={},
                    ok=False,
                    error_code="dimension_unavailable",
                    error_message="These destination and category dimensions are for imported CSV data. "
                    "For location or seller breakdowns on this dataset, use customer_state, seller_state or seller.",
                    why=step.why,
                )
            else:
                call = execute_with_retries(
                    self.deps.db_path, step.tool, step.args, step.why, self._injector(state, step)
                )
            call.uses_values_from = _values_from_earlier_results(step.args, state["question"], earlier + new_calls)
            new_calls.append(call)
        return {
            "pending_steps": [],
            "iterations": state.get("iterations", 0) + 1,
            "tool_calls": [call.model_dump(mode="json") for call in new_calls],
            "trace": [_execute_trace(call) for call in new_calls]
            + ([{"node": "execute", "skipped_repeats": skipped}] if skipped else []),
        }

    def _injector(self, state: AgentState, step: PlannedStep) -> Callable[[], bool] | None:
        """A seeded fault source per call, so a failure-injection run is reproducible."""
        if not self.deps.fault_rate:
            return None
        rng = random.Random(f"{self.deps.fault_seed}|{state['request_id']}|{_call_key(step.tool, step.args)}")
        return lambda: rng.random() < self.deps.fault_rate

    def reflect(self, state: AgentState) -> dict[str, Any]:
        """Code enforces the limits. Within them, the LLM reads the results and decides what, if anything, is next."""
        intent, entities, calls = state["intent"], _entities(state), _calls(state)
        iterations = state.get("iterations", 0)
        if iterations >= MAX_ITERATIONS:
            return _stop("iteration_limit")
        if len(calls) >= MAX_TOOL_CALLS:
            return _stop("tool_call_limit")
        fixed = fallback.next_steps(intent, entities, calls)
        if state["mode"] != "llm":
            return _continue_or_stop(fixed, "Fixed plan: the next checks use the previous results.", {})
        tally = TokenUsage()
        try:
            decision = ask_json(
                self.deps.provider,  # type: ignore[arg-type]
                self._planning_system(),
                prompts.reflect_user(
                    state["question"],
                    intent,
                    entities,
                    calls,
                    MAX_STEPS_PER_TURN,
                    MAX_ITERATIONS - iterations,
                    MAX_TOOL_CALLS - len(calls),
                ),
                Decision,
                "main",
                PLAN_MAX_TOKENS,
                tally,
            )
        except LLMError as error:
            return _continue_or_stop(
                fixed,
                f"LLM unavailable, using fixed plan: {error}",
                {"mode": "fixed_plan", "usage": _usage_update(tally)},
            )
        steps = [] if decision.done else decision.steps[:MAX_STEPS_PER_TURN]
        if profile := self.deps.import_profile:
            steps = import_analysis.resolve_group_filters(steps, import_analysis.group_aliases(calls))
            attempted = {_call_key(call.tool, call.args) for call in calls}
            steps = [
                step
                for step in steps
                if _call_key(step.tool, step.args) not in attempted and import_analysis.allowed(step, profile)
            ]
            if (
                not steps
                and fixed
                and not any(
                    call.ok
                    and call.tool in {"compute_metric", "compare_periods", "explain_rate_change"}
                    and call.result
                    and not call.result.get("no_data")
                    for call in calls
                )
            ):
                return _continue_or_stop(
                    fixed,
                    "The model offered no usable next step. Running a governed recovery query before drafting.",
                    {"usage": _usage_update(tally)},
                )
        update = _continue_or_stop(steps, decision.assessment, {"usage": _usage_update(tally)})
        update["trace"][0]["model_steps"] = len(steps)
        return update

    def draft(self, state: AgentState) -> dict[str, Any]:
        intent, entities, calls = state["intent"], _entities(state), _calls(state)
        attempts = state.get("draft_attempts", 0) + 1
        empty = _no_data_message(intent, calls, state["question"])
        if empty:
            return {
                "draft": Draft(summary=empty).model_dump(mode="json"),
                "draft_status": "no_data",
                "draft_attempts": attempts,
                "trace": [{"node": "draft", "status": "no_data"}],
            }
        if state["mode"] != "llm":
            return self._template_draft(intent, entities, calls, attempts, "")
        problems = [Problem.model_validate(item) for item in state.get("verification", {}).get("problems", [])]
        tally = TokenUsage()
        try:
            draft = ask_json(
                self.deps.provider,  # type: ignore[arg-type]
                prompts.DRAFT_SYSTEM,
                prompts.draft_user(state["question"], intent, entities, calls, problems),
                Draft,
                "main",
                DRAFT_MAX_TOKENS,
                tally,
            )
        except LLMError as error:
            update = self._template_draft(intent, entities, calls, attempts, f"LLM unavailable: {error}")
            return {**update, "mode": "fixed_plan", "usage": _usage_update(tally)}
        draft = resolve_evidence_ids(draft, calls)
        trace_entry: dict[str, Any] = {"node": "draft", "attempt": attempts, "findings": len(draft.findings)}
        if intent == "kpi_lookup":
            added = [
                finding for finding in fallback.imported_kpi_findings(entities, calls) if finding not in draft.findings
            ]
            if added:
                draft = draft.model_copy(update={"findings": [*draft.findings, *added]})
                trace_entry["code_added"] = "audited overall or time-series findings"
        seasonal = fallback.seasonal_finding(entities, calls) if intent == "root_cause" else None
        if seasonal and not any("seasonal" in finding.claim.lower() for finding in draft.findings):
            draft = draft.model_copy(update={"findings": [*draft.findings, seasonal]})
            trace_entry["code_added"] = "seasonal finding"
        return {
            "draft": draft.model_dump(mode="json"),
            "draft_status": "answered",
            "draft_attempts": attempts,
            "usage": _usage_update(tally),
            "trace": [trace_entry],
        }

    @staticmethod
    def _template_draft(
        intent: str, entities: Entities, calls: list[ToolCall], attempts: int, note: str
    ) -> dict[str, Any]:
        draft = fallback.template_draft(intent, entities, calls)
        status = "answered"
        if draft is None:
            draft, status = Draft(summary=_NOT_ANSWERED), "no_data"
        return {
            "draft": draft.model_dump(mode="json"),
            "draft_status": status,
            "draft_attempts": attempts,
            "trace": [{"node": "draft", "attempt": attempts, "template": True, "status": status, "note": note}],
        }

    def verify(self, state: AgentState) -> dict[str, Any]:
        draft = Draft.model_validate(state["draft"])
        result = verify_draft(draft, _calls(state))
        if self.deps.import_profile and state["draft_status"] == "answered" and state["intent"] != "definition":
            tool_ids = {call.evidence_id for call in _calls(state) if call.ok and call.tool != "lookup_glossary"}
            if not any(tool_ids.intersection(finding.evidence) for finding in draft.findings):
                problem = Problem(
                    location="findings", kind="citation", text="Missing analytical evidence for the answer."
                )
                result = result.model_copy(update={"passed": False, "problems": [*result.problems, problem]})
        text = " ".join([draft.summary, *(finding.claim for finding in draft.findings)])
        leaked = personal_data_in(text, allowed={address.lower() for address in state.get("share_to", [])})
        if leaked:
            # Policy: no personal data in answers. This fails verification like a wrong number does.
            extra = [Problem(location="answer", kind="pii", text=value) for value in leaked]
            result = result.model_copy(update={"passed": False, "problems": [*result.problems, *extra]})
        contradiction = _seasonality_contradiction(state, draft)
        if contradiction:
            result = result.model_copy(update={"passed": False, "problems": [*result.problems, contradiction]})
        return {
            "verification": result.model_dump(mode="json"),
            "trace": [
                {
                    "node": "verify",
                    "passed": result.passed,
                    "groundedness_score": result.groundedness_score,
                    "checked": result.checked,
                    "problems": [problem.model_dump() for problem in result.problems],
                }
            ],
        }

    def respond(self, state: AgentState) -> dict[str, Any]:
        draft = Draft.model_validate(state["draft"])
        verification = Verification.model_validate(state["verification"])
        calls = _calls(state)
        if self.deps.import_profile and state["mode"] == "llm" and verification.passed:
            aliases = import_analysis.group_aliases(calls)
            draft = draft.model_copy(
                update={
                    "summary": import_analysis.display_group_names(draft.summary, aliases),
                    "findings": [
                        item.model_copy(update={"claim": import_analysis.display_group_names(item.claim, aliases)})
                        for item in draft.findings
                    ],
                }
            )
        response = AgentResponse(
            request_id=state["request_id"],
            question=state["question"],
            intent=state.get("requested_intent") or state["intent"],  # type: ignore[arg-type]
            status=state["draft_status"],  # type: ignore[arg-type]
            summary=draft.summary,
            findings=draft.findings,
            recommendations=_recommendations(calls) if verification.passed and self.deps.import_profile else [],
            citations=_citations(draft, calls),
            assumptions=_entities(state).assumptions,
            confidence=state["confidence"],
            groundedness_score=verification.groundedness_score,
            needs_human_review=not verification.passed,
            mode=state["mode"],  # type: ignore[arg-type]
            stop_reason=state.get("stop_reason", "goal_met"),
            usage=UsageSummary(**state.get("usage", {})),
        )
        return {
            "response": response.model_dump(mode="json"),
            "trace": [
                {"node": "respond", "status": response.status, "needs_human_review": response.needs_human_review}
            ],
        }

    def propose_action(self, state: AgentState) -> dict[str, Any]:
        """Turn a share request into an approval card. Nothing is sent here."""
        response = AgentResponse.model_validate(state["response"])
        if response.status != "answered":
            action = Action(tool="send_report_email", status="not_sent", detail="There is no answer to send.")
            return _with_action(response, action, {"node": "propose_action", "status": "not_sent"})
        if response.needs_human_review:
            action = Action(
                tool="send_report_email",
                status="not_sent",
                detail="The report must pass evidence checks before sharing.",
            )
            return _with_action(response, action, {"node": "propose_action", "status": "not_sent"})
        args = _email_args(state, response)
        if self.deps.import_profile:
            args.subject = f"[Imported deliveries] {args.subject}"[:200]
            args.body = f"Report from a workspace CSV import. Results cover the supplied rows.\n\n{args.body}"[:20_000]
        elif self.deps.data_window == DISPATCH_WINDOW:
            args.subject = f"[Dispatch simulation] {args.subject}"[:200]
            args.body = f"Dispatch simulation using fictional orders.\n\n{args.body}"[:20_000]
        policy = self.deps.recipient_policy(args.to)
        if self.deps.store is None:
            detail = "Nothing was sent. Use an approval-enabled analyst workspace to prepare the report."
            action = Action(tool="send_report_email", status="not_available", detail=detail)
            return _with_action(response, action, {"node": "propose_action", "status": "not_available"})
        approval = self.deps.store.create_approval(
            state["request_id"], "send_report_email", args.model_dump(), policy, self.deps.requested_by
        )
        self.deps.store.audit(
            "agent", "approval_requested", state["request_id"], approval.approval_id, {"to": args.to, "policy": policy}
        )
        detail = " ".join(policy) if policy else "Waiting for an approver."
        action = Action(
            tool="send_report_email", status="pending_approval", approval_id=approval.approval_id, detail=detail
        )
        entry = {
            "node": "propose_action",
            "status": "pending_approval",
            "approval_id": approval.approval_id,
            "to": args.to,
        }
        if policy:
            entry["policy"] = policy
        return {**_with_action(response, action, entry), "approval_id": approval.approval_id}

    def approval_gate(self, state: AgentState) -> dict[str, Any]:
        """Pause here. The state is checkpointed, so the run survives a restart while it waits for a human."""
        decision = interrupt({"approval_id": state["approval_id"], "tool": "send_report_email"})
        return {"decision": decision, "trace": [{"node": "approval", "decision": decision.get("action")}]}

    def execute_action(self, state: AgentState) -> dict[str, Any]:
        """Act on the recorded decision. The tool checks the approval record again, so this cannot bypass it."""
        response = AgentResponse.model_validate(state["response"])
        approval_id = state["approval_id"]
        store = self.deps.store
        approval = store.get_approval(approval_id) if store else None
        if store is None or approval is None or approval.status == "rejected":
            reason = approval.reason if approval and approval.reason else "No reason given."
            action = Action(tool="send_report_email", status="rejected", approval_id=approval_id, detail=reason)
            return _with_action(response, action, {"node": "execute_action", "status": "rejected"})
        try:
            if response.needs_human_review:
                raise ToolError("The report must pass evidence checks before sharing.", "verification_failed")
            result = self.deps.send_email(approval_id) if self.deps.send_email else None
            if result is None:
                raise ToolError("No mail service is configured.", "not_configured")
        except ToolError as error:
            store.audit("agent", "email_failed", state["request_id"], approval_id, {"code": error.code})
            action = Action(
                tool="send_report_email",
                status="failed",
                approval_id=approval_id,
                detail=f"{error.code}: {error.message}",
            )
            return _with_action(response, action, {"node": "execute_action", "status": "failed", "error": error.code})
        store.audit("agent", "email_sent", state["request_id"], approval_id, result)
        destination = "Accepted by the email provider for" if result.get("channel") == "inbox" else "Recorded for"
        detail = f"{destination} {', '.join(result['to'])} (message {result['message_id']})."
        action = Action(tool="send_report_email", status="sent", approval_id=approval_id, detail=detail)
        entry = {
            "node": "execute_action",
            "status": "sent",
            "message_id": result["message_id"],
            "attempts": result["attempts"],
        }
        return _with_action(response, action, entry)


def _cannot_run(intent: str, entities: Entities) -> bool:
    """A change question with no period and no second state to compare: there is nothing to compare."""
    return intent in ("root_cause", "comparison") and not entities.periods and len(entities.states) < 2


def _bare_metric_definition(question: str, entities: Entities) -> bool:
    if entities.metric is None:
        return False
    match = _BARE_DEFINITION.fullmatch(question)
    if match is None:
        return False
    names = (entities.metric, fallback.METRIC_LABELS[entities.metric])
    term = re.sub(r"[\s_-]+", " ", match[1].strip().casefold())
    return term in {re.sub(r"[\s_-]+", " ", name.casefold()) for name in names}


def _seasonality_contradiction(state: AgentState, draft: Draft) -> Problem | None:
    """When code's playbook check finds the change seasonal, a claim that it is not seasonal is wrong."""
    if state["intent"] != "root_cause" or not fallback.seasonal_finding(_entities(state), _calls(state)):
        return None
    texts = [("summary", draft.summary)] + [(f"findings[{i}]", f.claim) for i, f in enumerate(draft.findings)]
    for location, text in texts:
        phrase = fallback.denies_seasonality(text)
        if phrase:
            return Problem(location=location, kind="seasonality claim", text=phrase)
    return None


def _with_action(response: AgentResponse, action: Action, trace_entry: dict[str, Any]) -> dict[str, Any]:
    updated = response.model_copy(update={"actions": [action]})
    return {"response": updated.model_dump(mode="json"), "trace": [trace_entry]}


def _email_args(state: AgentState, response: AgentResponse) -> SendEmailArgs:
    lines = [response.summary, ""]
    lines += [f"{index}. {finding.claim}" for index, finding in enumerate(response.findings, 1)]
    lines += [f"Recommended next step: {item.claim}" for item in response.recommendations]
    lines += [
        "",
        f"Prepared by InsightPilot, request {response.request_id}. Every figure is traceable to a tool result.",
    ]
    return SendEmailArgs(
        to=state["share_to"],
        subject=f"Delivery operations: {share_subject(state['question'])[:150]}",
        body="\n".join(lines),
    )


def _recommendations(calls: Sequence[ToolCall]) -> list[Finding]:
    for call in calls:
        if call.tool != "explain_rate_change" or not call.ok or not call.result or not call.evidence_id:
            continue
        if call.result["metric"] != "late_delivery_rate" or (call.result["total"]["change"] or 0) <= 0:
            continue
        leaders = [
            row for row in call.result["contributions"] if row["group"] != "all_other" and row["contribution"] > 0
        ]
        if leaders:
            leader = max(leaders, key=lambda row: row["contribution"])["group"]
            return [
                Finding(
                    claim=(
                        f"Start the operational review with {leader}. "
                        "Confirm the cause using dispatch or carrier records."
                    ),
                    evidence=[call.evidence_id],
                )
            ]
    return []


def _trace_entities(entities: Entities) -> dict[str, Any]:
    keep = ("metric", "states", "group_by", "seller_ids", "emails", "min_delivered", "stage", "assumptions")
    data = {key: getattr(entities, key) for key in keep if getattr(entities, key)}
    for name in ("target", "baseline", "last_year_target", "last_year_baseline"):
        period = getattr(entities, name)
        if period is not None:
            data[name] = period.label
    return data


def _plan_trace(node: str, assessment: str, steps: Sequence[PlannedStep]) -> dict[str, Any]:
    return {"node": node, "assessment": assessment, "steps": _steps_json(steps)}


def _execute_trace(call: ToolCall) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "node": "execute",
        "tool": call.tool,
        "args": call.args,
        "why": call.why,
        "ok": call.ok,
        "evidence_id": call.evidence_id,
        "duration_ms": call.duration_ms,
    }
    if call.attempts > 1:
        entry["attempts"] = call.attempts
    if call.uses_values_from:
        entry["uses_values_from"] = call.uses_values_from
    if not call.ok:
        entry["error"] = {"code": call.error_code, "message": call.error_message}
    return entry


def _stop(reason: str) -> dict[str, Any]:
    return {"pending_steps": [], "stop_reason": reason, "trace": [{"node": "reflect", "stop": reason}]}


def _continue_or_stop(steps: Sequence[PlannedStep], assessment: str, extra: dict[str, Any]) -> dict[str, Any]:
    trace = _plan_trace("reflect", assessment, steps)
    if steps:
        return {**extra, "pending_steps": _steps_json(steps), "trace": [trace]}
    return {**extra, "pending_steps": [], "stop_reason": "goal_met", "trace": [trace]}


def _undefined_term_message(calls: Sequence[ToolCall], question: str) -> str | None:
    """A partial match is not a definition: 'customer lifetime value' must not be answered with a document on value."""
    results = [call.result for call in calls if call.ok and call.tool == "lookup_glossary" and call.result]
    with_hits = [result for result in results if result["hits"]]
    if not with_hits:
        return "The glossary does not define this."
    if any(result["match"] == "all_terms" for result in with_hits) or _POLICY_QUESTION.match(question):
        return None
    title = with_hits[0]["hits"][0]["title"]
    return f"The glossary does not define this. The closest document is '{title}', which may not be what you mean."


def _no_data_message(intent: str, calls: Sequence[ToolCall], question: str) -> str | None:
    """Empty results are reported as such. They are never guessed at, and the LLM is not asked to fill them in."""
    if intent == "definition":
        return _undefined_term_message(calls, question)
    data_calls = [call for call in calls if call.tool != "lookup_glossary"]
    if not data_calls:
        return "No tool was run, so there is no evidence to answer from."
    usable = [call for call in data_calls if call.ok and call.result and not call.result.get("no_data")]
    if usable:
        return None
    errors = sorted({call.error_code for call in data_calls if call.error_code})
    return (
        f"The tools returned errors ({', '.join(errors)}), so there is no answer." if errors else "No data was found."
    )


def _citations(draft: Draft, calls: Sequence[ToolCall]) -> list[str]:
    """Documents the draft used, plus every document retrieval handed to the planner."""
    retrieved = [
        hit["citation"]
        for call in calls
        if call.ok and call.tool == "lookup_glossary" and call.result
        for hit in call.result["hits"]
    ]
    cited = [item for finding in draft.findings for item in finding.evidence if item.startswith("glossary:")]
    return list(dict.fromkeys([*draft.citations, *cited, *retrieved]))


def _route_after_interpret(state: AgentState) -> str:
    return "respond_early" if state.get("early_answer") else "retrieve"


def _route_after_retrieve(state: AgentState) -> str:
    return "draft" if state["intent"] == "definition" else "plan"


def _route_after_plan(state: AgentState) -> str:
    return "execute" if state.get("pending_steps") else "draft"


def _route_after_respond(state: AgentState) -> str:
    return "propose_action" if state.get("share_to") else END


def _route_after_proposal(state: AgentState) -> str:
    return "approval_gate" if state.get("approval_id") else END


def _route_after_verify(state: AgentState) -> str:
    passed = state["verification"]["passed"]
    can_retry = state["mode"] == "llm" and state.get("draft_attempts", 0) < MAX_DRAFT_ATTEMPTS
    return "respond" if passed or not can_retry else "draft"


NODES = (
    "interpret",
    "respond_early",
    "retrieve",
    "plan",
    "execute",
    "reflect",
    "draft",
    "verify",
    "respond",
    "propose_action",
    "approval_gate",
    "execute_action",
)


def build_graph(deps: AgentDeps, checkpointer: Any = None) -> Any:
    """Compile the graph. A checkpointer is required for the approval pause; tests and the CLI use memory."""
    nodes = AgentNodes(deps)
    graph = StateGraph(AgentState)
    for name in NODES:
        graph.add_node(name, getattr(nodes, name))
    graph.add_edge(START, "interpret")
    graph.add_conditional_edges("interpret", _route_after_interpret, ["respond_early", "retrieve"])
    graph.add_edge("respond_early", END)
    graph.add_conditional_edges("retrieve", _route_after_retrieve, ["plan", "draft"])
    graph.add_conditional_edges("plan", _route_after_plan, ["execute", "draft"])
    graph.add_edge("execute", "reflect")
    graph.add_conditional_edges("reflect", _route_after_plan, ["execute", "draft"])
    graph.add_edge("draft", "verify")
    graph.add_conditional_edges("verify", _route_after_verify, ["respond", "draft"])
    graph.add_conditional_edges("respond", _route_after_respond, ["propose_action", END])
    graph.add_conditional_edges("propose_action", _route_after_proposal, ["approval_gate", END])
    graph.add_edge("approval_gate", "execute_action")
    graph.add_edge("execute_action", END)
    return graph.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


class RunRecord(BaseModel):
    """Everything a run produced: the answer, the step-by-step trace, and the full tool results behind it."""

    response: AgentResponse
    trace: list[dict[str, Any]]
    tool_calls: list[ToolCall]
    awaiting_approval: bool = False


def _initial_state(question: str, deps: AgentDeps, request_id: str) -> AgentState:
    return {
        "request_id": request_id,
        "question": question,
        "mode": "llm" if deps.provider is not None else "fixed_plan",
        "iterations": 0,
        "draft_attempts": 0,
        "usage": {},
        "tool_calls": [],
        "trace": [],
    }


def _config(request_id: str) -> dict[str, Any]:
    return {"recursion_limit": 60, "configurable": {"thread_id": request_id}}


def _record(graph: Any, request_id: str) -> RunRecord:
    snapshot = graph.get_state(_config(request_id))
    values = snapshot.values
    return RunRecord(
        response=values["response"],
        trace=values["trace"],
        tool_calls=values["tool_calls"],
        awaiting_approval=bool(snapshot.next),
    )


def _drive(graph: Any, graph_input: Any, request_id: str, on_step: Callable[[list[dict[str, Any]]], None]) -> RunRecord:
    for state in graph.stream(graph_input, _config(request_id), stream_mode="values"):
        on_step(list(state.get("trace", [])))
    return _record(graph, request_id)


def run_question(question: str, deps: AgentDeps, request_id: str) -> RunRecord:
    graph = build_graph(deps)
    graph.invoke(_initial_state(question, deps, request_id), _config(request_id))
    return _record(graph, request_id)


def stream_question(
    question: str,
    deps: AgentDeps,
    request_id: str,
    on_step: Callable[[list[dict[str, Any]]], None],
    checkpointer: Any = None,
) -> RunRecord:
    """Run the graph, reporting the trace after every step. Stops early, paused, if an action needs approval."""
    return _drive(build_graph(deps, checkpointer), _initial_state(question, deps, request_id), request_id, on_step)


def resume_question(
    deps: AgentDeps,
    request_id: str,
    decision: dict[str, Any],
    checkpointer: Any,
    on_step: Callable[[list[dict[str, Any]]], None] = lambda trace: None,
) -> RunRecord:
    """Continue a paused run from its checkpoint, which may have been saved before a restart."""
    return _drive(build_graph(deps, checkpointer), Command(resume=decision), request_id, on_step)
