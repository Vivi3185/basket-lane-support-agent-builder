"""Tenant-scoped exact-payload idempotency ledger schema."""

import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from ..base import Base


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "scope", "idempotency_key", name="uq_idempotency_tenant_scope_key"),
        CheckConstraint("state IN ('pending', 'confirmed_success', 'confirmed_failure', 'unknown')", name="ck_idempotency_state"),
        CheckConstraint("version >= 0", name="ck_idempotency_version_nonnegative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    scope: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(300), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    provider_ref: Mapped[str | None] = mapped_column(String(80), nullable=True, comment="Validated safe opaque provider reference")
    result_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, comment="Opaque application-encrypted result")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
