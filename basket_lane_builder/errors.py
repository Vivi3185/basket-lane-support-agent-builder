"""Provider-neutral failures for Stage 4 orchestration and adapters."""

from __future__ import annotations

from .integration_models import ApprovedRefundCommand, RefundExecutionResult


class IntegrationError(RuntimeError):
    """Base error for a required adapter or orchestration dependency failure."""


class CustomerOrderAccessError(IntegrationError):
    """Raised when an order is unavailable or does not belong to the trusted customer."""


class AdapterUnavailable(IntegrationError):
    """Adapter could not service the operation; no authorization fallback is allowed."""


class AdapterTimeout(IntegrationError):
    """Adapter timed out; a refund execution outcome may be unknown."""


class ApprovalNotExecutable(IntegrationError):
    """Authoritative approval record is absent, mismatched, or not executable."""


class ApprovalPublicationError(IntegrationError):
    """Approval exists but could not be published to the human review provider."""

    def __init__(self, request_id: str) -> None:
        super().__init__("approval request was created but review publication failed")
        self.request_id = request_id


class IdempotencyConflictError(IntegrationError):
    """An idempotency key was reused with different exact refund details."""


class ExecutionAuditFailure(IntegrationError):
    """Audit write failed before or after an execution attempt.

    ``execution_result`` is None when the pre-execution audit failed and no
    adapter call was made. Otherwise the refund adapter was called and its outcome
    is included; callers must preserve the same request ID for any retry.
    """

    def __init__(
        self,
        command: ApprovedRefundCommand,
        execution_result: RefundExecutionResult | None,
    ) -> None:
        action = "before execution" if execution_result is None else "after execution attempt"
        super().__init__(f"audit recording failed {action} for approval {command.idempotency_key}")
        self.command = command
        self.execution_result = execution_result
