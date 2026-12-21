"""Test-only in-memory adapter fakes; none connects to an external service."""

from __future__ import annotations

import threading
from decimal import Decimal

from ..approval import ApprovalAction, ApprovalRecord, AuthenticatedPrincipal
from ..errors import AdapterTimeout, IdempotencyConflictError
from ..integration_models import ApprovedRefundCommand, OrderSnapshot, RefundExecutionResult, RefundExecutionStatus
from ..models import AuditEvent, CustomerIdentity, DeliveryStatus, OrderSummary, RefundRequest
from ..policy import PolicyConfiguration


class FakeCustomerIdentityProvider:
    """Return identities configured by a test, never from message text."""

    def __init__(self, customer: CustomerIdentity, principal: AuthenticatedPrincipal) -> None:
        self.customer = customer
        self.principal = principal
        self.error: Exception | None = None

    def current_customer(self) -> CustomerIdentity:
        if self.error:
            raise self.error
        return self.customer

    def current_principal(self) -> AuthenticatedPrincipal:
        if self.error:
            raise self.error
        return self.principal


class FakeOrderLookup:
    """Return self-contained test orders by ID."""

    def __init__(self, orders: list[OrderSummary]) -> None:
        self.orders = {order.order_id: order for order in orders}
        self.revisions = {order.order_id: "revision-1" for order in orders}
        self.error: Exception | None = None

    def get_order(self, customer: CustomerIdentity, order_id: str) -> OrderSummary | None:
        del customer
        if self.error:
            raise self.error
        return self.orders.get(order_id)

    def get_order_snapshot(self, customer: CustomerIdentity, order_id: str) -> OrderSnapshot | None:
        order = self.get_order(customer, order_id)
        return None if order is None else OrderSnapshot(order, self.revisions.get(order_id))


class FakeDeliveryTracker:
    """Return configured delivery status without contacting a courier."""

    def __init__(self, deliveries: list[DeliveryStatus] | None = None) -> None:
        self.deliveries = {delivery.order_id: delivery for delivery in deliveries or []}
        self.error: Exception | None = None

    def get_delivery(self, customer: CustomerIdentity, order_id: str) -> DeliveryStatus | None:
        del customer
        if self.error:
            raise self.error
        return self.deliveries.get(order_id)


class FakePolicyProvider:
    """Supply an in-memory validated policy for tests."""

    def __init__(self, policy: PolicyConfiguration) -> None:
        self.policy = policy
        self.error: Exception | None = None

    def current_policy(self) -> PolicyConfiguration:
        if self.error:
            raise self.error
        return self.policy


class FakeHumanReviewProvider:
    """Test-only idempotent publisher; it cannot decide approval requests."""

    def __init__(self) -> None:
        self.records: list[ApprovalRecord] = []
        self.error: Exception | None = None
        self.lose_next_response = False
        self._published_ids: set[str] = set()

    def publish_for_review(self, record: ApprovalRecord) -> None:
        if self.error:
            raise self.error
        request_id = record.request.request_id
        if request_id not in self._published_ids:
            self._published_ids.add(request_id)
            self.records.append(record)
        if self.lose_next_response:
            self.lose_next_response = False
            raise AdapterTimeout("fake review publication response was lost after delivery")


class FakeApprovalAuthorizer:
    """Test-only host authorizer using an explicit subject/action allowlist."""

    def __init__(self, permissions: dict[str, frozenset[str]]) -> None:
        self.permissions = permissions

    def is_authorized_to_create(
        self,
        principal: AuthenticatedPrincipal,
        customer_subject: str,
        order_id: str,
        amount: Decimal,
        currency: str,
        reason: str,
    ) -> bool:
        del order_id, amount, currency, reason
        return principal.subject == customer_subject and "create" in self.permissions.get(principal.subject, ())

    def is_authorized(
        self,
        principal: AuthenticatedPrincipal,
        request: RefundRequest,
        action: ApprovalAction,
    ) -> bool:
        del request
        return action.value in self.permissions.get(principal.subject, ())


class FakeRefundExecutionAdapter:
    """Thread-safe fake ledger with idempotent retries and conflict detection."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._results: dict[str, tuple[tuple[object, ...], RefundExecutionResult]] = {}
        self.call_count = 0
        self.execution_count = 0
        self.reconcile_count = 0
        self.last_call: tuple[ApprovedRefundCommand, str] | None = None
        self.next_result = RefundExecutionResult(
            RefundExecutionStatus.CONFIRMED_SUCCESS,
            provider_reference="ref_FAKE-REFUND-1",
        )
        self.next_error: Exception | None = None
        self.lose_next_response = False
        self.current_order_revisions: dict[str, str] = {}

    @staticmethod
    def _fingerprint(command: ApprovedRefundCommand) -> tuple[object, ...]:
        request = command.request
        return (
            request.request_id,
            request.customer_subject,
            request.order_id,
            request.amount,
            request.currency,
            request.reason,
            command.request_digest,
            command.approved_at,
            command.order_revision,
        )

    def execute(self, command: ApprovedRefundCommand, idempotency_key: str) -> RefundExecutionResult:
        with self._lock:
            self.call_count += 1
            self.last_call = (command, idempotency_key)
            if idempotency_key != command.request.request_id:
                raise IdempotencyConflictError("idempotency key must equal approval request ID")
            fingerprint = self._fingerprint(command)
            previous = self._results.get(idempotency_key)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise IdempotencyConflictError("idempotency key reused with different request details")
                return previous[1]
            if self.next_error is not None:
                error = self.next_error
                self.next_error = None
                raise error
            current_revision = self.current_order_revisions.get(command.request.order_id)
            if command.order_revision is not None and current_revision != command.order_revision:
                result = RefundExecutionResult(
                    RefundExecutionStatus.CONFIRMED_FAILURE,
                    failure_code="order_revision_mismatch",
                )
                self._results[idempotency_key] = (fingerprint, result)
                return result
            result = self.next_result
            self._results[idempotency_key] = (fingerprint, result)
            if result.status is RefundExecutionStatus.CONFIRMED_SUCCESS:
                self.execution_count += 1
            if self.lose_next_response:
                self.lose_next_response = False
                raise AdapterTimeout("fake response was lost after refund commitment")
            return result

    def reconcile(self, command: ApprovedRefundCommand, idempotency_key: str) -> RefundExecutionResult:
        with self._lock:
            self.reconcile_count += 1
            self.last_call = (command, idempotency_key)
            if idempotency_key != command.request.request_id:
                raise IdempotencyConflictError("idempotency key must equal approval request ID")
            previous = self._results.get(idempotency_key)
            if previous is None:
                return RefundExecutionResult(RefundExecutionStatus.UNKNOWN, failure_code="no_result_yet")
            if previous[0] != self._fingerprint(command):
                raise IdempotencyConflictError("idempotency key reused with different request details")
            return previous[1]


class FakeAuditSink:
    """Collect immutable audit events and optionally fail a selected event type."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []
        self.fail_event_type: str | None = None

    def record(self, event: AuditEvent) -> None:
        if event.event_type == self.fail_event_type:
            raise RuntimeError("fake audit sink failure")
        self.events.append(event)
