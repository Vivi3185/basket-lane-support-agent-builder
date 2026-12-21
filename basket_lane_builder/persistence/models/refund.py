"""Tenant-scoped refund requests and durable intake identity keys."""

import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Index, Integer, LargeBinary, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from ..base import Base


class RefundRequestRow(Base):
    __tablename__ = "refund_requests"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "identity_ref_id"], ["identity_refs.tenant_id", "identity_refs.id"], ondelete="RESTRICT", name="fk_refund_tenant_identity"),
        UniqueConstraint("tenant_id", "request_id", name="uq_refund_tenant_request_id"),
        CheckConstraint("amount > 0", name="ck_refund_amount_positive"),
        CheckConstraint("length(currency) = 3 AND currency = upper(currency)", name="ck_refund_currency_code"),
        CheckConstraint("version >= 0", name="ck_refund_version_nonnegative"),
        Index("ix_refund_tenant_identity_created", "tenant_id", "identity_ref_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    identity_ref_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    request_id: Mapped[str] = mapped_column(String(200), nullable=False)
    order_ref: Mapped[bytes] = mapped_column(LargeBinary(256), nullable=False, comment="Opaque protected order reference")
    amount: Mapped[object] = mapped_column(Numeric(38, 18, asdecimal=True), nullable=False)
    amount_text: Mapped[str] = mapped_column(String(100), nullable=False, comment="Exact Decimal text for approval digest reconstruction")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    reason_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, comment="Opaque application-encrypted reason")
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    order_revision: Mapped[str | None] = mapped_column(String(300), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class RefundIntakeKey(Base):
    __tablename__ = "refund_intake_keys"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "request_id"], ["refund_requests.tenant_id", "refund_requests.request_id"], ondelete="RESTRICT", name="fk_intake_tenant_request"),
        UniqueConstraint("tenant_id", "intake_digest", name="uq_intake_tenant_digest"),
        UniqueConstraint("tenant_id", "request_id", name="uq_intake_tenant_request"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    intake_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_identity_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, comment="Protected complete intake identity for collision verification")
    request_id: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
