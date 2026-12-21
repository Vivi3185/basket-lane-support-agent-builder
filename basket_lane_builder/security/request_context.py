"""Trusted request identity boundary for the API shell.

This module does not authenticate requests. A host integration must validate
authentication and create ``TrustedRequestContext`` from trusted middleware or
gateway state, never from request JSON or customer/LLM text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from starlette.requests import Request


_TENANT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")


class AuthenticationUnavailable(RuntimeError):
    """Host authentication infrastructure could not make a trustworthy decision."""


@dataclass(frozen=True)
class TrustedRequestContext:
    """Identity and permissions asserted by a trusted host authentication layer.

    Constructing this value does not prove authentication. The API verifies the
    shape and authenticated flag, while the host provider remains responsible for
    validating credentials and deriving all fields from trusted context.
    """

    tenant_id: str
    customer_subject: str
    authenticated: bool
    authorization_context: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, str) or _TENANT_ID.fullmatch(self.tenant_id) is None:
            raise ValueError("tenant_id must be a bounded opaque identifier")
        if not isinstance(self.customer_subject, str) or not self.customer_subject.strip():
            raise ValueError("customer_subject must not be empty")
        if self.authenticated is not True:
            raise ValueError("trusted request context must be authenticated")
        if not isinstance(self.authorization_context, frozenset) or any(
            not isinstance(scope, str) or not scope.strip() for scope in self.authorization_context
        ):
            raise ValueError("authorization_context must be a frozenset of non-empty strings")


@runtime_checkable
class AuthenticationProvider(Protocol):
    """Host adapter that validates a request and returns trusted identity context."""

    async def authenticate(self, request: Request) -> TrustedRequestContext | None:
        """Return trusted context, None for unauthenticated, or raise on outage."""
