"""Tenant-scoped approval state snapshots and transition versions."""

import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Index, Integer, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from ..base import Base


class ApprovalRecordRow(Base):
    __tablename__ = "approval_records"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "request_id"], ["refund_requests.tenant_id", "refund_requests.request_id"], ondelete="RESTRICT", name="fk_approval_tenant_request"),
        UniqueConstraint("tenant_id", "request_id", name="uq_approval_tenant_request"),
        CheckConstraint("state IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')", name="ck_approval_state"),
        CheckConstraint("version >= 0", name="ck_approval_version_nonnegative"),
        Index("ix_approval_tenant_state_expiry", "tenant_id", "state", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    request_id: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    expires_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    transitioned_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor_ref: Mapped[str | None] = mapped_column(String(300), nullable=True, comment="Protected opaque actor reference")
    note_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, comment="Optional protected approver note")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
