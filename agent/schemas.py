"""Typed shapes that cross the LLM boundary, and the final response. Anything the LLM returns is validated here."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from tools.dataset import State
from tools.metrics import GroupBy, MetricName

Intent = Literal["kpi_lookup", "root_cause", "comparison", "definition", "report_share", "unknown"]
Comparison = Literal["previous_period", "year_on_year"]
ToolName = Literal[
    "get_schema",
    "lookup_glossary",
    "compute_metric",
    "compare_periods",
    "explain_rate_change",
    "check_delivery_stage",
    "run_sql",
    "calc",
]
ResponseStatus = Literal["answered", "needs_clarification", "no_data", "not_supported", "blocked"]
RunMode = Literal["llm", "fixed_plan"]


class Classification(BaseModel):
    """What the interpret step may decide. Dates and IDs are absent on purpose: only the regex pre-pass sets those."""

    intent: Intent
    confidence: float = Field(ge=0, le=1)
    metric: MetricName | None = None
    state: State | None = None
    group_by: GroupBy | None = None
    comparison: Comparison | None = None


class PlannedStep(BaseModel):
    tool: ToolName
    args: dict[str, Any] = Field(default_factory=dict)
    why: str = ""


class Decision(BaseModel):
    """The plan and reflect steps both return this. ``assessment`` records what the results so far showed."""

    assessment: str = ""
    done: bool = False
    steps: list[PlannedStep] = Field(default_factory=list)


class Finding(BaseModel):
    claim: str = Field(min_length=1)
    evidence: list[str] = Field(min_length=1, description="Evidence IDs of tool calls, or glossary citations.")


class Draft(BaseModel):
    summary: str = Field(min_length=1)
    findings: list[Finding] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class Action(BaseModel):
    """A high-risk action the agent proposed. status: pending_approval, sent, rejected, failed or not_available."""

    tool: str
    status: str
    approval_id: str | None = None
    detail: str = ""


class UsageSummary(BaseModel):
    llm_calls: int = 0
    cached_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class AgentResponse(BaseModel):
    """The final answer. ``extra="forbid"`` keeps this contract exact for API clients and the evaluation."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    question: str
    intent: Intent
    status: ResponseStatus
    summary: str
    findings: list[Finding] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    recommendations: list[Finding] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    clarifying_question: str | None = None
    confidence: float = Field(ge=0, le=1, description="How sure the agent is that it understood the question.")
    groundedness_score: float = Field(ge=0, le=1, description="Share of numbers and dates found in cited evidence.")
    needs_human_review: bool = False
    mode: RunMode = Field(description="llm, or fixed_plan when no LLM was used for planning and drafting.")
    stop_reason: str = ""
    usage: UsageSummary = Field(default_factory=UsageSummary)
