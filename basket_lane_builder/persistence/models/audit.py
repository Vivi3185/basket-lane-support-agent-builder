"""Append-oriented, minimized audit event records."""

import uuid

from sqlalchemy import DateTime, ForeignKey, Index, LargeBinary, String, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from ..base import Base


class AuditEventRow(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_tenant_occurred", "tenant_id", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False)
    event_digest: Mapped[str] = mapped_column(String(64), nullable=False, comment="Canonical content digest used to detect event ID reuse")
    aggregate_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_ref: Mapped[str] = mapped_column(String(300), nullable=False, comment="Opaque or non-PII aggregate reference")
    actor_ref: Mapped[str | None] = mapped_column(String(300), nullable=True, comment="Opaque host identity reference")
    details_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, comment="Optional opaque encrypted minimized detail")
    occurred_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
