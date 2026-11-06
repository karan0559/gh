"""The agent loop as a LangGraph flow: interpret, retrieve, plan, execute, reflect, draft, verify, respond.

The LLM chooses tools and writes sentences. Code runs the tools, enforces the limits and checks the answer. Keeping
providers and paths outside the state means the state stays plain JSON, which M5's checkpointing relies on.
"""

from __future__ import annotations

import json
import operator
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from agent import fallback, prompts
from agent.entities import (
    Entities,
    classify_by_rules,
    extract_entities,
    merge_classification,
    missing_entity_question,
    outside_data,
    resolve_periods,
)
from agent.llm import LLMError, LLMProvider, TokenUsage, ask_json
from agent.registry import ToolCall, execute_tool, schema_hint
from agent.schemas import Action, AgentResponse, Classification, Decision, Draft, PlannedStep, UsageSummary
from agent.verify import Problem, Verification, verify_draft
from data.config import END_DATE, START_DATE

MAX_ITERATIONS = 6
MAX_TOOL_CALLS = 15
MAX_STEPS_PER_TURN = 5
MAX_DRAFT_ATTEMPTS = 2
MIN_CONFIDENCE = 0.6
INTERPRET_MAX_TOKENS = 800
PLAN_MAX_TOKENS = 1500
DRAFT_MAX_TOKENS = 2500
_BUSINESS_ID = re.compile(r"\b(?:P-\d{2}|CU-[RB]\d{3,4}|C-\d{2})\b")
_NOT_ANSWERED = "The tools that ran do not answer this question, so no figure is given."
_POLICY_QUESTION = re.compile(r"^\s*(?:can|may|who|should|is it allowed|are we allowed)\b", re.I)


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


