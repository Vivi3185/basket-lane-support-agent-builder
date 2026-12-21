"""Database foundation and schema models; repositories are added in Stage 6.4."""

from .base import Base
from .engine import DatabaseSettings, create_database_engine
from .session import session_scope
from .contracts import PayloadProtector, PersistenceScope, ProtectedPayload, TenantIdentityMapper
from .outbox import OutboxConflict, OutboxLease, SqlAlchemyOutboxStore
from .repositories import (
    AuditEventConflict,
    SqlAlchemyApprovalStore,
    SqlAlchemyAuditSink,
    SqlAlchemyConversationStateStore,
    SqlAlchemyIdempotencyStore,
    SqlAlchemyRefundIntakeStore,
    StoredIdempotencyRecord,
)
from .unit_of_work import SqlAlchemyUnitOfWork

__all__ = [
    "Base", "DatabaseSettings", "create_database_engine", "session_scope",
    "PayloadProtector", "PersistenceScope", "ProtectedPayload", "TenantIdentityMapper",
    "SqlAlchemyUnitOfWork", "SqlAlchemyConversationStateStore", "SqlAlchemyApprovalStore",
    "SqlAlchemyAuditSink", "SqlAlchemyRefundIntakeStore", "SqlAlchemyIdempotencyStore",
    "AuditEventConflict",
    "StoredIdempotencyRecord", "SqlAlchemyOutboxStore", "OutboxLease", "OutboxConflict",
]
