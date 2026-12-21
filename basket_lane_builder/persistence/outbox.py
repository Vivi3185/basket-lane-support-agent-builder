"""Transactional outbox persistence and worker lease primitives (no delivery)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from ..errors import IntegrationError
from .contracts import PersistenceScope
from .models import OutboxEvent
from .unit_of_work import repository_session


def _db_now(session: Session) -> datetime:
    expression = func.statement_timestamp() if session.get_bind().dialect.name == "postgresql" else func.current_timestamp()
    value = session.scalar(select(expression))
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class OutboxLease:
    event_id: UUID
    tenant_id: UUID
    aggregate_type: str
    aggregate_ref: str
    event_type: str
    dedupe_key: str
    payload_ciphertext: bytes
    owner: str
    lease_until: datetime
    attempt_count: int
    version: int


class OutboxConflict(IntegrationError):
    """A tenant/dedupe key was reused for a different event payload."""


class SqlAlchemyOutboxStore:
    """Enqueue and lease durable outbox records without sending external events."""

    def __init__(self, factory: sessionmaker[Session], scope: PersistenceScope) -> None:
        self._factory, self._scope = factory, scope

    def enqueue(
        self, *, aggregate_type: str, aggregate_ref: str, event_type: str,
        dedupe_key: str, payload_ciphertext: bytes,
    ) -> UUID:
        if not all(isinstance(value, str) and value.strip() for value in (aggregate_type, aggregate_ref, event_type, dedupe_key)):
            raise ValueError("outbox identifiers must be non-empty strings")
        if not isinstance(payload_ciphertext, bytes) or not payload_ciphertext:
            raise ValueError("outbox payload must be protected non-empty bytes")
        event_id = uuid4()
        values = {
            "id": event_id, "tenant_id": self._scope.tenant_id,
            "aggregate_type": aggregate_type, "aggregate_ref": aggregate_ref,
            "event_type": event_type, "dedupe_key": dedupe_key,
            "payload_ciphertext": payload_ciphertext, "state": "pending",
        }
        with repository_session(self._factory) as (session, _managed):
            dialect = session.get_bind().dialect.name
            if dialect == "postgresql":
                result = session.execute(pg_insert(OutboxEvent).values(**values).on_conflict_do_nothing(
                    constraint="uq_outbox_tenant_dedupe_key"
                ))
            elif dialect == "sqlite":
                result = session.execute(sqlite_insert(OutboxEvent).values(**values).on_conflict_do_nothing(
                    index_elements=[OutboxEvent.tenant_id, OutboxEvent.dedupe_key]
                ))
            else:
                session.add(OutboxEvent(**values))
                session.flush()
                result = None
            if result is not None and result.rowcount == 1:
                return event_id
            existing = session.execute(select(OutboxEvent).where(
                OutboxEvent.tenant_id == self._scope.tenant_id,
                OutboxEvent.dedupe_key == dedupe_key,
            )).scalar_one()
            expected = (aggregate_type, aggregate_ref, event_type, payload_ciphertext)
            actual = (existing.aggregate_type, existing.aggregate_ref, existing.event_type, existing.payload_ciphertext)
            metadata_matches = actual[:3] == expected[:3]
            try:
                existing_clear = self._scope.protector.unprotect(
                    f"basket-lane:{self._scope.tenant_id}:outbox-event", existing.payload_ciphertext
                )
                incoming_clear = self._scope.protector.unprotect(
                    f"basket-lane:{self._scope.tenant_id}:outbox-event", payload_ciphertext
                )
            except Exception as exc:
                raise OutboxConflict("outbox payload could not be compared safely") from exc
            if not metadata_matches or existing_clear != incoming_clear:
                raise OutboxConflict("outbox dedupe key is already bound to another event")
            return existing.id

    def claim_next(self, owner: str, lease_for: timedelta, now: datetime | None = None) -> OutboxLease | None:
        if not isinstance(owner, str) or not owner.strip() or len(owner) > 200:
            raise ValueError("owner must contain 1 to 200 characters")
        if not isinstance(lease_for, timedelta) or lease_for <= timedelta(0):
            raise ValueError("lease_for must be positive")
        if now is not None and (now.tzinfo is None or now.utcoffset() is None):
            raise ValueError("now must be timezone-aware")
        with repository_session(self._factory) as (session, _managed):
            instant = _db_now(session) if now is None else now.astimezone(timezone.utc)
            lease_until = instant + lease_for
            eligible = or_(
                and_(OutboxEvent.state == "pending", OutboxEvent.available_at <= instant),
                and_(OutboxEvent.state == "publishing", OutboxEvent.lease_until <= instant),
            )
            query = select(OutboxEvent).where(
                OutboxEvent.tenant_id == self._scope.tenant_id, eligible,
            ).order_by(OutboxEvent.available_at, OutboxEvent.created_at).limit(1)
            if session.get_bind().dialect.name == "postgresql":
                query = query.with_for_update(skip_locked=True)
            row = session.execute(query).scalar_one_or_none()
            if row is None:
                return None
            previous_version = row.version
            changed = session.execute(update(OutboxEvent).where(
                OutboxEvent.id == row.id,
                OutboxEvent.tenant_id == self._scope.tenant_id,
                OutboxEvent.version == previous_version,
                eligible,
            ).values(
                state="publishing", lease_owner=owner, lease_until=lease_until,
                attempt_count=OutboxEvent.attempt_count + 1,
                version=OutboxEvent.version + 1, updated_at=instant,
            ).execution_options(synchronize_session=False))
            if changed.rowcount != 1:
                return None
            return OutboxLease(
                event_id=row.id, tenant_id=row.tenant_id, aggregate_type=row.aggregate_type,
                aggregate_ref=row.aggregate_ref, event_type=row.event_type, dedupe_key=row.dedupe_key,
                payload_ciphertext=row.payload_ciphertext, owner=owner, lease_until=lease_until,
                attempt_count=row.attempt_count + 1, version=previous_version + 1,
            )

    def mark_published(self, lease: OutboxLease, now: datetime | None = None) -> bool:
        if now is not None and (now.tzinfo is None or now.utcoffset() is None):
            raise ValueError("now must be timezone-aware")
        with repository_session(self._factory) as (session, _managed):
            instant = _db_now(session) if now is None else now.astimezone(timezone.utc)
            result = session.execute(update(OutboxEvent).where(
                OutboxEvent.id == lease.event_id, OutboxEvent.tenant_id == self._scope.tenant_id,
                OutboxEvent.state == "publishing", OutboxEvent.lease_owner == lease.owner,
                OutboxEvent.version == lease.version, OutboxEvent.lease_until > instant,
            ).values(
                state="published", published_at=instant.astimezone(timezone.utc),
                lease_owner=None, lease_until=None, version=OutboxEvent.version + 1,
                updated_at=instant.astimezone(timezone.utc),
            ).execution_options(synchronize_session=False))
            return result.rowcount == 1

    def release(self, lease: OutboxLease, retry_at: datetime) -> bool:
        if retry_at.tzinfo is None or retry_at.utcoffset() is None:
            raise ValueError("retry_at must be timezone-aware")
        with repository_session(self._factory) as (session, _managed):
            db_now = _db_now(session)
            result = session.execute(update(OutboxEvent).where(
                OutboxEvent.id == lease.event_id, OutboxEvent.tenant_id == self._scope.tenant_id,
                OutboxEvent.state == "publishing", OutboxEvent.lease_owner == lease.owner,
                OutboxEvent.version == lease.version,
            ).values(
                state="pending", available_at=retry_at.astimezone(timezone.utc),
                lease_owner=None, lease_until=None, version=OutboxEvent.version + 1,
                updated_at=db_now,
            ).execution_options(synchronize_session=False))
            return result.rowcount == 1