@dataclass(frozen=True)
class AgentDeps:
    db_path: Path
    provider: LLMProvider | None = None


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
        if self._schema_hint is None:
            self._schema_hint = schema_hint(self.deps.db_path)
        return prompts.planning_system(self._schema_hint)

    def interpret(self, state: AgentState) -> dict[str, Any]:
        question = state["question"]
        entities = extract_entities(question)
        tally = TokenUsage()
        mode, note = state["mode"], ""
        classification = classify_by_rules(question, entities)
        if mode == "llm":
            try:
                classification = ask_json(
                    self.deps.provider,  # type: ignore[arg-type]
                    prompts.INTERPRET_SYSTEM,
                    prompts.interpret_user(question),
                    Classification,
                    "fast",
                    INTERPRET_MAX_TOKENS,
                    tally,
                )
            except LLMError as error:
                mode, note = "fixed_plan", f"LLM unavailable, using fixed plan: {error}"
        resolved = resolve_periods(merge_classification(entities, classification))
        update: dict[str, Any] = {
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
                }
            ],
        }
        early = self._early_answer(classification, resolved)
        return {**update, "early_answer": early} if early else update

    @staticmethod
    def _early_answer(classification: Classification, entities: Entities) -> dict[str, Any] | None:
        """Answers that need no tools. No send can happen in M4, because no tool here can send anything."""
        if classification.intent == "report_share":
            return {
                "status": "not_supported",
                "summary": "Sharing or scheduling reports needs human approval, which is not built yet. "
                "Nothing was sent.",
                "actions": [Action(tool="send_report_email", status="not_available").model_dump()],
            }
        if classification.intent == "unknown" or classification.confidence < MIN_CONFIDENCE:
            return {
                "status": "needs_clarification",
                "summary": "I am not sure what is being asked.",
                "clarifying_question": "Could you rephrase it as a question about NovaRetail's revenue, orders, "
                "returns or policies, with a period such as 'Q3 2026'?",
            }
        unavailable = outside_data(entities)
        if unavailable:
            return {
                "status": "no_data",
                "summary": f"No data for {', '.join(unavailable)}. The data covers {START_DATE} to {END_DATE}.",
            }
        question = missing_entity_question(classification.intent, entities)
        if question:
            return {
                "status": "needs_clarification",
                "summary": "I need one more detail to answer this.",
                "clarifying_question": question,
            }
        if classification.intent in ("root_cause", "comparison") and entities.baseline is None:
            return {
                "status": "no_data",
                "summary": f"There is no earlier period to compare with. The data starts on {START_DATE}.",
            }
        return None

    def respond_early(self, state: AgentState) -> dict[str, Any]:
        response = AgentResponse(
            request_id=state["request_id"],
            question=state["question"],
            intent=state["intent"],  # type: ignore[arg-type]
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
        terms = [state["question"]] if intent == "definition" else []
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
        fixed = fallback.first_steps(intent, entities, state["question"])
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
        return {
            "pending_steps": _steps_json(steps),
            "usage": _usage_update(tally),
            "trace": [_plan_trace("plan", decision.assessment, steps)],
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
            call = execute_tool(self.deps.db_path, step.tool, step.args, step.why)
            call.uses_values_from = _values_from_earlier_results(step.args, state["question"], earlier + new_calls)
            new_calls.append(call)
        return {
            "pending_steps": [],
            "iterations": state.get("iterations", 0) + 1,
            "tool_calls": [call.model_dump(mode="json") for call in new_calls],
            "trace": [_execute_trace(call) for call in new_calls]
            + ([{"node": "execute", "skipped_repeats": skipped}] if skipped else []),
        }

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
        return _continue_or_stop(steps, decision.assessment, {"usage": _usage_update(tally)})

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
        return {
            "draft": draft.model_dump(mode="json"),
            "draft_status": "answered",
            "draft_attempts": attempts,
            "usage": _usage_update(tally),
            "trace": [{"node": "draft", "attempt": attempts, "findings": len(draft.findings)}],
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
        result = verify_draft(Draft.model_validate(state["draft"]), _calls(state))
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
        response = AgentResponse(
            request_id=state["request_id"],
            question=state["question"],
            intent=state["intent"],  # type: ignore[arg-type]
            status=state["draft_status"],  # type: ignore[arg-type]
            summary=draft.summary,
            findings=draft.findings,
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


def _trace_entities(entities: Entities) -> dict[str, Any]:
    keep = ("metric", "regions", "group_by", "product_ids", "customer_ids", "emails", "assumptions")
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


def _route_after_verify(state: AgentState) -> str:
    passed = state["verification"]["passed"]
    can_retry = state["mode"] == "llm" and state.get("draft_attempts", 0) < MAX_DRAFT_ATTEMPTS
    return "respond" if passed or not can_retry else "draft"


def build_graph(deps: AgentDeps) -> Any:
    nodes = AgentNodes(deps)
    graph = StateGraph(AgentState)
    for name in ("interpret", "respond_early", "retrieve", "plan", "execute", "reflect", "draft", "verify", "respond"):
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
    graph.add_edge("respond", END)
    return graph.compile()


class RunRecord(BaseModel):
    """Everything a run produced: the answer, the step-by-step trace, and the full tool results behind it."""

    response: AgentResponse
    trace: list[dict[str, Any]]
    tool_calls: list[ToolCall]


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


def run_question(question: str, deps: AgentDeps, request_id: str) -> RunRecord:
    final = build_graph(deps).invoke(_initial_state(question, deps, request_id), {"recursion_limit": 60})
    return RunRecord(response=final["response"], trace=final["trace"], tool_calls=final["tool_calls"])


def stream_question(
    question: str, deps: AgentDeps, request_id: str, on_step: Callable[[list[dict[str, Any]]], None]
) -> RunRecord:
    """Run the graph, reporting the trace after every step, so a page can show the agent working live."""
    final: dict[str, Any] = {}
    initial = _initial_state(question, deps, request_id)
    for state in build_graph(deps).stream(initial, {"recursion_limit": 60}, stream_mode="values"):
        final = state
        on_step(list(state.get("trace", [])))
    return RunRecord(response=final["response"], trace=final["trace"], tool_calls=final["tool_calls"])
