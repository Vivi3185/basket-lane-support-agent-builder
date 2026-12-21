"""Host-provided authentication context boundaries."""

from .request_context import (
    AuthenticationProvider,
    AuthenticationUnavailable,
    TrustedRequestContext,
)

__all__ = ["AuthenticationProvider", "AuthenticationUnavailable", "TrustedRequestContext"]
