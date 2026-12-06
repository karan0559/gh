"""``app.db``: requests, approvals, the audit log and the mock mailbox.

Separate from the read-only analysis database (``olist.db``).

Every state change that matters for safety is a single conditional UPDATE, so two clicks on "approve" or two
workers cannot both win. Each call opens its own connection, so the store is safe to share across threads.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

ApprovalStatus = Literal["pending", "approved", "rejected"]
Decision = Literal["approve", "edit", "reject"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY, question TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, elapsed_seconds REAL,
    trace_json TEXT NOT NULL DEFAULT '[]', result_json TEXT, error TEXT, requested_by TEXT NOT NULL,
    demo_id TEXT, dataset TEXT NOT NULL DEFAULT 'historical', dataset_id TEXT, follow_up_to TEXT
);
CREATE TABLE IF NOT EXISTS imported_datasets (
    dataset_id TEXT PRIMARY KEY, demo_id TEXT, name TEXT NOT NULL, created_at TEXT NOT NULL,
    profile_json TEXT NOT NULL, rows_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS imports_workspace ON imported_datasets(demo_id, created_at);
CREATE TABLE IF NOT EXISTS monitor_alerts (
    check_key TEXT PRIMARY KEY, request_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, tool TEXT NOT NULL,
    proposed_args_json TEXT NOT NULL, final_args_json TEXT, args_hash TEXT NOT NULL, policy_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')), edited INTEGER NOT NULL DEFAULT 0,
    requested_by TEXT NOT NULL, decided_by TEXT, reason TEXT, created_at TEXT NOT NULL, decided_at TEXT,
    executed_at TEXT, execution_json TEXT, approved_args_hash TEXT, send_started_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL,
    request_id TEXT, approval_id TEXT, detail_json TEXT NOT NULL, demo_id TEXT
);
CREATE TABLE IF NOT EXISTS request_metrics (
    request_id TEXT PRIMARY KEY, at TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL, completion_tokens INTEGER NOT NULL, llm_calls INTEGER NOT NULL,
    cached_calls INTEGER NOT NULL, tool_calls INTEGER NOT NULL, latency_seconds REAL, cost_usd REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mock_emails (
    idempotency_key TEXT PRIMARY KEY, message_id TEXT NOT NULL, to_json TEXT NOT NULL, subject TEXT NOT NULL,
    body TEXT NOT NULL, sent_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def args_hash(args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True).encode("utf-8")).hexdigest()[:16]


class Approval(BaseModel):
    approval_id: str
    request_id: str
    tool: str
    proposed_args: dict[str, Any]
    final_args: dict[str, Any] | None
    args_hash: str
    policy: list[str]
    status: ApprovalStatus
    edited: bool
    requested_by: str
    decided_by: str | None
    reason: str | None
    created_at: str
    decided_at: str | None
    executed_at: str | None
    execution: dict[str, Any] | None
    approved_args_hash: str | None = None
    send_started_at: str | None = None


class DecisionError(Exception):
    """The approval does not exist, or was already decided."""


class DatasetError(Exception):
    """An import is unavailable, in use, or over its workspace quota."""


class EvaluatorLimitReached(Exception):
    """The evaluator key has used its analysis request allowance."""


class MonitorAlertExists(Exception):
    def __init__(self, request_id: str) -> None:
        super().__init__(request_id)
        self.request_id = request_id


class AppStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(requests)")}
            if "demo_id" not in columns:
                connection.execute("ALTER TABLE requests ADD COLUMN demo_id TEXT")
            if "dataset" not in columns:
                connection.execute("ALTER TABLE requests ADD COLUMN dataset TEXT NOT NULL DEFAULT 'historical'")
            if "dataset_id" not in columns:
                connection.execute("ALTER TABLE requests ADD COLUMN dataset_id TEXT")
            if "follow_up_to" not in columns:
                connection.execute("ALTER TABLE requests ADD COLUMN follow_up_to TEXT")
            approval_columns = {row["name"] for row in connection.execute("PRAGMA table_info(approvals)")}
            if "approved_args_hash" not in approval_columns:
                connection.execute("ALTER TABLE approvals ADD COLUMN approved_args_hash TEXT")
            if "send_started_at" not in approval_columns:
                connection.execute("ALTER TABLE approvals ADD COLUMN send_started_at TEXT")
            audit_columns = {row["name"] for row in connection.execute("PRAGMA table_info(audit)")}
            if "demo_id" not in audit_columns:
                connection.execute("ALTER TABLE audit ADD COLUMN demo_id TEXT")
            connection.execute("CREATE INDEX IF NOT EXISTS requests_demo_id ON requests (demo_id)")
            connection.execute("CREATE INDEX IF NOT EXISTS request_dataset_status ON requests (dataset_id, status)")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA secure_delete = ON")
            with connection:
                yield connection
        finally:
            connection.close()

    # Requests

    def create_request(
        self,
        request_id: str,
        question: str,
        mode: str,
        requested_by: str,
        demo_id: str | None = None,
        dataset: str = "historical",
        dataset_id: str | None = None,
        follow_up_to: str | None = None,
        monitor_key: str | None = None,
        request_cap: int | None = None,
    ) -> None:
        stamp = now()
        with self._connect() as connection:
            if dataset_id or monitor_key or request_cap is not None:
                connection.execute("BEGIN IMMEDIATE")
            if request_cap is not None:
                count = connection.execute("SELECT count(*) FROM requests WHERE demo_id = ?", (demo_id,)).fetchone()[0]
                if count >= request_cap:
                    raise EvaluatorLimitReached
            if dataset_id:
                if not connection.execute(
                    "SELECT 1 FROM imported_datasets WHERE dataset_id = ? AND demo_id IS ?", (dataset_id, demo_id)
                ).fetchone():
                    raise DatasetError("Dataset not found.")
            if monitor_key:
                alert = connection.execute(
                    "SELECT request_id FROM monitor_alerts WHERE check_key = ?", (monitor_key,)
                ).fetchone()
                if alert:
                    raise MonitorAlertExists(alert["request_id"])
                connection.execute("INSERT INTO monitor_alerts VALUES (?, ?)", (monitor_key, request_id))
            connection.execute(
                "INSERT INTO requests (request_id, question, mode, status, created_at, updated_at, "
                "requested_by, demo_id, dataset, dataset_id, follow_up_to) "
                "VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?)",
                (request_id, question, mode, stamp, stamp, requested_by, demo_id, dataset, dataset_id, follow_up_to),
            )

    def update_request(self, request_id: str, **fields: Any) -> None:
        columns = {"status", "elapsed_seconds", "error", "trace", "result"}
        assert set(fields) <= columns, fields
        values: dict[str, Any] = {"updated_at": now()}
        for key, value in fields.items():
            if key in ("trace", "result"):
                values[f"{key}_json"] = json.dumps(value, ensure_ascii=False)
            else:
                values[key] = value
        assignments = ", ".join(f"{key} = ?" for key in values)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE requests SET {assignments} WHERE request_id = ?", (*values.values(), request_id)
            )

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        return {
            "request_id": row["request_id"],
            "question": row["question"],
            "mode": row["mode"],
            "dataset": row["dataset"],
            "dataset_id": row["dataset_id"],
            "follow_up_to": row["follow_up_to"],
            "status": row["status"],
            "elapsed_seconds": row["elapsed_seconds"],
            "trace": json.loads(row["trace_json"]),
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
            "requested_by": row["requested_by"],
            "created_at": row["created_at"],
            "demo_id": row["demo_id"],
        }

    def save_dataset(self, demo_id: str | None, name: str, profile_json: str, rows_json: str) -> str:
        dataset_id = f"ds-{uuid.uuid4().hex}"
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owned = connection.execute(
                "SELECT count(*) FROM imported_datasets WHERE demo_id IS ?", (demo_id,)
            ).fetchone()[0]
            total = connection.execute("SELECT count(*) FROM imported_datasets").fetchone()[0]
            if owned >= (2 if demo_id else 20) or (demo_id and total >= 100):
                raise DatasetError("An import limit was reached. Delete an unused dataset first.")
            connection.execute(
                "INSERT INTO imported_datasets VALUES (?, ?, ?, ?, ?, ?)",
                (dataset_id, demo_id, name, now(), profile_json, rows_json),
            )
        return dataset_id

    def get_dataset(self, dataset_id: str, demo_id: str | None) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM imported_datasets WHERE dataset_id = ? AND demo_id IS ?", (dataset_id, demo_id)
            ).fetchone()
        return dict(row) if row else None

    def list_datasets(self, demo_id: str | None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT dataset_id, name, created_at, profile_json FROM imported_datasets WHERE demo_id IS ? "
                    "ORDER BY created_at DESC, dataset_id",
                    (demo_id,),
                )
            ]

    def delete_dataset(self, dataset_id: str, demo_id: str | None) -> bool:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute(
                "SELECT 1 FROM imported_datasets WHERE dataset_id = ? AND demo_id IS ?", (dataset_id, demo_id)
            ).fetchone():
                return False
            if connection.execute(
                "SELECT 1 FROM requests WHERE dataset_id = ? AND status IN "
                "('running', 'awaiting_approval', 'queued_resume') LIMIT 1",
                (dataset_id,),
            ).fetchone():
                raise DatasetError("Finish the running analysis or pending approval before deleting this dataset.")
            connection.execute("DELETE FROM imported_datasets WHERE dataset_id = ?", (dataset_id,))
        return True

    def mark_unfinished_as_interrupted(self) -> int:
        """After a restart, runs that were mid-flight cannot continue. Paused approvals can, so they are kept."""
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE requests SET status = 'error', error = 'Interrupted by a restart.', updated_at = ? "
                "WHERE status = 'running'",
                (now(),),
            )
            return cursor.rowcount

    # Approvals

    def create_approval(
        self, request_id: str, tool: str, args: dict[str, Any], policy: list[str], requested_by: str
    ) -> Approval:
        approval_id = f"a-{uuid.uuid4().hex[:10]}"
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO approvals (approval_id, request_id, tool, proposed_args_json, args_hash, policy_json, "
                "status, requested_by, created_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (
                    approval_id,
                    request_id,
                    tool,
                    json.dumps(args),
                    args_hash(args),
                    json.dumps(policy),
                    requested_by,
                    now(),
                ),
            )
        approval = self.get_approval(approval_id)
        assert approval is not None
        return approval

    def get_approval(self, approval_id: str) -> Approval | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return _approval(row) if row else None

    def list_approvals(self, status: ApprovalStatus | None = None, *, demo_id: str | None = None) -> list[Approval]:
        query = "SELECT a.* FROM approvals a LEFT JOIN requests r ON r.request_id = a.request_id WHERE r.demo_id IS ?"
        params: tuple[str | None, ...] = (demo_id,)
        if status:
            query, params = f"{query} AND a.status = ?", (demo_id, status)
        with self._connect() as connection:
            rows = connection.execute(f"{query} ORDER BY a.created_at DESC, a.approval_id", params).fetchall()
        return [_approval(row) for row in rows]

    def decide(
        self,
        approval_id: str,
        decision: Decision,
        decided_by: str,
        edited_args: dict[str, Any] | None = None,
        reason: str | None = None,
        *,
        resume_detail: dict[str, Any] | None = None,
    ) -> Approval:
        """Record a decision once. A second decision on the same approval raises DecisionError."""
        approval = self.get_approval(approval_id)
        if approval is None:
            raise DecisionError("Unknown approval.")
        status = "rejected" if decision == "reject" else "approved"
        final = None if decision == "reject" else (edited_args if decision == "edit" else approval.proposed_args)
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE approvals SET status = ?, final_args_json = ?, edited = ?, decided_by = ?, reason = ?, "
                "decided_at = ?, approved_args_hash = ? WHERE approval_id = ? AND status = 'pending' "
                "AND (? OR EXISTS (SELECT 1 FROM requests WHERE request_id = approvals.request_id "
                "AND status = 'awaiting_approval'))",
                (
                    status,
                    json.dumps(final) if final is not None else None,
                    int(decision == "edit"),
                    decided_by,
                    reason,
                    now(),
                    args_hash(final) if final is not None else None,
                    approval_id,
                    resume_detail is None,
                ),
            )
            if cursor.rowcount != 1:
                if connection.execute(
                    "SELECT 1 FROM approvals WHERE approval_id = ? AND status = 'pending'", (approval_id,)
                ).fetchone():
                    raise DecisionError("The investigation is still saving. Try again shortly.")
                raise DecisionError("This approval was already decided.")
            if resume_detail is not None:
                connection.execute(
                    "UPDATE requests SET status = 'queued_resume', updated_at = ? WHERE request_id = ?",
                    (now(), approval.request_id),
                )
                connection.execute(
                    "INSERT INTO audit (at, actor, event, request_id, approval_id, detail_json) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        now(),
                        decided_by,
                        f"approval_{status}",
                        approval.request_id,
                        approval_id,
                        json.dumps(resume_detail, ensure_ascii=False),
                    ),
                )
        decided = self.get_approval(approval_id)
        assert decided is not None
        return decided

    def queued_resumes(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT r.request_id, r.dataset, r.demo_id, a.decided_by, a.edited, a.status AS decision_status "
                    "FROM requests r JOIN approvals a ON a.request_id = r.request_id "
                    "WHERE r.status = 'queued_resume' AND a.status <> 'pending' ORDER BY r.updated_at"
                )
            ]

    def claim_resume(self, request_id: str) -> bool:
        with self._connect() as connection:
            return (
                connection.execute(
                    "UPDATE requests SET status = 'running', updated_at = ? "
                    "WHERE request_id = ? AND status = 'queued_resume'",
                    (now(), request_id),
                ).rowcount
                == 1
            )

    def claim_send(self, approval_id: str) -> bool:
        with self._connect() as connection:
            return (
                connection.execute(
                    "UPDATE approvals SET send_started_at = ? WHERE approval_id = ? AND status = 'approved' "
                    "AND send_started_at IS NULL AND executed_at IS NULL",
                    (now(), approval_id),
                ).rowcount
                == 1
            )

    def mark_executed(self, approval_id: str, execution: dict[str, Any]) -> bool:
        """Record the result of running an approved action. Returns False if it had already been recorded."""
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE approvals SET executed_at = ?, execution_json = ? "
                "WHERE approval_id = ? AND executed_at IS NULL",
                (now(), json.dumps(execution), approval_id),
            )
        return cursor.rowcount == 1

    # Audit

    def audit(
        self,
        actor: str,
        event: str,
        request_id: str | None = None,
        approval_id: str | None = None,
        detail: dict[str, Any] | None = None,
        *,
        demo_id: str | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO audit (at, actor, event, request_id, approval_id, detail_json, demo_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (now(), actor, event, request_id, approval_id, json.dumps(detail or {}, ensure_ascii=False), demo_id),
            )

    def list_audit(
        self, limit: int = 200, request_id: str | None = None, *, demo_id: str | None = None
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT a.* FROM audit a LEFT JOIN requests r ON r.request_id = a.request_id "
            "WHERE coalesce(r.demo_id, a.demo_id) IS ?"
        )
        params = [demo_id]
        if request_id:
            query += " AND a.request_id = ?"
            params.append(request_id)
        with self._connect() as connection:
            rows = connection.execute(f"{query} ORDER BY audit_id DESC LIMIT ?", (*params, limit)).fetchall()
        return [
            {**{key: row[key] for key in row.keys() if key != "demo_id"}, "detail": json.loads(row["detail_json"])}
            for row in rows
        ]

    # Metrics

    def record_metrics(self, request_id: str, **fields: Any) -> None:
        """Store one row per request. A resumed run replaces its row, keeping the same ID."""
        values = {"request_id": request_id, "at": now(), **fields}
        columns, marks = ", ".join(values), ", ".join("?" for _ in values)
        with self._connect() as connection:
            connection.execute(
                f"INSERT OR REPLACE INTO request_metrics ({columns}) VALUES ({marks})", tuple(values.values())
            )

    def get_metrics(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM request_metrics WHERE request_id = ?", (request_id,)).fetchone()
        return dict(row) if row else None

    def all_metrics(self, *, demo_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT m.* FROM request_metrics m LEFT JOIN requests r ON r.request_id = m.request_id "
                "WHERE r.demo_id IS ?",
                (demo_id,),
            )
            return [dict(row) for row in rows]

    def is_writable(self) -> bool:
        """True if a write transaction can start. It is rolled back, so nothing changes."""
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.rollback()
        except sqlite3.Error:
            return False
        return True

    # Mock mailbox

    def record_email(self, idempotency_key: str, to: list[str], subject: str, body: str) -> tuple[str, bool]:
        """Store a sent email once per key. Returns (message_id, duplicate)."""
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT message_id FROM mock_emails WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                return existing["message_id"], True
            message_id = f"m-{uuid.uuid4().hex[:10]}"
            connection.execute(
                "INSERT INTO mock_emails VALUES (?, ?, ?, ?, ?, ?)",
                (idempotency_key, message_id, json.dumps(to), subject, body, now()),
            )
            return message_id, False

    def list_emails(self, *, demo_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT m.* FROM mock_emails m LEFT JOIN approvals a ON a.approval_id = m.idempotency_key "
                "LEFT JOIN requests r ON r.request_id = a.request_id WHERE r.demo_id IS ? ORDER BY m.sent_at DESC",
                (demo_id,),
            ).fetchall()
        return [{**dict(row), "to": json.loads(row["to_json"])} for row in rows]


def _approval(row: sqlite3.Row) -> Approval:
    return Approval(
        approval_id=row["approval_id"],
        request_id=row["request_id"],
        tool=row["tool"],
        proposed_args=json.loads(row["proposed_args_json"]),
        final_args=json.loads(row["final_args_json"]) if row["final_args_json"] else None,
        args_hash=row["args_hash"],
        policy=json.loads(row["policy_json"]),
        status=row["status"],
        edited=bool(row["edited"]),
        requested_by=row["requested_by"],
        decided_by=row["decided_by"],
        reason=row["reason"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
        executed_at=row["executed_at"],
        execution=json.loads(row["execution_json"]) if row["execution_json"] else None,
        approved_args_hash=row["approved_args_hash"],
        send_started_at=row["send_started_at"],
    )
