"""``send_report_email``: the one high-risk tool. It refuses to run without an approved approval record.

The approval gate lives here, in the tool, not in a prompt or the graph. Whatever a model says or an injected text
asks for, a send needs a row in ``app.db`` that a human with the approver key marked as approved, and the tool sends
the arguments stored in that row, not arguments from the caller. The approval ID is the idempotency key, so retries
and repeated clicks send one email.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from html import escape
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, Field, SecretStr, field_validator

from agent.store import AppStore, args_hash
from tools.errors import ToolError
from tools.evidence import evidence_id
from tools.glossary import get_document

EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (0.5, 1.0)
TIMEOUT_SECONDS = 5.0


class ApprovalRequiredError(ToolError):
    code = "approval_required"


class PolicyViolationError(ToolError):
    code = "policy_violation"


class ServiceUnavailableError(ToolError):
    code = "service_unavailable"
    retryable = True


class CircuitOpenError(ToolError):
    code = "circuit_open"
    retryable = True


class SendEmailArgs(BaseModel):
    to: list[str] = Field(min_length=1, max_length=10)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20_000)

    @field_validator("to")
    @classmethod
    def _valid_addresses(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip().lower() for value in values]
        for value in cleaned:
            if not EMAIL_PATTERN.match(value):
                raise ValueError(f"not an email address: {value}")
        return cleaned


class EmailResult(BaseModel):
    evidence_id: str
    approval_id: str
    message_id: str
    to: list[str]
    duplicate: bool
    attempts: int
    channel: Literal["mock", "inbox"] = "mock"


class InboxDelivery(BaseModel):
    api_key: SecretStr
    sender: str
    recipient: str

    @field_validator("sender", "recipient")
    @classmethod
    def _validate_address(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("Enter a single email address.")
        return value

    @field_validator("recipient")
    @classmethod
    def _require_inbox_address(cls, value: str) -> str:
        if value.endswith("@marketplace.example"):
            raise ValueError("Choose an inbox address outside the demo domain.")
        return value

    def permits(self, recipients: list[str]) -> bool:
        return recipients == [self.recipient]

    def requires_inbox(self, proposed: list[str]) -> bool:
        return self.permits(proposed) or bool(policy_problems(proposed))

    def inbox_policy(self, recipients: list[str]) -> list[str]:
        return [] if self.permits(recipients) else ["The recipient must match the configured inbox."]

    def policy(self, recipients: list[str]) -> list[str]:
        return self.inbox_policy(recipients) if self.requires_inbox(recipients) else []


class CircuitBreaker:
    """Opens after ``threshold`` failures in a row, then refuses calls until ``reset_seconds`` have passed."""

    def __init__(self, threshold: int = 5, reset_seconds: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self.threshold, self.reset_seconds, self.clock = threshold, reset_seconds, clock
        self.failures = 0
        self.opened_at: float | None = None

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if self.clock() - self.opened_at >= self.reset_seconds else "open"

    def before_call(self) -> None:
        if self.state == "open":
            raise CircuitOpenError("The mail service failed repeatedly, so calls are paused. Try again shortly.")

    def record_success(self) -> None:
        self.failures, self.opened_at = 0, None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold or self.state == "half_open":
            self.opened_at = self.clock()


def allowed_domains() -> set[str]:
    """From the data-sharing policy document, so the policy and its enforcement cannot drift apart."""
    raw = get_document("data_sharing_policy").metadata.get("allowed_recipient_domains", "")
    return {domain.strip().lower() for domain in raw.split(",") if domain.strip()}


def policy_problems(recipients: list[str]) -> list[str]:
    allowed = allowed_domains()
    outside = [address for address in recipients if address.split("@")[-1].lower() not in allowed]
    if not outside:
        return []
    return [f"{', '.join(outside)} is outside the allowed domains ({', '.join(sorted(allowed))})."]


class MailClient(Protocol):
    """What the tool needs from an HTTP client: ``httpx.Client`` in the app, a test client in tests and eval."""

    def post(self, url: str, *, json: Any, headers: dict[str, str], timeout: float) -> Any: ...


def _post(
    client: MailClient,
    url: str,
    payload: dict[str, Any],
    key: str,
    breaker: CircuitBreaker,
    sleep: Callable,
    authorization: str | None = None,
) -> tuple[dict[str, Any], int]:
    headers = {"Idempotency-Key": key}
    if authorization is not None:
        headers["Authorization"] = authorization
    for attempt in range(1, MAX_ATTEMPTS + 1):
        breaker.before_call()
        try:
            response = client.post(url, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
        except httpx.HTTPError as error:
            failure = f"{type(error).__name__}"
        else:
            if response.status_code == 200:
                try:
                    receipt = response.json()
                except ValueError as error:
                    raise ToolError(
                        "The mail service returned an unreadable receipt.", "invalid_mail_receipt"
                    ) from error
                if not isinstance(receipt, dict):
                    raise ToolError("The mail service returned an unreadable receipt.", "invalid_mail_receipt")
                breaker.record_success()
                return receipt, attempt
            if response.status_code < 500 and response.status_code != 429:
                raise ToolError(f"The mail service refused the message: HTTP {response.status_code}.", "send_refused")
            failure = f"HTTP {response.status_code}"
        breaker.record_failure()
        if attempt < MAX_ATTEMPTS:
            sleep(BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)])
    raise ServiceUnavailableError(f"The mail service failed {MAX_ATTEMPTS} times ({failure}).")


def send_report_email(
    store: AppStore,
    approval_id: str,
    client: MailClient,
    base_url: str,
    breaker: CircuitBreaker,
    sleep: Callable[[float], None] = time.sleep,
    *,
    inbox: InboxDelivery | None = None,
) -> EmailResult:
    """Send the email an approver approved. Calling this directly without an approval always fails."""
    approval = store.get_approval(approval_id)
    if approval is None or approval.tool != "send_report_email":
        raise ApprovalRequiredError("No approval record exists for this send.")
    if approval.status != "approved" or approval.final_args is None:
        raise ApprovalRequiredError(f"This send is {approval.status}, not approved.")
    if approval.approved_args_hash and approval.approved_args_hash != args_hash(approval.final_args):
        raise ApprovalRequiredError("The approved report changed. Submit it for a new approval.")
    if approval.execution and approval.execution.get("message_id"):
        return EmailResult(**{**approval.execution, "duplicate": True})
    args = SendEmailArgs.model_validate(approval.final_args)
    if inbox and not inbox.permits(args.to):
        raise PolicyViolationError("The recipient must match the configured inbox.")
    problems = [] if inbox else policy_problems(args.to)
    if problems:
        raise PolicyViolationError(problems[0])
    breaker.before_call()
    if not store.claim_send(approval_id):
        latest = store.get_approval(approval_id)
        if latest and latest.execution and latest.execution.get("message_id"):
            return EmailResult(**{**latest.execution, "duplicate": True})
        raise ToolError(
            "A delivery attempt already started. Check the mail provider before sending again.", "send_already_started"
        )
    if inbox:
        body_html = escape(args.body).replace("\n", "<br>\n")
        html = (
            '<main style="max-width:640px;margin:24px auto;padding:16px;font:16px/1.6 Arial,sans-serif;color:#201f20">'
            '<p style="font-weight:bold;color:#2448c2">InsightPilot</p>'
            f'<h1 style="font-size:22px;line-height:1.3">{escape(args.subject)}</h1>'
            f"<p>{body_html}</p></main>"
        )
        payload, attempts = _post(
            client,
            "https://api.resend.com/emails",
            {"from": inbox.sender, "to": args.to, "subject": args.subject, "text": args.body, "html": html},
            approval_id,
            breaker,
            sleep,
            authorization=f"Bearer {inbox.api_key.get_secret_value()}",
        )
        message_id, duplicate = payload.get("id"), False
    else:
        payload, attempts = _post(client, f"{base_url}/mock/email/send", args.model_dump(), approval_id, breaker, sleep)
        message_id, duplicate = payload.get("message_id"), payload.get("duplicate", False)
    if not isinstance(message_id, str) or not message_id:
        raise ToolError("The mail service did not return a message ID.", "invalid_mail_receipt")
    result = EmailResult(
        evidence_id=evidence_id("send_report_email", {"approval_id": approval_id}),
        approval_id=approval_id,
        message_id=message_id,
        to=args.to,
        duplicate=duplicate,
        attempts=attempts,
        channel="inbox" if inbox else "mock",
    )
    store.mark_executed(approval_id, result.model_dump())
    return result
