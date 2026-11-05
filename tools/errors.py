"""Typed tool errors. The agent's planner receives these instead of raw exceptions."""

from __future__ import annotations


class ToolError(Exception):
    """Base class for an expected tool failure."""

    code = "tool_error"
    retryable = False

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class InvalidRequestError(ToolError):
    code = "invalid_request"


class NotFoundError(ToolError):
    code = "not_found"


class QueryRejectedError(ToolError):
    """The SQL guard refused a query. ``code`` says which rule it broke."""

    code = "query_rejected"


class QueryTimeoutError(ToolError):
    code = "query_timeout"
    retryable = True


class ReconciliationError(ToolError):
    """A decomposition did not sum to the total change, so its numbers must not be used."""

    code = "reconciliation_failed"
