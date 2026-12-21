"""Independent tests for secure human approval state and audit behavior."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from typing import Callable

import pytest

from basket_lane_builder.approval import (
    ApprovalAction,
    ApprovalAuthorizationError,
    ApprovalRecord,
    ApprovalState,
    ApprovalStateError,
    ApprovalWorkflow,
    AuthenticatedPrincipal,
    CommittedAuditFailure,
    InMemoryApprovalStore,
    _request_digest,
)
from basket_lane_builder.models import AuditEvent, RefundRequest


class FixedClock:
    """Mutable deterministic UTC clock for expiry tests."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class RecordingAudit:
    """Collect immutable audit events without external storage."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)


class FailingAudit:
    """Audit sink that fails with a stable cause for failure-path tests."""

    def __init__(self) -> None:
        self.error = RuntimeError("audit backend unavailable")

    def record(self, event: AuditEvent) -> None:
        del event
        raise self.error


class RoleAuthorizer:
    """Test-only host authorizer backed by trusted subject permissions."""

    def __init__(self) -> None:
        self.permissions = {
            "staff-17": frozenset({"approve", "reject", "cancel"}),
            "customer-17": frozenset({"create"}),
        }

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
        return customer_subject == "customer-17" and "create" in self.permissions.get(principal.subject, ())

    def is_authorized(
        self,
        principal: AuthenticatedPrincipal,
        request: RefundRequest,
        action: ApprovalAction,
    ) -> bool:
        del request
        return action.value in self.permissions.get(principal.subject, ())


NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
APPROVER = AuthenticatedPrincipal("staff-17", frozenset({"refund-approver"}), NOW)
CUSTOMER_PRINCIPAL = AuthenticatedPrincipal("customer-17", frozenset(), NOW)


def make_workflow(
    clock: Callable[[], datetime] | None = None,
) -> tuple[ApprovalWorkflow, InMemoryApprovalStore, RecordingAudit, FixedClock]:
    fixed_clock = FixedClock(NOW)
    store = InMemoryApprovalStore(clock=fixed_clock)
    audit = RecordingAudit()
    workflow = ApprovalWorkflow(store, RoleAuthorizer(), audit, clock or fixed_clock)
    return workflow, store, audit, fixed_clock


def create_request(workflow: ApprovalWorkflow):
    return workflow.create_request(
        initiator=CUSTOMER_PRINCIPAL,
        customer_subject="customer-17",
        order_id="ORDER-17",
        amount=Decimal("125.40"),
        currency="USD",
        reason="Item arrived damaged",
        expires_in=timedelta(minutes=15),
    )


def test_request_ids_are_unique_and_unpredictable_format() -> None:
    workflow, _, _, _ = make_workflow()

    first = create_request(workflow)
    second = create_request(workflow)

    assert first.request.request_id != second.request.request_id
    assert first.request.request_id.startswith("refund-approval-")
    assert len(first.request.request_id.removeprefix("refund-approval-")) == 32


def test_request_snapshot_binds_exact_details_and_decimal_amount() -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    assert record.request == RefundRequest(
        record.request.request_id,
        "customer-17",
        "ORDER-17",
        Decimal("125.40"),
        "USD",
        "Item arrived damaged",
    )
    assert record.request.amount == Decimal("125.40")
    assert record.request_digest == workflow.get(record.request.request_id).request_digest


def test_request_details_are_immutable() -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    with pytest.raises(FrozenInstanceError):
        record.request.amount = Decimal("1.00")  # type: ignore[misc]


def test_unauthorized_approver_attempt_does_not_change_state_or_audit() -> None:
    workflow, _, audit, _ = make_workflow()
    record = create_request(workflow)
    initial_count = len(audit.events)

    with pytest.raises(ApprovalAuthorizationError):
        workflow.approve(record.request.request_id, CUSTOMER_PRINCIPAL)

    assert workflow.get(record.request.request_id).state is ApprovalState.PENDING
    assert len(audit.events) == initial_count


def test_forged_or_untrusted_principal_claims_do_not_override_host_authorizer() -> None:
    workflow, _, audit, _ = make_workflow()
    forged = AuthenticatedPrincipal("attacker", frozenset({"refund-approver"}), NOW)

    with pytest.raises(ApprovalAuthorizationError):
        workflow.create_request(
            forged, "customer-17", "ORDER-17", Decimal("10"), "USD", "reason", timedelta(minutes=5)
        )

    assert audit.events == []


def test_unauthorized_request_creation_does_not_store_or_audit() -> None:
    workflow, store, audit, _ = make_workflow()

    with pytest.raises(ApprovalAuthorizationError):
        workflow.create_request(
            APPROVER, "customer-17", "ORDER-17", Decimal("10"), "USD", "reason", timedelta(minutes=5)
        )

    assert store._records == {}
    assert audit.events == []


@pytest.mark.parametrize("authorization_result", [None, "truthy but not bool"])
def test_non_boolean_authorization_result_does_not_authorize_decision(authorization_result: object) -> None:
    class NonBooleanAuthorizer(RoleAuthorizer):
        def is_authorized(
            self,
            principal: AuthenticatedPrincipal,
            request: RefundRequest,
            action: ApprovalAction,
        ) -> bool:
            del principal, request, action
            return authorization_result  # type: ignore[return-value]

    fixed_clock = FixedClock(NOW)
    store = InMemoryApprovalStore(clock=fixed_clock)
    audit = RecordingAudit()
    workflow = ApprovalWorkflow(store, NonBooleanAuthorizer(), audit, fixed_clock)
    record = create_request(workflow)

    with pytest.raises(ApprovalAuthorizationError):
        workflow.approve(record.request.request_id, APPROVER)

    assert workflow.get(record.request.request_id).state is ApprovalState.PENDING


def test_non_boolean_authorization_result_does_not_authorize_creation() -> None:
    class NonBooleanAuthorizer(RoleAuthorizer):
        def is_authorized_to_create(
            self,
            principal: AuthenticatedPrincipal,
            customer_subject: str,
            order_id: str,
            amount: Decimal,
            currency: str,
            reason: str,
        ) -> bool:
            del principal, customer_subject, order_id, amount, currency, reason
            return "truthy but not bool"  # type: ignore[return-value]

    fixed_clock = FixedClock(NOW)
    store = InMemoryApprovalStore(clock=fixed_clock)
    audit = RecordingAudit()
    workflow = ApprovalWorkflow(store, NonBooleanAuthorizer(), audit, fixed_clock)

    with pytest.raises(ApprovalAuthorizationError):
        workflow.create_request(
            CUSTOMER_PRINCIPAL, "customer-17", "ORDER-17", Decimal("10"), "USD", "reason", timedelta(minutes=5)
        )

    assert store._records == {}
    assert audit.events == []


def test_approved_decision_records_state_and_actor() -> None:
    workflow, _, audit, _ = make_workflow()
    record = create_request(workflow)

    approved = workflow.approve(record.request.request_id, APPROVER, "Reviewed evidence")

    assert approved.state is ApprovalState.APPROVED
    assert approved.actor_subject == APPROVER.subject
    assert approved.note == "Reviewed evidence"
    assert approved.transitioned_at == NOW
    assert len(audit.events) == 2


def test_rejected_decision_records_state() -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    rejected = workflow.reject(record.request.request_id, APPROVER, "Outside policy")

    assert rejected.state is ApprovalState.REJECTED
    assert rejected.actor_subject == APPROVER.subject


def test_cancellation_records_terminal_state() -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    cancelled = workflow.cancel(record.request.request_id, APPROVER, "Customer withdrew request")

    assert cancelled.state is ApprovalState.CANCELLED


def test_expired_request_transitions_to_expired_instead_of_approved() -> None:
    workflow, _, _, clock = make_workflow()
    record = create_request(workflow)
    clock.now = record.expires_at + timedelta(microseconds=1)

    expired = workflow.approve(record.request.request_id, APPROVER)

    assert expired.state is ApprovalState.EXPIRED


def test_expiry_boundary_now_equal_to_expires_at_is_expired() -> None:
    workflow, _, _, clock = make_workflow()
    record = create_request(workflow)
    clock.now = record.expires_at

    expired = workflow.reject(record.request.request_id, APPROVER)

    assert expired.state is ApprovalState.EXPIRED
    assert expired.transitioned_at == record.expires_at


def test_atomic_store_expiry_check_closes_time_of_check_time_of_use_race() -> None:
    clock = FixedClock(NOW)

    class AdvancingStore(InMemoryApprovalStore):
        advance_to: datetime | None = None

        def transition_pending(self, *args, **kwargs):
            if self.advance_to is not None:
                clock.now = self.advance_to
                self.advance_to = None
            return super().transition_pending(*args, **kwargs)

    store = AdvancingStore(clock=clock)
    audit = RecordingAudit()
    workflow = ApprovalWorkflow(store, RoleAuthorizer(), audit, clock)
    record = create_request(workflow)
    store.advance_to = record.expires_at

    result = workflow.approve(record.request.request_id, APPROVER)

    assert result.state is ApprovalState.EXPIRED
    assert result.transitioned_at == record.expires_at


@pytest.mark.parametrize("terminal_action", ["approve", "reject", "cancel"])
def test_duplicate_or_replayed_decision_is_rejected(terminal_action: str) -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)
    action = getattr(workflow, terminal_action)
    action(record.request.request_id, APPROVER)

    with pytest.raises(ApprovalStateError):
        action(record.request.request_id, APPROVER)


def test_terminal_state_cannot_be_transitioned_again() -> None:
    workflow, store, _, _ = make_workflow()
    record = create_request(workflow)
    workflow.approve(record.request.request_id, APPROVER)

    result = store.transition_pending(
        record.request.request_id,
        ApprovalState.CANCELLED,
        NOW,
        APPROVER.subject,
    )

    assert result is None
    assert workflow.get(record.request.request_id).state is ApprovalState.APPROVED


def test_store_rejects_transition_back_to_pending() -> None:
    workflow, store, _, _ = make_workflow()
    record = create_request(workflow)

    with pytest.raises(ValueError, match="terminal ApprovalState"):
        store.transition_pending(
            record.request.request_id,
            ApprovalState.PENDING,
            NOW,
            APPROVER.subject,
        )


@pytest.mark.parametrize("target", [None, "approved", object()])
def test_store_rejects_invalid_terminal_transition_state(target: object) -> None:
    workflow, store, _, _ = make_workflow()
    record = create_request(workflow)

    with pytest.raises(ValueError, match="terminal ApprovalState"):
        store.transition_pending(  # type: ignore[arg-type]
            record.request.request_id,
            target,
            NOW,
            APPROVER.subject,
        )


def test_approval_record_rejects_invalid_state() -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    with pytest.raises(ValueError, match="state must be an ApprovalState"):
        replace(record, state="approved")  # type: ignore[arg-type]


@pytest.mark.parametrize("digest", ["z" * 64, "0" * 64])
def test_approval_record_rejects_invalid_or_mismatched_digest(digest: str) -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    with pytest.raises(ValueError, match="request_digest"):
        replace(record, request_digest=digest)


def test_store_revalidates_request_digest_on_entry() -> None:
    workflow, store, _, _ = make_workflow()
    record = create_request(workflow)
    corrupted = replace(record, request_digest=_request_digest(record.request))
    object.__setattr__(corrupted, "request_digest", "0" * 64)

    with pytest.raises(ValueError, match="digest does not match"):
        store.create(corrupted)


def test_concurrent_decisions_allow_exactly_one_terminal_transition() -> None:
    workflow, _, audit, _ = make_workflow()
    record = create_request(workflow)
    barrier = Barrier(2)

    def attempt(action: str) -> str:
        barrier.wait()
        try:
            getattr(workflow, action)(record.request.request_id, APPROVER)
            return "success"
        except ApprovalStateError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(attempt, ["approve", "reject"]))

    assert outcomes.count("success") == 1
    assert outcomes.count("rejected") == 1
    assert workflow.get(record.request.request_id).state in {ApprovalState.APPROVED, ApprovalState.REJECTED}
    assert len(audit.events) == 2


def test_audit_events_include_creation_and_transition_binding() -> None:
    workflow, _, audit, _ = make_workflow()
    record = create_request(workflow)
    workflow.approve(record.request.request_id, APPROVER)

    created, transitioned = audit.events
    assert created.event_type == "approval_request_created"
    assert created.actor_subject == CUSTOMER_PRINCIPAL.subject
    assert created.request_id == record.request.request_id
    assert dict(created.details) == {
        "previous_state": "none",
        "new_state": "pending",
        "request_digest": record.request_digest,
    }
    assert transitioned.event_type == "approval_state_transition"
    assert transitioned.actor_subject == APPROVER.subject
    assert transitioned.request_id == record.request.request_id
    assert dict(transitioned.details) == {
        "previous_state": "pending",
        "new_state": "approved",
        "request_digest": record.request_digest,
    }
    assert created.occurred_at.tzinfo is timezone.utc
    assert transitioned.occurred_at.tzinfo is timezone.utc


def test_audit_events_are_immutable() -> None:
    workflow, _, audit, _ = make_workflow()
    record = create_request(workflow)
    workflow.approve(record.request.request_id, APPROVER)

    with pytest.raises(FrozenInstanceError):
        audit.events[-1].actor_subject = "forged"  # type: ignore[misc]


def test_audit_failure_after_creation_reports_committed_record_and_cause() -> None:
    fixed_clock = FixedClock(NOW)
    store = InMemoryApprovalStore(clock=fixed_clock)
    failing_audit = FailingAudit()
    workflow = ApprovalWorkflow(store, RoleAuthorizer(), failing_audit, fixed_clock)

    with pytest.raises(CommittedAuditFailure) as caught:
        create_request(workflow)

    assert caught.value.committed is True
    assert caught.value.operation == "request creation"
    assert caught.value.__cause__ is failing_audit.error
    assert store.get(caught.value.record.request.request_id) == caught.value.record


def test_audit_failure_after_decision_reports_committed_state_and_cause() -> None:
    fixed_clock = FixedClock(NOW)
    store = InMemoryApprovalStore(clock=fixed_clock)
    audit = RecordingAudit()
    workflow = ApprovalWorkflow(store, RoleAuthorizer(), audit, fixed_clock)
    record = create_request(workflow)
    failing_audit = FailingAudit()
    workflow._audit_sink = failing_audit

    with pytest.raises(CommittedAuditFailure) as caught:
        workflow.approve(record.request.request_id, APPROVER)

    assert caught.value.committed is True
    assert caught.value.operation == "state transition"
    assert caught.value.__cause__ is failing_audit.error
    assert store.get(record.request.request_id).state is ApprovalState.APPROVED


def test_no_refund_execution_is_part_of_approval_workflow() -> None:
    workflow, _, _, _ = make_workflow()
    record = create_request(workflow)

    approved = workflow.approve(record.request.request_id, APPROVER)

    assert approved.state is ApprovalState.APPROVED
    assert not hasattr(workflow, "request_refund")
