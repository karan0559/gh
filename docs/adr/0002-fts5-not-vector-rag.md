# ADR 0002: Retrieve with SQLite FTS5, not vector search

**Status:** accepted, 5 Nov 2026

## Context

The knowledge base is a dozen short documents in `data/glossary/`: metric definitions, policies and an analysis playbook. Questions usually name the term they mean, such as "net revenue". Hosting is free-tier, with 512 MiB of memory.

## Decision

Index the documents with SQLite FTS5 (`tools/glossary.py`), with a small keyword scorer where the SQLite build has no FTS5. Refuse partial matches unless the question is a policy question.

## Alternatives rejected

- **Embeddings and a vector database.** More moving parts, an embedding model to host or pay for, and no expected gain on a dozen documents that are searched by name.
- **Putting every document in every prompt.** Simple, but it spends tokens on a free tier limited to 8,000 tokens a minute.

## Consequences

- Retrieval is deterministic and needs no network, so it runs in unit tests (`tests/test_glossary.py`).
- It finds words, not meaning. A synonym that no document contains will not match. This is in the README's Known limits.
- The partial-match refusal exists because "customer lifetime value" once matched the AOV document. `test_undefined_metric_is_not_a_full_match` covers it.
- FTS5 was not compared with embeddings in a measured test. This decision rests on corpus size and cost.
