# ADR 0001: Use LangGraph for the agent flow

**Status:** accepted, 5 Nov 2026

## Context

The agent has to plan, run tools, reflect, and then stop for hours if a report needs a human's approval. The pause has to survive a process restart. The brief also requires a visible multi-step trace and enforced limits.

## Decision

Build the flow as a LangGraph state graph (`agent/graph.py`). Use `interrupt()` to pause at the approval gate and `Command(resume=...)` to continue, with `SqliteSaver` checkpoints in the web app. Keep the state as plain JSON. Enforce the limits (6 iterations, 15 tool calls, 5 steps per turn) in node code, not in prompts.

## Alternatives rejected

- **A hand-written loop.** Simple until the pause. A durable pause and resume would mean writing and testing a checkpoint store.
- **A higher-level agent framework that owns the tool loop.** Less code, but limits and tool routing move inside the framework, and they have to be enforced and tested here.
- **A job queue with a state column.** Durable, but it adds infrastructure and still needs the step logic written by hand.

## Consequences

- A paused approval survives a restart: `test_a_paused_approval_survives_a_restart` in `tests/test_api.py`, and a Docker Compose restart on 6 Nov that then sent exactly one email.
- A run cut off mid-step is reported as an error, not resumed. Only paused approvals resume.
- The project depends on a fast-moving library, so `langgraph` is pinned in `requirements.txt`.
