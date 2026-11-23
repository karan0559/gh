# Architecture decision records

Each record gives the context, the decision, the alternatives rejected and the consequences.

| ADR | Decision |
|---|---|
| [0001](0001-langgraph.md) | Use LangGraph for the agent flow |
| [0002](0002-fts5-not-vector-rag.md) | Retrieve with SQLite FTS5, not vector search |
| [0003](0003-governed-tools.md) | Prefer governed tools over free-form SQL |
| [0004](0004-approval-in-tool-layer.md) | Enforce approval in the tool layer |
| [0005](0005-numeric-verifier.md) | Verify numbers in code instead of with an LLM judge |
| [0006](0006-render-free-tier.md) | Host on Render's free tier and accept its durability limits |
| [0007](0007-real-data.md) | Move from synthetic data with planted answers to the real Olist dataset |
