"""Minimal encrypted conversation state with tenant and identity isolation."""

import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Integer, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from ..base import Base


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "identity_ref_id"], ["identity_refs.tenant_id", "identity_refs.id"], ondelete="RESTRICT", name="fk_conversation_tenant_identity"),
        UniqueConstraint("tenant_id", "identity_ref_id", "session_ref", name="uq_conversation_tenant_identity_session"),
        CheckConstraint("version >= 0", name="ck_conversation_version_nonnegative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    identity_ref_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    session_ref: Mapped[bytes] = mapped_column(LargeBinary(64), nullable=False, comment="Opaque host session reference")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    state_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, comment="Opaque application-encrypted state")
    encryption_key_ref: Mapped[str] = mapped_column(String(300), nullable=False, comment="Protected key identifier; never key material")
    expires_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
