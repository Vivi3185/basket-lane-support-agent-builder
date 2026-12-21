"""Host-provided protection and tenant identity mapping contracts.

No production cryptography or identity provider is implemented here. Adapters
must provide authenticated encryption and a tenant-scoped opaque identity map.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class ProtectedPayload:
    ciphertext: bytes
    key_reference: str

    def __post_init__(self) -> None:
        if not isinstance(self.ciphertext, bytes) or not self.ciphertext:
            raise ValueError("ciphertext must be non-empty bytes")
        if not isinstance(self.key_reference, str) or not self.key_reference.strip():
            raise ValueError("key_reference must be non-empty")


class PayloadProtector(Protocol):
    """Host implementation that encrypts/authenticates opaque persisted payloads."""

    def protect(self, purpose: str, plaintext: bytes) -> ProtectedPayload: ...

    def unprotect(self, purpose: str, payload: bytes) -> bytes: ...


class TenantIdentityMapper(Protocol):
    """Map trusted host subjects to opaque tenant-scoped references and back."""

    def reference_for(self, tenant_id: UUID, kind: str, value: str) -> bytes: ...

    def value_for(self, tenant_id: UUID, kind: str, reference: bytes) -> str: ...


@dataclass(frozen=True)
class PersistenceScope:
    tenant_id: UUID
    issuer: str
    identity_mapper: TenantIdentityMapper
    protector: PayloadProtector

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, UUID):
            raise ValueError("tenant_id must be a UUID")
        if not self.issuer.strip():
            raise ValueError("issuer must not be empty")
