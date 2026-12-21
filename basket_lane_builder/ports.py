"""Structural adapter interfaces; this module contains no live integrations."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import (
    ApprovalDecision,
    AuditEvent,
    CustomerIdentity,
    DeliveryStatus,
    OrderSummary,
    RefundRequest,
)
from .approval import ApprovalRecord, AuthenticatedPrincipal
from .integration_models import ApprovedRefundCommand, OrderSnapshot, RefundExecutionResult
from .policy import PolicyConfiguration


@runtime_checkable
class CustomerIdentityProvider(Protocol):
    """Read customer identity and principal from trusted host request context.

    Implementations must not parse identity or roles from customer messages or LLM output.
    """

    def current_customer(self) -> CustomerIdentity:
        """Return the customer bound to the authenticated host context."""

    def current_principal(self) -> AuthenticatedPrincipal:
        """Return the principal bound to the authenticated host context."""


@runtime_checkable
class PolicyProvider(Protocol):
    """Provide the authoritative current policy for each evaluation."""

    def current_policy(self) -> PolicyConfiguration:
        """Return validated current policy or raise on unavailable/invalid policy."""


@runtime_checkable
class OrderLookup(Protocol):
    """Retrieve an order summary for an authenticated customer and order ID."""

    def get_order(self, customer: CustomerIdentity, order_id: str) -> OrderSummary | None:
        """Return the authorized order, or None when unavailable to this customer."""


@runtime_checkable
class OrderRepository(Protocol):
    """Return an order and optional revision from the same authoritative read."""

    def get_order_snapshot(self, customer: CustomerIdentity, order_id: str) -> OrderSnapshot | None:
        """Return the authorized order snapshot; revision supports conditional execution."""


@runtime_checkable
class DeliveryTracker(Protocol):
    """Retrieve delivery status after the caller has established order access."""

    def get_delivery(self, customer: CustomerIdentity, order_id: str) -> DeliveryStatus | None:
        """Return delivery status, or None when no status is available."""


@runtime_checkable
class RefundRequester(Protocol):
    """Legacy Stage 1 contract; not used for Stage 4 execution orchestration.

    Stage 4 must use RefundExecutionAdapter so the exact approved command and
    stable idempotency key are explicit.
    """

    def request_refund(self, request: RefundRequest) -> str:
        """Return the adapter's reference for an accepted request."""


@runtime_checkable
class HumanApprover(Protocol):
    """Legacy Stage 1 contract; not an approval authority for Stage 4.

    Stage 4 decisions must be recorded by the authoritative Stage 3 workflow.
    """

    def request_approval(self, request: RefundRequest) -> ApprovalDecision:
        """Return a decision bound to the supplied request ID."""


@runtime_checkable
class HumanReviewProvider(Protocol):
    """Publish an immutable request to a human-review channel.

    This interface publishes work only. Providers must deduplicate publication
    by ``record.request.request_id``: retries after a lost response must not create
    duplicate review work. Decisions must return through the authoritative Stage 3
    ApprovalWorkflow and its host authorizer.
    """

    def publish_for_review(self, record: ApprovalRecord) -> None:
        """Publish the exact request idempotently by approval request ID."""


@runtime_checkable
class RefundExecutionAdapter(Protocol):
    """Execute an approved refund with provider-enforced atomic idempotency.

    Production providers must atomically serialize same-key requests across all
    workers and reject key reuse with a different exact command payload.
    """

    def execute(
        self,
        command: ApprovedRefundCommand,
        idempotency_key: str,
    ) -> RefundExecutionResult:
        """Return confirmed success/failure or UNKNOWN for an ambiguous outcome.

        A repeated key and identical command must return the same logical result;
        reusing a key with different request details must fail without execution.
        If ``command.order_revision`` is set, the adapter must compare it with
        authoritative current state atomically with execution and reject a mismatch.
        """

    def reconcile(
        self,
        command: ApprovedRefundCommand,
        idempotency_key: str,
    ) -> RefundExecutionResult:
        """Resolve a prior UNKNOWN using the exact same key and command.

        Reconciliation must not create a new refund. Return UNKNOWN when the
        provider cannot yet confirm the original operation.
        """


@runtime_checkable
class AuditSink(Protocol):
    """Record a provider-neutral audit event."""

    def record(self, event: AuditEvent) -> None:
        """Persist or otherwise record an audit event."""
