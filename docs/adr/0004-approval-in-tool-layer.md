# ADR 0004: Enforce approval in the tool layer

**Status:** accepted, 6 Nov 2026

## Context

Sending a report is the one action that leaves the system. Text in the data can try to steer the model, so the model must not be what stands between a request and a send.

## Decision

`send_report_email` (`tools/email.py`) takes only an approval ID. It reads the approved arguments from `app.db`, re-checks the data-sharing policy, and uses the approval ID as the idempotency key. The API separately refuses an analyst, and refuses an approver deciding their own request.

## Alternatives rejected

- **Gate in the graph or the prompt only.** A bug in a node, or a persuaded model, would reach the mail call.
- **Gate in the API route only.** Any other caller of the tool, such as the CLI or the evaluation, would bypass it.

## Consequences

All four tests below are in `tests/test_m5_safety.py`.

- With no approved record, nothing can be sent: `test_the_tool_refuses_without_any_approval` and `test_the_tool_refuses_a_pending_or_rejected_approval`.
- What is sent is what was approved: `test_the_tool_sends_the_approved_arguments_not_the_proposed_ones`.
- A retry cannot double-send: `test_an_approved_send_goes_out_once_however_often_it_is_called`.
- Policy holds even after approval: `test_policy_is_enforced_in_the_tool_even_after_approval`.

Roles are two shared API keys, so "who approved" means "someone holding the approver key", not a named person.
