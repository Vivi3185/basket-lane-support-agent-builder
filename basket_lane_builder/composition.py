"""Explicit host application composition for the API shell."""

from __future__ import annotations

from fastapi import FastAPI

from .api.app import ApiServices, create_api_app
from .security.request_context import AuthenticationProvider


def create_application(
    services: ApiServices,
    authentication_provider: AuthenticationProvider | None,
) -> FastAPI:
    """Compose the API from host-supplied adapters; no provider is fabricated here.

    If authentication_provider is absent, protected routes fail closed with 401.
    The host is responsible for installing validated identity, persistence,
    orchestration, readiness, and policy dependencies appropriate to its tenant.
    """

    return create_api_app(services, authentication_provider)
