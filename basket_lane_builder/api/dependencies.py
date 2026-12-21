"""FastAPI dependency boundaries with fail-closed host authentication."""

from __future__ import annotations

from fastapi import HTTPException, Request, status

from ..security.request_context import AuthenticationUnavailable, TrustedRequestContext


async def get_trusted_request_context(request: Request) -> TrustedRequestContext:
    """Get identity only through the host authentication provider.

    No provider is installed by default. That is an authentication failure, not
    anonymous access or a development identity.
    """

    provider = getattr(request.app.state, "authentication_provider", None)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    try:
        context = await provider.authenticate(request)
    except AuthenticationUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="authentication unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="authentication unavailable") from exc
    if not is_valid_context(context):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    return context


def is_valid_context(value: object) -> bool:
    """Defensively validate even dependency overrides and host adapter results."""

    return (
        isinstance(value, TrustedRequestContext)
        and value.authenticated is True
        and bool(value.tenant_id)
        and bool(value.customer_subject.strip())
        and isinstance(value.authorization_context, frozenset)
    )


def get_services(request: Request):
    """Return host-composed services or fail closed when composition is absent."""

    from .app import ApiServices

    services = getattr(request.app.state, "services", None)
    if not isinstance(services, ApiServices):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="application unavailable")
    return services
