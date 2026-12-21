"""Durable implementations of existing conversation, approval, audit and intake contracts.

Repositories are tenant-bound and only use SQLAlchemy sessions. Hosts must inject
authenticated payload protection and tenant identity mapping implementations.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import threading
from typing import Callable
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, case, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from ..approval import ApprovalRecord, ApprovalState, _request_digest
from ..conversation_models import ConversationIntent, ConversationState, ConversationTurn, TurnRole
from ..errors import IdempotencyConflictError, IntegrationError
from ..models import AuditEvent, RefundRequest
from .contracts import PersistenceScope
from .models import ApprovalRecordRow, AuditEventRow, Conversation, IdentityRef, IdempotencyRecord, OutboxEvent, RefundIntakeKey, RefundRequestRow
from .unit_of_work import SqlAlchemyUnitOfWork, repository_session, transaction_is_active


def _identity_id(session: Session, scope: PersistenceScope, subject: str, *, create: bool) -> UUID | None:
    ref = scope.identity_mapper.reference_for(scope.tenant_id, "customer_subject", subject)
    if not isinstance(ref, bytes) or not ref or len(ref) > 64:
        raise IntegrationError("identity mapper returned an invalid opaque reference")
    row = session.execute(select(IdentityRef).where(
        IdentityRef.tenant_id == scope.tenant_id,
        IdentityRef.issuer == scope.issuer,
        IdentityRef.subject_ref == ref,
    )).scalar_one_or_none()
    if row is not None:
        return row.id
    if not create:
        return None
    identity_id = uuid4()
    values = {"id": identity_id, "tenant_id": scope.tenant_id, "issuer": scope.issuer, "subject_ref": ref}
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(IdentityRef).values(**values).on_conflict_do_nothing(
            constraint="uq_identity_tenant_issuer_subject_ref"
        )
    elif dialect == "sqlite":
        stmt = sqlite_insert(IdentityRef).values(**values).on_conflict_do_nothing(
            index_elements=[IdentityRef.tenant_id, IdentityRef.issuer, IdentityRef.subject_ref]
        )
    else:
        stmt = insert(IdentityRef).values(**values)
    session.execute(stmt)
    row = session.execute(select(IdentityRef).where(
        IdentityRef.tenant_id == scope.tenant_id,
        IdentityRef.issuer == scope.issuer,
        IdentityRef.subject_ref == ref,
    )).scalar_one_or_none()
    if row is None:
        raise IntegrationError("tenant identity reference could not be established")
    return row.id


def _subject_for(session: Session, scope: PersistenceScope, identity_id: UUID) -> str:
    row = session.execute(select(IdentityRef).where(
        IdentityRef.tenant_id == scope.tenant_id, IdentityRef.id == identity_id,
    )).scalar_one_or_none()
    if row is None or row.issuer != scope.issuer:
        raise IntegrationError("identity reference is unavailable in this tenant")
    value = scope.identity_mapper.value_for(scope.tenant_id, "customer_subject", row.subject_ref)
    if not isinstance(value, str) or not value.strip():
        raise IntegrationError("identity mapper could not resolve the trusted subject")
    return value


def _purpose(scope: PersistenceScope, kind: str) -> str:
    return f"basket-lane:{scope.tenant_id}:{kind}"


def _intake_decimal_identity(amount: Decimal) -> tuple[int, tuple[int, ...], int]:
    parts = amount.as_tuple()
    digits = list(parts.digits)
    exponent = parts.exponent
    if not any(digits):
        return 0, (0,), 0
    while digits[-1] == 0:
        digits.pop()
        exponent += 1
    return parts.sign, tuple(digits), exponent


def _intake_identity_for_request(request: RefundRequest) -> str:
    identity = {
        "customer_subject": request.customer_subject,
        "order_id": request.order_id,
        "amount": _intake_decimal_identity(request.amount),
        "currency": request.currency,
        "reason": request.reason,
    }
    return json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _protect_text(scope: PersistenceScope, kind: str, value: str) -> bytes:
    return scope.protector.protect(_purpose(scope, kind), value.encode("utf-8")).ciphertext


def _unprotect_text(scope: PersistenceScope, kind: str, value: bytes) -> str:
    try:
        return scope.protector.unprotect(_purpose(scope, kind), value).decode("utf-8")
    except Exception as exc:
        raise IntegrationError("protected persistence value could not be decoded") from exc


def _utc(value: datetime, name: str = "timestamp") -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _from_db(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _database_statement_now(session: Session):
    return func.statement_timestamp() if session.get_bind().dialect.name == "postgresql" else func.current_timestamp()


def _conversation_payload(state: ConversationState) -> bytes:
    payload = {
        "session_id": state.session_id,
        "customer_subject": state.customer_subject,
        "version": state.version,
        "turns": [{"role": turn.role.value, "text": turn.text} for turn in state.turns],
        "active_intent": state.active_intent.value,
        "order_id": state.order_id,
        "amount": str(state.amount) if state.amount is not None else None,
        "currency": state.currency,
        "reason": state.reason,
        "awaiting_reason": state.awaiting_reason,
        "confirmation_pending": state.confirmation_pending,
        "confirmation_created_at": state.confirmation_created_at.isoformat() if state.confirmation_created_at else None,
        "confirmation_expires_at": state.confirmation_expires_at.isoformat() if state.confirmation_expires_at else None,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _conversation_from_payload(payload: bytes) -> ConversationState:
    try:
        raw = json.loads(payload)
        return ConversationState(
            session_id=raw["session_id"], customer_subject=raw["customer_subject"], version=raw["version"],
            turns=tuple(ConversationTurn(TurnRole(item["role"]), item["text"]) for item in raw["turns"]),
            active_intent=ConversationIntent(raw["active_intent"]), order_id=raw["order_id"],
            amount=Decimal(raw["amount"]) if raw["amount"] is not None else None,
            currency=raw["currency"], reason=raw["reason"], awaiting_reason=raw["awaiting_reason"],
            confirmation_pending=raw["confirmation_pending"],
            confirmation_created_at=datetime.fromisoformat(raw["confirmation_created_at"]) if raw["confirmation_created_at"] else None,
            confirmation_expires_at=datetime.fromisoformat(raw["confirmation_expires_at"]) if raw["confirmation_expires_at"] else None,
        )
    except Exception as exc:
        raise IntegrationError("stored conversation state is invalid") from exc


class SqlAlchemyConversationStateStore:
    """Existing ``ConversationStateStore`` contract backed by tenant-scoped CAS."""

    def __init__(self, factory: sessionmaker[Session], scope: PersistenceScope) -> None:
        self._factory, self._scope = factory, scope

    def load(self, session_id: str, customer_subject: str) -> ConversationState | None:
        session_ref = self._scope.identity_mapper.reference_for(self._scope.tenant_id, "conversation_session", session_id)
        if not isinstance(session_ref, bytes) or not session_ref or len(session_ref) > 64:
            raise IntegrationError("session reference mapper returned an invalid value")
        with repository_session(self._factory) as (session, _managed):
            identity_id = _identity_id(session, self._scope, customer_subject, create=False)
            if identity_id is None:
                return None
            row = session.execute(select(Conversation).where(
                Conversation.tenant_id == self._scope.tenant_id,
                Conversation.identity_ref_id == identity_id,
                Conversation.session_ref == session_ref,
            )).scalar_one_or_none()
            if row is None:
                return None
            try:
                clear_state = self._scope.protector.unprotect(
                    _purpose(self._scope, "conversation-state"), row.state_ciphertext
                )
            except Exception as exc:
                raise IntegrationError("stored conversation state cannot be unprotected") from exc
            state = _conversation_from_payload(clear_state)
            if state.session_id != session_id or state.customer_subject != customer_subject or state.version != row.version:
                raise IntegrationError("stored conversation scope or version mismatch")
            return state

    def save(self, state: ConversationState, expected_version: int) -> ConversationState:
        if not isinstance(state, ConversationState) or isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise ValueError("state and expected_version are invalid")
        if state.version != expected_version + 1:
            raise IntegrationError("stale conversation state version")
        session_ref = self._scope.identity_mapper.reference_for(self._scope.tenant_id, "conversation_session", state.session_id)
        if not isinstance(session_ref, bytes) or not session_ref or len(session_ref) > 64:
            raise IntegrationError("session reference mapper returned an invalid value")
        identity_id: UUID | None = None
        protected = self._scope.protector.protect(_purpose(self._scope, "conversation-state"), _conversation_payload(state))
        try:
            with repository_session(self._factory) as (session, _managed):
                identity_id = _identity_id(session, self._scope, state.customer_subject, create=True)
                row = session.execute(select(Conversation.id, Conversation.version).where(
                    Conversation.tenant_id == self._scope.tenant_id,
                    Conversation.identity_ref_id == identity_id,
                    Conversation.session_ref == session_ref,
                )).one_or_none()
                if row is None:
                    if expected_version != 0:
                        raise IntegrationError("stale conversation state version")
                    session.add(Conversation(
                        tenant_id=self._scope.tenant_id, identity_ref_id=identity_id,
                        session_ref=session_ref, version=state.version,
                        state_ciphertext=protected.ciphertext, encryption_key_ref=protected.key_reference,
                        expires_at=state.confirmation_expires_at,
                    ))
                    session.flush()
                else:
                    result = session.execute(update(Conversation).where(
                        Conversation.id == row.id,
                        Conversation.tenant_id == self._scope.tenant_id,
                        Conversation.identity_ref_id == identity_id,
                        Conversation.version == expected_version,
                    ).values(
                        version=state.version, state_ciphertext=protected.ciphertext,
                        encryption_key_ref=protected.key_reference,
                        expires_at=state.confirmation_expires_at, updated_at=func.now(),
                    ))
                    if result.rowcount != 1:
                        raise IntegrationError("stale conversation state version")
        except IntegrationError:
            raise
        except Exception as exc:
            # Includes uniqueness loss on two concurrent first writes.
            raise IntegrationError("stale conversation state version") from exc
        return state


class SqlAlchemyApprovalStore:
    """Tenant-bound durable implementation of the Stage 3 ``ApprovalStore``."""

    transaction_active = property(lambda self: transaction_is_active(self._factory))

    def __init__(self, factory: sessionmaker[Session], scope: PersistenceScope) -> None:
        self._factory, self._scope = factory, scope

    def create(self, record: ApprovalRecord) -> bool:
        if not transaction_is_active(self._factory):
            raise IntegrationError("durable approval mutations require SqlAlchemyUnitOfWork")
        if not isinstance(record, ApprovalRecord):
            raise ValueError("record must be an ApprovalRecord")
        if record.request_digest != _request_digest(record.request):
            raise ValueError("request digest does not match request")
        request = record.request
        order = _protect_text(self._scope, "refund-order", request.order_id)
        reason = _protect_text(self._scope, "refund-reason", request.reason)
        note = _protect_text(self._scope, "approval-note", record.note) if record.note is not None else None
        actor = self._scope.identity_mapper.reference_for(self._scope.tenant_id, "principal_subject", record.actor_subject) if record.actor_subject else None
        try:
            with repository_session(self._factory) as (session, _managed):
                identity_id = _identity_id(session, self._scope, request.customer_subject, create=True)
                values = {
                    "id": uuid4(), "tenant_id": self._scope.tenant_id, "identity_ref_id": identity_id,
                    "request_id": request.request_id, "order_ref": order,
                    "amount": request.amount, "amount_text": str(request.amount), "currency": request.currency,
                    "reason_ciphertext": reason, "request_digest": record.request_digest,
                }
                dialect = session.get_bind().dialect.name
                if dialect == "postgresql":
                    stmt = pg_insert(RefundRequestRow).values(**values).on_conflict_do_nothing(
                        constraint="uq_refund_tenant_request_id"
                    )
                elif dialect == "sqlite":
                    stmt = sqlite_insert(RefundRequestRow).values(**values).on_conflict_do_nothing(
                        index_elements=[RefundRequestRow.tenant_id, RefundRequestRow.request_id]
                    )
                else:
                    stmt = insert(RefundRequestRow).values(**values)
                inserted = session.execute(stmt).rowcount == 1
                if not inserted:
                    return False
                session.add(ApprovalRecordRow(
                    tenant_id=self._scope.tenant_id, request_id=request.request_id,
                    state=record.state.value, version=0, expires_at=_utc(record.expires_at),
                    transitioned_at=_utc(record.transitioned_at) if record.transitioned_at else None,
                    actor_ref=actor, note_ciphertext=note, created_at=_utc(record.created_at),
                ))
                session.flush()
                return True
        except Exception:
            raise

    def get(self, request_id: str) -> ApprovalRecord | None:
        with repository_session(self._factory) as (session, _managed):
            return self._get_in_session(session, request_id)

    def _get_in_session(self, session: Session, request_id: str) -> ApprovalRecord | None:
        row = session.execute(select(ApprovalRecordRow).where(
            ApprovalRecordRow.tenant_id == self._scope.tenant_id,
            ApprovalRecordRow.request_id == request_id,
        ).execution_options(populate_existing=True)).scalar_one_or_none()
        if row is None:
            return None
        refund = session.execute(select(RefundRequestRow).where(
            RefundRequestRow.tenant_id == self._scope.tenant_id,
            RefundRequestRow.request_id == request_id,
        )).scalar_one_or_none()
        if refund is None:
            raise IntegrationError("approval request snapshot is missing")
        customer_subject = _subject_for(session, self._scope, refund.identity_ref_id)
        try:
            amount = Decimal(refund.amount_text)
        except (InvalidOperation, TypeError) as exc:
            raise IntegrationError("stored refund amount is invalid") from exc
        request = RefundRequest(
            request_id=refund.request_id, customer_subject=customer_subject,
            order_id=_unprotect_text(self._scope, "refund-order", refund.order_ref),
            amount=amount, currency=refund.currency,
            reason=_unprotect_text(self._scope, "refund-reason", refund.reason_ciphertext),
        )
        if refund.request_digest != _request_digest(request):
            raise IntegrationError("stored approval request digest does not match its exact payload")
        actor_subject = None
        if row.actor_ref is not None:
            try:
                actor_reference = bytes.fromhex(row.actor_ref)
                actor_subject = self._scope.identity_mapper.value_for(
                    self._scope.tenant_id, "principal_subject", actor_reference
                )
            except Exception as exc:
                raise IntegrationError("approval actor reference cannot be resolved") from exc
        note_value = _unprotect_text(self._scope, "approval-note", row.note_ciphertext) if row.note_ciphertext else None
        return ApprovalRecord(
            request=request, request_digest=refund.request_digest,
            state=ApprovalState(row.state), created_at=_from_db(row.created_at),
            expires_at=_from_db(row.expires_at), transitioned_at=_from_db(row.transitioned_at),
            actor_subject=actor_subject, note=note_value,
        )

    def transition_pending(
        self, request_id: str, new_state: ApprovalState, transitioned_at: datetime,
        actor_subject: str, note: str | None = None,
    ) -> ApprovalRecord | None:
        if not isinstance(new_state, ApprovalState) or new_state is ApprovalState.PENDING:
            raise ValueError("transition target must be a terminal ApprovalState")
        _utc(transitioned_at, "transitioned_at")
        actor = self._scope.identity_mapper.reference_for(self._scope.tenant_id, "principal_subject", actor_subject)
        note_ciphertext = _protect_text(self._scope, "approval-note", note) if note is not None else None
        if not transaction_is_active(self._factory):
            raise IntegrationError("durable approval mutations require SqlAlchemyUnitOfWork")
        try:
            with repository_session(self._factory) as (session, _managed):
                db_now = _database_statement_now(session)
                stmt = update(ApprovalRecordRow).where(
                    ApprovalRecordRow.tenant_id == self._scope.tenant_id,
                    ApprovalRecordRow.request_id == request_id,
                    ApprovalRecordRow.state == ApprovalState.PENDING.value,
                ).values(
                    state=case(
                        (ApprovalRecordRow.expires_at <= db_now, ApprovalState.EXPIRED.value),
                        else_=new_state.value,
                    ),
                    transitioned_at=db_now, actor_ref=actor.hex(),
                    note_ciphertext=note_ciphertext, version=ApprovalRecordRow.version + 1,
                    updated_at=db_now,
                )
                result = session.execute(stmt)
                if result.rowcount != 1:
                    return None
                session.expire_all()
                return self._get_in_session(session, request_id)
        except Exception as exc:
            if isinstance(exc, (ValueError, IntegrationError)):
                raise
            raise IntegrationError("approval transition persistence failed") from exc


class SqlAlchemyAuditSink:
    """Append-only Stage 4 audit sink; each approval audit also stages outbox work."""

    # True for any UOW: even a factory mismatch means the owning transaction will
    # roll back when this sink rejects the write.
    transaction_active = property(lambda self: transaction_is_active())

    def __init__(self, factory: sessionmaker[Session], scope: PersistenceScope) -> None:
        self._factory, self._scope = factory, scope

    def record(self, event: AuditEvent) -> None:
        if not isinstance(event, AuditEvent):
            raise ValueError("event must be an AuditEvent")
        if len(event.event_id) > 300 or len(event.event_type) > 120 or (event.request_id is not None and len(event.request_id) > 300):
            raise ValueError("audit identifiers exceed persistence bounds")
        if len(event.details) > 20:
            raise ValueError("audit event exceeds minimized persistence bounds")
        if any(
            not isinstance(item, tuple) or len(item) != 2
            or not all(isinstance(value, str) for value in item)
            or len(item[0]) > 100 or len(item[1]) > 500
            for item in event.details
        ):
            raise ValueError("audit details exceed persistence bounds")
        canonical_event = {
            "event_id": event.event_id,
            "event_type": event.event_type,
            "occurred_at": _utc(event.occurred_at).isoformat(),
            "actor_subject": event.actor_subject,
            "request_id": event.request_id,
            "details": event.details,
        }
        event_digest = hashlib.sha256(json.dumps(
            canonical_event, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        actor_ref = None
        if event.actor_subject:
            actor_ref = self._scope.identity_mapper.reference_for(
                self._scope.tenant_id, "principal_subject", event.actor_subject
            ).hex()
        aggregate_ref = event.request_id or event.event_id
        details = json.dumps(event.details, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        protected = self._scope.protector.protect(_purpose(self._scope, "audit-details"), details)
        row_id = UUID(bytes=hashlib.sha256(
            self._scope.tenant_id.bytes + event.event_id.encode("utf-8")
        ).digest()[:16], version=5)
        with repository_session(self._factory) as (session, _managed):
            audit = AuditEventRow(
                id=row_id, tenant_id=self._scope.tenant_id, event_type=event.event_type,
                event_digest=event_digest,
                aggregate_type="refund_approval" if event.request_id else "workflow",
                aggregate_ref=aggregate_ref, actor_ref=actor_ref,
                details_ciphertext=protected.ciphertext, occurred_at=_utc(event.occurred_at),
            )
            dialect = session.get_bind().dialect.name
            if dialect == "postgresql":
                inserted = session.execute(pg_insert(AuditEventRow).values(
                    id=row_id, tenant_id=self._scope.tenant_id, event_type=event.event_type,
                    event_digest=event_digest,
                    aggregate_type=audit.aggregate_type, aggregate_ref=aggregate_ref,
                    actor_ref=actor_ref, details_ciphertext=protected.ciphertext,
                    occurred_at=_utc(event.occurred_at),
                ).on_conflict_do_nothing(index_elements=[AuditEventRow.id])).rowcount == 1
            elif dialect == "sqlite":
                inserted = session.execute(sqlite_insert(AuditEventRow).values(
                    id=row_id, tenant_id=self._scope.tenant_id, event_type=event.event_type,
                    event_digest=event_digest,
                    aggregate_type=audit.aggregate_type, aggregate_ref=aggregate_ref,
                    actor_ref=actor_ref, details_ciphertext=protected.ciphertext,
                    occurred_at=_utc(event.occurred_at),
                ).on_conflict_do_nothing(index_elements=[AuditEventRow.id])).rowcount == 1
            else:
                inserted = True
                existing_digest = session.execute(select(AuditEventRow.event_digest).where(
                    AuditEventRow.id == row_id
                )).scalar_one_or_none()
                if existing_digest is not None:
                    inserted = False
                else:
                    session.add(audit)
                    session.flush()
            if not inserted:
                existing_digest = session.execute(select(AuditEventRow.event_digest).where(
                    AuditEventRow.id == row_id,
                    AuditEventRow.tenant_id == self._scope.tenant_id,
                )).scalar_one_or_none()
                if existing_digest != event_digest:
                    raise AuditEventConflict("audit event ID was reused with different content")
            if event.request_id and event.event_type in {"approval_request_created", "approval_state_transition"}:
                outbox_payload = json.dumps({
                    "event_id": event.event_id, "event_type": event.event_type,
                    "request_id": event.request_id,
                }, separators=(",", ":")).encode("utf-8")
                outbox_ciphertext = self._scope.protector.protect(
                    _purpose(self._scope, "outbox-event"), outbox_payload
                ).ciphertext
                self._insert_outbox_once(
                    session, event.event_id, event.event_type, event.request_id, outbox_ciphertext
                )

    def _insert_outbox_once(self, session: Session, dedupe_key: str, event_type: str, aggregate_ref: str, payload: bytes) -> None:
        values = {
            "id": UUID(bytes=hashlib.sha256(
                self._scope.tenant_id.bytes + ("outbox:" + dedupe_key).encode("utf-8")
            ).digest()[:16], version=5),
            "tenant_id": self._scope.tenant_id, "aggregate_type": "refund_approval",
            "aggregate_ref": aggregate_ref, "event_type": event_type,
            "dedupe_key": dedupe_key, "payload_ciphertext": payload,
        }
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            session.execute(pg_insert(OutboxEvent).values(**values).on_conflict_do_nothing(
                constraint="uq_outbox_tenant_dedupe_key"
            ))
        elif dialect == "sqlite":
            session.execute(sqlite_insert(OutboxEvent).values(**values).on_conflict_do_nothing(
                index_elements=[OutboxEvent.tenant_id, OutboxEvent.dedupe_key]
            ))
        else:
            session.add(OutboxEvent(**values))


class SqlAlchemyRefundIntakeStore:
    """Durable tenant-scoped Stage 4 intake dedupe; review delivery stays in outbox."""

    _stripes = tuple(threading.RLock() for _ in range(64))

    def __init__(self, factory: sessionmaker[Session], scope: PersistenceScope) -> None:
        self._factory, self._scope = factory, scope

    def get_or_create(
        self, key: str, canonical_identity: str,
        create_record: Callable[[], ApprovalRecord],
    ) -> tuple[str, bool, bool]:
        if hashlib.sha256(canonical_identity.encode("utf-8")).hexdigest() != key:
            raise IntegrationError("refund intake identity digest mismatch")
        protected = self._scope.protector.protect(
            _purpose(self._scope, "refund-intake-identity"), canonical_identity.encode("utf-8")
        ).ciphertext
        try:
            stripe = self._stripes[hash((self._scope.tenant_id, key)) % len(self._stripes)]
            boundary = nullcontext() if transaction_is_active(self._factory) else SqlAlchemyUnitOfWork(self._factory)
            with stripe, boundary:
                with repository_session(self._factory) as (session, _managed):
                    if session.get_bind().dialect.name == "postgresql":
                        # Transaction-scoped lock serializes the same digest across workers.
                        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(key).cast(BigInteger))))
                    existing = session.execute(select(RefundIntakeKey).where(
                        RefundIntakeKey.tenant_id == self._scope.tenant_id,
                        RefundIntakeKey.intake_digest == key,
                    )).scalar_one_or_none()
                    if existing is not None:
                        if existing.canonical_identity_ciphertext is None:
                            raise IntegrationError("stored intake identity is unavailable for collision verification")
                        try:
                            prior = self._scope.protector.unprotect(
                                _purpose(self._scope, "refund-intake-identity"),
                                existing.canonical_identity_ciphertext,
                            ).decode("utf-8")
                        except Exception as exc:
                            raise IntegrationError("stored intake identity cannot be verified") from exc
                        if prior != canonical_identity:
                            raise IntegrationError("refund intake digest collision detected")
                        return existing.request_id, False, False
                    record = create_record()
                    if _intake_identity_for_request(record.request) != canonical_identity:
                        raise IntegrationError("approval request does not match canonical intake identity")
                    session.add(RefundIntakeKey(
                        tenant_id=self._scope.tenant_id, intake_digest=key,
                        canonical_identity_ciphertext=protected,
                        request_id=record.request.request_id,
                    ))
                    session.flush()
                    return record.request.request_id, True, False
        except IntegrationError:
            raise
        except Exception as exc:
            raise IntegrationError("durable refund intake transaction failed") from exc

    def claim_publication(self, request_id: str) -> bool:
        # The transactionally written outbox is the only publication claim source.
        return False

    def mark_published(self, request_id: str) -> None:
        return None

    def mark_publication_failed(self, request_id: str) -> None:
        return None

    def is_known(self, request_id: str) -> bool:
        with repository_session(self._factory) as (session, _managed):
            return session.execute(select(RefundIntakeKey.id).where(
                RefundIntakeKey.tenant_id == self._scope.tenant_id,
                RefundIntakeKey.request_id == request_id,
            )).first() is not None

    def is_audit_blocked(self, request_id: str) -> bool:
        # A failed atomic approval/audit transaction leaves no intake key behind.
        return False


@dataclass(frozen=True)
class StoredIdempotencyRecord:
    scope: str
    key: str
    payload_digest: str
    state: str
    version: int
    provider_reference: str | None
    result_ciphertext: bytes | None


class SqlAlchemyIdempotencyStore:
    """Tenant-scoped durable execution ledger; provider-side idempotency remains required."""

    _terminal = {"confirmed_success", "confirmed_failure"}
    _allowed = {"pending", "unknown", "confirmed_success", "confirmed_failure"}

    def __init__(self, factory: sessionmaker[Session], scope: PersistenceScope) -> None:
        self._factory, self._scope = factory, scope

    def reserve(self, scope_name: str, key: str, payload_digest: str) -> StoredIdempotencyRecord:
        if not all(isinstance(value, str) and value.strip() for value in (scope_name, key, payload_digest)):
            raise ValueError("scope_name, key, and payload_digest must be non-empty")
        if len(scope_name) > 120 or len(key) > 300:
            raise ValueError("scope_name or idempotency key exceeds its storage limit")
        if len(payload_digest) != 64 or any(c not in "0123456789abcdef" for c in payload_digest):
            raise ValueError("payload_digest must be lowercase SHA-256 hex")
        with repository_session(self._factory) as (session, _managed):
            values = {
                "id": uuid4(), "tenant_id": self._scope.tenant_id, "scope": scope_name,
                "idempotency_key": key, "payload_digest": payload_digest, "state": "pending", "version": 0,
            }
            dialect = session.get_bind().dialect.name
            if dialect == "postgresql":
                session.execute(pg_insert(IdempotencyRecord).values(**values).on_conflict_do_nothing(
                    constraint="uq_idempotency_tenant_scope_key"
                ))
            elif dialect == "sqlite":
                session.execute(sqlite_insert(IdempotencyRecord).values(**values).on_conflict_do_nothing(
                    index_elements=[IdempotencyRecord.tenant_id, IdempotencyRecord.scope, IdempotencyRecord.idempotency_key]
                ))
            else:
                session.add(IdempotencyRecord(**values))
            row = session.execute(select(IdempotencyRecord).where(
                IdempotencyRecord.tenant_id == self._scope.tenant_id,
                IdempotencyRecord.scope == scope_name,
                IdempotencyRecord.idempotency_key == key,
            )).scalar_one()
            if row.payload_digest != payload_digest:
                raise IdempotencyConflictError("idempotency key is bound to a different payload")
            return self._view(row)

    def get(self, scope_name: str, key: str) -> StoredIdempotencyRecord | None:
        with repository_session(self._factory) as (session, _managed):
            row = session.execute(select(IdempotencyRecord).where(
                IdempotencyRecord.tenant_id == self._scope.tenant_id,
                IdempotencyRecord.scope == scope_name,
                IdempotencyRecord.idempotency_key == key,
            )).scalar_one_or_none()
            return None if row is None else self._view(row)

    def set_outcome(
        self, scope_name: str, key: str, payload_digest: str, state: str,
        *, expected_version: int, provider_reference: str | None = None,
        result: bytes | None = None,
    ) -> StoredIdempotencyRecord:
        if not isinstance(state, str) or state not in self._allowed - {"pending"}:
            raise ValueError("outcome state must be unknown or confirmed")
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer")
        if result is not None and not isinstance(result, bytes):
            raise ValueError("result must be bytes when provided")
        if provider_reference is not None and re.fullmatch(r"ref_[A-Za-z0-9][A-Za-z0-9_-]{0,63}", provider_reference) is None:
            raise ValueError("provider_reference must use the safe opaque ref_ format")
        protected = self._scope.protector.protect(
            _purpose(self._scope, "idempotency-result"), result
        ).ciphertext if result is not None else None
        with repository_session(self._factory) as (session, _managed):
            current = session.execute(select(IdempotencyRecord).where(
                IdempotencyRecord.tenant_id == self._scope.tenant_id,
                IdempotencyRecord.scope == scope_name,
                IdempotencyRecord.idempotency_key == key,
            )).scalar_one_or_none()
            if current is None:
                raise IntegrationError("idempotency key was not reserved")
            if current.payload_digest != payload_digest:
                raise IdempotencyConflictError("idempotency key is bound to a different payload")
            if current.state in self._terminal:
                if current.state == state and current.provider_ref == provider_reference:
                    try:
                        prior_result = self._scope.protector.unprotect(
                            _purpose(self._scope, "idempotency-result"), current.result_ciphertext
                        ) if current.result_ciphertext is not None else None
                    except Exception as exc:
                        raise IntegrationError("stored idempotency result cannot be verified") from exc
                    if prior_result == result:
                        return self._view(current)
                raise IntegrationError("confirmed idempotency outcome is terminal")
            if current.version != expected_version:
                raise IntegrationError("stale idempotency record version")
            allowed_previous = {"pending"} if current.state == "pending" else {"unknown"} if current.state == "unknown" else set()
            if current.state not in allowed_previous:
                raise IntegrationError("invalid idempotency state transition")
            changed = session.execute(update(IdempotencyRecord).where(
                IdempotencyRecord.id == current.id,
                IdempotencyRecord.tenant_id == self._scope.tenant_id,
                IdempotencyRecord.version == expected_version,
                IdempotencyRecord.payload_digest == payload_digest,
                IdempotencyRecord.state == current.state,
            ).values(
                state=state, provider_ref=provider_reference, result_ciphertext=protected,
                version=IdempotencyRecord.version + 1,
                updated_at=func.current_timestamp(),
            ).execution_options(synchronize_session=False))
            if changed.rowcount != 1:
                raise IntegrationError("stale idempotency record version")
            session.expire_all()
            row = session.execute(select(IdempotencyRecord).where(IdempotencyRecord.id == current.id)).scalar_one()
            return self._view(row)

    @staticmethod
    def _view(row: IdempotencyRecord) -> StoredIdempotencyRecord:
        return StoredIdempotencyRecord(
            scope=row.scope, key=row.idempotency_key, payload_digest=row.payload_digest,
            state=row.state, version=row.version, provider_reference=row.provider_ref,
            result_ciphertext=row.result_ciphertext,
        )


# Audit ID reuse is accepted only if the canonical event digest is unchanged.
class AuditEventConflict(IntegrationError):
    """An existing audit event ID was reused for different event content."""
