"""Repository contract tests use SQLite as a portable test double, not as PostgreSQL proof."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import threading
import uuid

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from basket_lane_builder.approval import (
    ApprovalAuditRolledBack, ApprovalState, ApprovalWorkflow, AuthenticatedPrincipal,
)
from basket_lane_builder.conversation_models import ConversationIntent, ConversationState, ConversationTurn, TurnRole
from basket_lane_builder.errors import IntegrationError
from basket_lane_builder.models import AuditEvent
from basket_lane_builder.persistence.base import Base
from basket_lane_builder.persistence.contracts import PersistenceScope, ProtectedPayload
from basket_lane_builder.persistence.models import (
    ApprovalRecordRow, AuditEventRow, IdempotencyRecord, OutboxEvent, RefundIntakeKey, RefundRequestRow, Tenant,
)
from basket_lane_builder.persistence.outbox import OutboxConflict, SqlAlchemyOutboxStore
from basket_lane_builder.persistence.repositories import AuditEventConflict
from basket_lane_builder.persistence.repositories import (
    SqlAlchemyApprovalStore, SqlAlchemyAuditSink, SqlAlchemyConversationStateStore,
    SqlAlchemyIdempotencyStore, SqlAlchemyRefundIntakeStore,
)
from basket_lane_builder.persistence.session import create_session_factory, session_scope
from basket_lane_builder.persistence.unit_of_work import SqlAlchemyUnitOfWork


ROOT = Path(__file__).resolve().parents[1]


class StubIdentityMapper:
    """Reversible deterministic identity mapper for tests only."""

    def __init__(self) -> None:
        self._reverse: dict[tuple[uuid.UUID, str, bytes], str] = {}

    def reference_for(self, tenant_id: uuid.UUID, kind: str, value: str) -> bytes:
        reference = hashlib.sha256(f"{tenant_id}:{kind}:{value}".encode()).digest()
        self._reverse[(tenant_id, kind, reference)] = value
        return reference

    def value_for(self, tenant_id: uuid.UUID, kind: str, reference: bytes) -> str:
        return self._reverse[(tenant_id, kind, reference)]


class StubProtector:
    """Reversible test fixture only; this is not encryption or production protection."""

    def protect(self, purpose: str, plaintext: bytes) -> ProtectedPayload:
        return ProtectedPayload(b"test-only\0" + purpose.encode() + b"\0" + plaintext, "test-key")

    def unprotect(self, purpose: str, payload: bytes) -> bytes:
        prefix = b"test-only\0" + purpose.encode() + b"\0"
        if not payload.startswith(prefix):
            raise ValueError("wrong test purpose")
        return payload[len(prefix):]


class AllowAuthorizer:
    def is_authorized_to_create(self, *_args) -> bool:
        return True

    def is_authorized(self, *_args) -> bool:
        return True


def setup_database(*, file_backed: bool = False):
    path = ROOT / f".repo-test-{uuid.uuid4().hex}.sqlite" if file_backed else None
    url = f"sqlite:///{path.as_posix()}" if path else "sqlite:///:memory:"
    engine = create_engine(url, connect_args={"timeout": 10} if file_backed else {})

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    tenant_id = uuid.uuid4()
    with session_scope(factory) as session:
        session.add(Tenant(id=tenant_id, tenant_key=f"tenant-{tenant_id}"))
    scope = PersistenceScope(tenant_id, "test-host", StubIdentityMapper(), StubProtector())
    return engine, factory, scope, path


def close_database(engine, path: Path | None) -> None:
    engine.dispose()
    if path is not None:
        path.unlink(missing_ok=True)


def fixed_clock() -> datetime:
    return datetime.now(timezone.utc)


def principal(subject: str = "customer-1") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(subject, frozenset({"customer"}), fixed_clock())


def build_approval(factory, scope, *, audit=None):
    store = SqlAlchemyApprovalStore(factory, scope)
    sink = audit or SqlAlchemyAuditSink(factory, scope)
    workflow = ApprovalWorkflow(store, AllowAuthorizer(), sink, fixed_clock)
    with SqlAlchemyUnitOfWork(factory):
        record = workflow.create_request(
            principal(), "customer-1", "order-1", Decimal("50.00"), "INR", "damaged item", timedelta(days=7)
        )
    return store, sink, workflow, record


def test_conversation_state_roundtrip_cas_and_tenant_customer_isolation():
    engine, factory, scope, path = setup_database()
    try:
        store = SqlAlchemyConversationStateStore(factory, scope)
        first = ConversationState("session-1", "customer-1").next_version(
            active_intent=ConversationIntent.REFUND,
            turns=(ConversationTurn(TurnRole.USER, "refund please"),),
        )
        assert store.save(first, expected_version=0) == first
        assert store.load("session-1", "customer-1") == first
        assert store.load("session-1", "customer-other") is None
        second = first.next_version(reason="damaged item")
        assert store.save(second, expected_version=1) == second
        with pytest.raises(IntegrationError, match="stale conversation"):
            store.save(first.next_version(reason="old write"), expected_version=1)
        other_scope = PersistenceScope(uuid.uuid4(), scope.issuer, scope.identity_mapper, scope.protector)
        assert SqlAlchemyConversationStateStore(factory, other_scope).load("session-1", "customer-1") is None
    finally:
        close_database(engine, path)


def test_concurrent_conversation_cas_allows_only_one_update():
    engine, factory, scope, path = setup_database(file_backed=True)
    try:
        store = SqlAlchemyConversationStateStore(factory, scope)
        first = ConversationState("session-race", "customer-1").next_version()
        store.save(first, 0)
        barrier = threading.Barrier(2)

        def update_state(reason: str):
            barrier.wait()
            candidate = first.next_version(reason=reason)
            try:
                return store.save(candidate, expected_version=1).reason
            except IntegrationError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update_state, ("reason-a", "reason-b")))
        assert sum(result is not None for result in results) == 1
        assert store.load("session-race", "customer-1").version == 2
    finally:
        close_database(engine, path)


def test_durable_approval_preserves_exact_request_and_digest():
    engine, factory, scope, path = setup_database()
    try:
        store, _sink, _workflow, created = build_approval(factory, scope)
        loaded = store.get(created.request.request_id)
        assert loaded == created
        assert loaded.request.amount == Decimal("50.00")
        assert loaded.request.customer_subject == "customer-1"
        assert loaded.request.order_id == "order-1"
        assert loaded.request.reason == "damaged item"
    finally:
        close_database(engine, path)


def test_durable_approval_mutation_requires_explicit_unit_of_work():
    engine, factory, scope, path = setup_database()
    try:
        store = SqlAlchemyApprovalStore(factory, scope)
        workflow = ApprovalWorkflow(store, AllowAuthorizer(), SqlAlchemyAuditSink(factory, scope), fixed_clock)
        with pytest.raises(IntegrationError, match="require SqlAlchemyUnitOfWork"):
            workflow.create_request(
                principal(), "customer-1", "order-1", Decimal("10"), "INR", "reason", timedelta(days=1)
            )
        assert store.get("unknown") is None
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(RefundRequestRow)) == 0
    finally:
        close_database(engine, path)


def test_workflow_approval_transition_commits_state_audit_and_outbox_together():
    engine, factory, scope, path = setup_database()
    try:
        store, _sink, workflow, record = build_approval(factory, scope)
        with SqlAlchemyUnitOfWork(factory):
            approved = workflow.approve(record.request.request_id, principal("manager-1"))
        assert approved.state is ApprovalState.APPROVED
        assert store.get(record.request.request_id).state is ApprovalState.APPROVED
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(AuditEventRow)) == 2
            assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 2
    finally:
        close_database(engine, path)


def test_approval_transition_is_atomic_and_replay_safe():
    engine, factory, scope, path = setup_database(file_backed=True)
    try:
        store, _sink, _workflow, record = build_approval(factory, scope)
        barrier = threading.Barrier(2)

        def decide(target: ApprovalState):
            barrier.wait()
            try:
                with SqlAlchemyUnitOfWork(factory):
                    return store.transition_pending(
                        record.request.request_id, target, datetime.now(timezone.utc), "manager-1"
                    )
            except IntegrationError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(decide, (ApprovalState.APPROVED, ApprovalState.REJECTED)))
        successful = [row for row in results if row is not None]
        assert len(successful) == 1
        assert successful[0].state in {ApprovalState.APPROVED, ApprovalState.REJECTED}
        with SqlAlchemyUnitOfWork(factory):
            replayed = store.transition_pending(
                record.request.request_id, ApprovalState.CANCELLED, datetime.now(timezone.utc), "manager-2"
            )
        assert replayed is None
    finally:
        close_database(engine, path)


def test_approval_expiry_is_decided_in_the_atomic_database_update():
    engine, factory, scope, path = setup_database()
    try:
        store = SqlAlchemyApprovalStore(factory, scope)
        old_clock = lambda: datetime(2020, 1, 1, tzinfo=timezone.utc)
        workflow = ApprovalWorkflow(store, AllowAuthorizer(), SqlAlchemyAuditSink(factory, scope), old_clock)
        with SqlAlchemyUnitOfWork(factory):
            record = workflow.create_request(
                principal(), "customer-1", "order-expired", Decimal("15"), "INR", "reason", timedelta(days=1)
            )
        with SqlAlchemyUnitOfWork(factory):
            transition = store.transition_pending(
                record.request.request_id, ApprovalState.APPROVED,
                datetime(2020, 1, 1, 0, 1, tzinfo=timezone.utc), "manager-1",
            )
        assert transition is not None and transition.state is ApprovalState.EXPIRED
    finally:
        close_database(engine, path)


def test_durable_refund_intake_deduplicates_and_rejects_identity_mismatch():
    engine, factory, scope, path = setup_database()
    try:
        approval_store = SqlAlchemyApprovalStore(factory, scope)
        audit = SqlAlchemyAuditSink(factory, scope)
        workflow = ApprovalWorkflow(approval_store, AllowAuthorizer(), audit, fixed_clock)
        intake = SqlAlchemyRefundIntakeStore(factory, scope)
        from basket_lane_builder.orchestration import SupportOrchestrator
        key, identity = SupportOrchestrator._intake_identity(
            "customer-1", "order-1", Decimal("50.0"), "INR", "damaged item"
        )
        created = intake.get_or_create(key, identity, lambda: workflow.create_request(
            principal(), "customer-1", "order-1", Decimal("50.0"), "INR", "damaged item", timedelta(days=5)
        ))
        duplicate = intake.get_or_create(key, identity, lambda: pytest.fail("duplicate must not create approval"))
        assert created[0] == duplicate[0]
        assert created[1:] == (True, False)
        assert duplicate[1:] == (False, False)
        assert intake.is_known(created[0])
        with pytest.raises(IntegrationError, match="digest mismatch"):
            intake.get_or_create(key, identity + " ", lambda: pytest.fail("mismatch must fail"))
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(RefundRequestRow)) == 1
            assert session.scalar(select(func.count()).select_from(RefundIntakeKey)) == 1
    finally:
        close_database(engine, path)


def test_concurrent_equivalent_intake_creates_one_approval():
    engine, factory, scope, path = setup_database(file_backed=True)
    try:
        approval_store = SqlAlchemyApprovalStore(factory, scope)
        audit = SqlAlchemyAuditSink(factory, scope)
        workflow = ApprovalWorkflow(approval_store, AllowAuthorizer(), audit, fixed_clock)
        intake = SqlAlchemyRefundIntakeStore(factory, scope)
        from basket_lane_builder.orchestration import SupportOrchestrator
        key, identity = SupportOrchestrator._intake_identity(
            "customer-1", "order-1", Decimal("50"), "INR", "x"
        )
        created_count = 0
        count_lock = threading.Lock()

        def factory_record():
            nonlocal created_count
            with count_lock:
                created_count += 1
            return workflow.create_request(principal(), "customer-1", "order-1", Decimal("50"), "INR", "x", timedelta(days=3))

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _i: intake.get_or_create(key, identity, factory_record), range(4)))
        assert len({item[0] for item in results}) == 1
        assert created_count == 1
        assert sum(item[1] for item in results) == 1
    finally:
        close_database(engine, path)


def test_approval_audit_and_outbox_rollback_together_in_unit_of_work():
    engine, factory, scope, path = setup_database()
    try:
        approval_store = SqlAlchemyApprovalStore(factory, scope)
        audit = SqlAlchemyAuditSink(factory, scope)
        with pytest.raises(RuntimeError, match="abort transaction"):
            with SqlAlchemyUnitOfWork(factory):
                record = ApprovalWorkflow(
                    approval_store, AllowAuthorizer(), audit, fixed_clock
                ).create_request(principal(), "customer-1", "order-1", Decimal("20"), "INR", "reason", timedelta(days=1))
                assert record.request.request_id
                raise RuntimeError("abort transaction")
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(RefundRequestRow)) == 0
            assert session.scalar(select(func.count()).select_from(ApprovalRecordRow)) == 0
            assert session.scalar(select(func.count()).select_from(AuditEventRow)) == 0
            assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 0
    finally:
        close_database(engine, path)


def test_audit_failure_inside_uow_is_reported_as_rolled_back():
    engine, factory, scope, path = setup_database()
    try:
        approval_store = SqlAlchemyApprovalStore(factory, scope)

        class FailingAudit(SqlAlchemyAuditSink):
            def record(self, _event):
                raise OSError("test audit failure")

        workflow = ApprovalWorkflow(approval_store, AllowAuthorizer(), FailingAudit(factory, scope), fixed_clock)
        with pytest.raises(ApprovalAuditRolledBack) as caught:
            with SqlAlchemyUnitOfWork(factory):
                workflow.create_request(principal(), "customer-1", "order-1", Decimal("20"), "INR", "reason", timedelta(days=1))
        assert caught.value.committed is False
        assert isinstance(caught.value.__cause__, OSError)
        assert approval_store.get(caught.value.record.request.request_id) is None
    finally:
        close_database(engine, path)


def test_transition_audit_failure_rolls_back_approval_and_outbox():
    engine, factory, scope, path = setup_database()
    try:
        store, _normal_sink, workflow, record = build_approval(factory, scope)

        class FailingAudit(SqlAlchemyAuditSink):
            def record(self, _event):
                raise OSError("test transition audit failure")

        failing_workflow = ApprovalWorkflow(store, AllowAuthorizer(), FailingAudit(factory, scope), fixed_clock)
        with pytest.raises(ApprovalAuditRolledBack) as caught:
            with SqlAlchemyUnitOfWork(factory):
                failing_workflow.approve(record.request.request_id, principal("manager-1"))
        assert caught.value.committed is False
        assert store.get(record.request.request_id).state is ApprovalState.PENDING
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(AuditEventRow)) == 1
            assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 1
    finally:
        close_database(engine, path)


def test_audit_events_append_and_stage_outbox_once():
    engine, factory, scope, path = setup_database()
    try:
        sink = SqlAlchemyAuditSink(factory, scope)
        event_value = AuditEvent(
            event_id="event-test-1", event_type="approval_request_created",
            occurred_at=datetime.now(timezone.utc), actor_subject="manager-1",
            request_id="request-1", details=(("new_state", "pending"),),
        )
        sink.record(event_value)
        sink.record(event_value)
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(AuditEventRow)) == 1
            assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 1
        changed = AuditEvent(
            event_id=event_value.event_id, event_type=event_value.event_type,
            occurred_at=event_value.occurred_at, actor_subject=event_value.actor_subject,
            request_id=event_value.request_id, details=(("new_state", "rejected"),),
        )
        with pytest.raises(AuditEventConflict, match="audit event ID was reused"):
            sink.record(changed)
    finally:
        close_database(engine, path)


def test_outbox_dedupe_leases_expiry_and_payload_conflicts():
    engine, factory, scope, path = setup_database()
    try:
        outbox = SqlAlchemyOutboxStore(factory, scope)
        payload = scope.protector.protect(f"basket-lane:{scope.tenant_id}:outbox-event", b"opaque-payload").ciphertext
        changed_payload = scope.protector.protect(f"basket-lane:{scope.tenant_id}:outbox-event", b"different-payload").ciphertext
        event_id = outbox.enqueue(
            aggregate_type="refund", aggregate_ref="approval-1", event_type="review",
            dedupe_key="review:approval-1", payload_ciphertext=payload,
        )
        assert outbox.enqueue(
            aggregate_type="refund", aggregate_ref="approval-1", event_type="review",
            dedupe_key="review:approval-1", payload_ciphertext=payload,
        ) == event_id
        with pytest.raises(OutboxConflict):
            outbox.enqueue(
                aggregate_type="refund", aggregate_ref="approval-1", event_type="review",
                dedupe_key="review:approval-1", payload_ciphertext=changed_payload,
            )
        now = datetime.now(timezone.utc) + timedelta(seconds=2)
        first_lease = outbox.claim_next("worker-a", timedelta(seconds=1), now)
        assert first_lease and first_lease.event_id == event_id and first_lease.attempt_count == 1
        assert not outbox.mark_published(first_lease, first_lease.lease_until + timedelta(microseconds=1))
        second_lease = outbox.claim_next("worker-b", timedelta(minutes=1), first_lease.lease_until + timedelta(seconds=1))
        assert second_lease and second_lease.attempt_count == 2
        assert not outbox.mark_published(first_lease, datetime.now(timezone.utc))
        assert outbox.mark_published(second_lease, datetime.now(timezone.utc))
        assert outbox.claim_next("worker-c", timedelta(seconds=5), datetime.now(timezone.utc)) is None
    finally:
        close_database(engine, path)


def test_concurrent_outbox_claims_never_return_two_live_leases():
    engine, factory, scope, path = setup_database(file_backed=True)
    try:
        outbox = SqlAlchemyOutboxStore(factory, scope)
        payload = scope.protector.protect(f"basket-lane:{scope.tenant_id}:outbox-event", b"work").ciphertext
        outbox.enqueue(
            aggregate_type="refund", aggregate_ref="approval-race", event_type="review",
            dedupe_key="review:approval-race", payload_ciphertext=payload,
        )
        barrier = threading.Barrier(2)

        def claim(owner: str):
            barrier.wait()
            try:
                return outbox.claim_next(owner, timedelta(minutes=2))
            except OperationalError:
                # A SQLite lock race may fail closed; it must not yield a second lease.
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            leases = list(pool.map(claim, ("worker-a", "worker-b")))
        assert sum(lease is not None for lease in leases) == 1
    finally:
        close_database(engine, path)


def test_idempotency_ledger_binds_payload_and_supports_unknown_reconciliation():
    engine, factory, scope, path = setup_database()
    try:
        ledger = SqlAlchemyIdempotencyStore(factory, scope)
        reserved = ledger.reserve("refund", "approval-1", "a" * 64)
        assert reserved.state == "pending" and reserved.version == 0
        assert ledger.reserve("refund", "approval-1", "a" * 64) == reserved
        with pytest.raises(Exception, match="different payload"):
            ledger.reserve("refund", "approval-1", "b" * 64)
        unknown = ledger.set_outcome(
            "refund", "approval-1", "a" * 64, "unknown", expected_version=0, result=b"ambiguous",
        )
        assert unknown.state == "unknown" and unknown.version == 1
        confirmed = ledger.set_outcome(
            "refund", "approval-1", "a" * 64, "confirmed_success", expected_version=1,
            provider_reference="ref_provider_123", result=b"confirmed",
        )
        assert confirmed.state == "confirmed_success" and confirmed.version == 2
        assert confirmed.result_ciphertext != b"confirmed"
        assert ledger.set_outcome(
            "refund", "approval-1", "a" * 64, "confirmed_success", expected_version=1,
            provider_reference="ref_provider_123", result=b"confirmed",
        ) == confirmed
        with pytest.raises(IntegrationError, match="terminal"):
            ledger.set_outcome(
                "refund", "approval-1", "a" * 64, "confirmed_failure", expected_version=2,
            )
        with pytest.raises(ValueError, match="provider_reference"):
            ledger.set_outcome(
                "refund", "other", "a" * 64, "confirmed_success", expected_version=0,
                provider_reference="token_secret",
            )
        with session_scope(factory) as session:
            assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1
    finally:
        close_database(engine, path)


@pytest.mark.skipif(not os.environ.get("BASKET_LANE_TEST_POSTGRES_URL"), reason="disposable PostgreSQL URL not configured")
def test_postgresql_durable_repository_contract_smoke():
    """Opt-in integration check; it writes unique rows to the disposable database."""
    from alembic import command
    from alembic.config import Config

    url = os.environ["BASKET_LANE_TEST_POSTGRES_URL"]
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    engine = create_engine(url)
    try:
        factory = create_session_factory(engine)
        tenant_id = uuid.uuid4()
        with session_scope(factory) as session:
            session.add(Tenant(id=tenant_id, tenant_key=f"pg-test-{tenant_id}"))
        scope = PersistenceScope(tenant_id, "test-host", StubIdentityMapper(), StubProtector())
        state_store = SqlAlchemyConversationStateStore(factory, scope)
        state = ConversationState("pg-session", "pg-customer").next_version()
        state_store.save(state, 0)
        assert state_store.load("pg-session", "pg-customer") == state
        approval_store, _sink, _workflow, record = build_approval(factory, scope)
        assert approval_store.get(record.request.request_id) == record
    finally:
        engine.dispose()
