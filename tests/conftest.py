"""
tests/conftest.py – session-scoped fixtures for the InsightPilot test suite.

olist_db_path builds a small database in the real Olist format from data/olist_fixture.py, with no real data, so
tests and CI never need the Kaggle download. The tools, agent and API run on it.

sales_db_path builds the old synthetic NovaRetail database. It is kept only as a fixture for the generator's own
tests and for schema-independent checks (the read-only helper and the SQL guard's adversarial cases).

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
from tools.db import open_readonly_database

COMMITTED_TRUTH = Path("data/ground_truth.json")


@pytest.fixture(scope="session")
def olist_db_path(tmp_path_factory) -> Path:
    """Build the Olist-format fixture database once per session."""
    from data.olist_fixture import write_fixture
    from scripts.load_real_data import build

    folder = tmp_path_factory.mktemp("olist")
    build(write_fixture(folder / "raw"), folder / "olist.db")
    return folder / "olist.db"


@pytest.fixture(scope="session")
def olist_conn(olist_db_path):
    """A plain connection for independent raw-SQL checks on the fixture."""
    conn = sqlite3.connect(str(olist_db_path))
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def olist_ro(olist_db_path):
    """The read-only connection the tools use in production, on the fixture."""
    conn = open_readonly_database(olist_db_path)
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def sales_db_path(tmp_path_factory) -> Path:
    """Build a fresh sales.db (seed=42, scale=1.0) in a temp dir once per session."""
    from data.generate import generate

    db_p = tmp_path_factory.mktemp("sales") / "sales.db"
    tr_p = tmp_path_factory.mktemp("truth") / "ground_truth.json"
    generate(db_path=db_p, truth_path=tr_p, seed=DEFAULT_SEED, scale=1.0)
    return db_p


@pytest.fixture(scope="session")
def db_conn(sales_db_path):
    """A plain connection for raw-SQL checks that are independent of the tools under test."""
    conn = sqlite3.connect(str(sales_db_path))
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def ro_conn(sales_db_path):
    """The read-only connection the tools use in production."""
    conn = open_readonly_database(sales_db_path)
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def truth() -> dict:
    """Load the committed ground_truth.json as expected values for assertions."""
    return json.loads(COMMITTED_TRUTH.read_text(encoding="utf-8"))
