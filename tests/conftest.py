"""
tests/conftest.py – session-scoped fixtures for the InsightPilot test suite.

The db_conn fixture always builds a fresh database in a temp directory so
tests are fully independent of any pre-existing data/sales.db.

The truth fixture loads the COMMITTED data/ground_truth.json, which is the
single source of truth for expected numbers. If the generator changes, run
`python -m data.generate --write-truth` and commit the updated file.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from data.config import DEFAULT_SEED

COMMITTED_TRUTH = Path("data/ground_truth.json")


@pytest.fixture(scope="session")
def db_conn(tmp_path_factory):
    """Build a fresh sales.db (seed=42, scale=1.0) in a temp dir once per session."""
    from data.generate import generate

    db_p = tmp_path_factory.mktemp("sales") / "sales.db"
    tr_p = tmp_path_factory.mktemp("truth") / "ground_truth.json"
    generate(db_path=db_p, truth_path=tr_p, seed=DEFAULT_SEED, scale=1.0)
    conn = sqlite3.connect(str(db_p))
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def truth() -> dict:
    """Load the committed ground_truth.json as expected values for assertions."""
    return json.loads(COMMITTED_TRUTH.read_text(encoding="utf-8"))
