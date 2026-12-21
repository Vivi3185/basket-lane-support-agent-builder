"""Tenant-scoped opaque identity references; raw subjects are not persisted."""

import uuid

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from ..base import Base


class IdentityRef(Base):
    __tablename__ = "identity_refs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "issuer", "subject_ref", name="uq_identity_tenant_issuer_subject_ref"),
        UniqueConstraint("tenant_id", "id", name="uq_identity_tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_ref: Mapped[bytes] = mapped_column(LargeBinary(64), nullable=False, comment="Opaque keyed reference; not a raw subject")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
