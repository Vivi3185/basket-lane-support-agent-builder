"""FastAPI app factory, bounded request bodies, and safe error mapping."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Protocol

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..conversation import ConversationController
from ..conversation_ports import ConversationStateStore
from ..security.request_context import AuthenticationProvider
from .dependencies import get_services
from .routes.conversations import router as conversations_router
from .routes.health import router as health_router
from .schemas import ErrorResponse

MAX_REQUEST_BODY_BYTES = 8192


class ReadinessProbe(Protocol):
    """Host-owned readiness check for all required dependencies in this app."""

    async def is_ready(self) -> bool:
        """Return exactly True only when required dependencies can serve requests."""


@dataclass(frozen=True)
class ApiServices:
    """Host-composed Stage 5 controller, matching state store, and readiness probe."""

    controller: ConversationController
    state_store: ConversationStateStore
    readiness_probe: ReadinessProbe


class RequestBodyLimitMiddleware:
    """Reject requests whose declared body size exceeds the shell's bound.

    The reverse proxy/ASGI server must also enforce a hard streamed-body limit;
    the application schema independently bounds message text.
    """

    def __init__(self, app: ASGIApp, limit_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
        self.app = app
        self.limit_bytes = limit_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
                if declared_length < 0:
                    await self._bad_length(send)
                    return
                if declared_length > self.limit_bytes:
                    await self._too_large(send)
                    return
            except ValueError:
                await self._bad_length(send)
                return

        await self.app(scope, receive, send)

    @staticmethod
    async def _too_large(send: Send) -> None:
        await RequestBodyLimitMiddleware._json_response(
            413,
            {"error": {"code": "request_too_large", "message": "Request body is too large."}},
            send,
        )

    @staticmethod
    async def _bad_length(send: Send) -> None:
        await RequestBodyLimitMiddleware._json_response(
            400,
            {"error": {"code": "invalid_request", "message": "Request data was invalid."}},
            send,
        )

    @staticmethod
    async def _json_response(status_code: int, data: dict, send: Send) -> None:
        body = json.dumps(data, separators=(",", ":")).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})


def create_api_app(
    services: ApiServices | None = None,
    authentication_provider: AuthenticationProvider | None = None,
) -> FastAPI:
    """Build an app from host dependencies; without auth, customer routes deny access."""

    app = FastAPI(title="Basket Lane Support API", version="1.0", docs_url=None, redoc_url=None)
    app.state.services = services
    app.state.authentication_provider = authentication_provider
    app.add_middleware(RequestBodyLimitMiddleware)
    app.include_router(health_router)
    app.include_router(conversations_router)

    @app.exception_handler(RequestValidationError)
    async def invalid_request_handler(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            ErrorResponse(error={"code": "invalid_request", "message": "Request data was invalid."}).model_dump(),
            status_code=422,
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        code_by_status = {
            401: "authentication_required",
            404: "not_found",
            413: "request_too_large",
            422: "invalid_request",
            503: "service_unavailable",
        }
        messages = {
            "authentication_required": "Authentication is required.",
            "not_found": "Resource not found.",
            "request_too_large": "Request body is too large.",
            "invalid_request": "Request data was invalid.",
            "service_unavailable": "Service is unavailable.",
        }
        code = code_by_status.get(exc.status_code, "request_failed")
        return JSONResponse(
            ErrorResponse(error={"code": code, "message": messages.get(code, "Request could not be completed.")}).model_dump(),
            status_code=exc.status_code,
        )

    from ..errors import IntegrationError

    @app.exception_handler(IntegrationError)
    async def integration_error_handler(_request: Request, _exc: IntegrationError) -> JSONResponse:
        return JSONResponse(
            ErrorResponse(error={"code": "service_unavailable", "message": "Service is unavailable."}).model_dump(),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            ErrorResponse(error={"code": "internal_error", "message": "The request could not be completed."}).model_dump(),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    return app


# Safe health-only shell for local startup checks. Protected routes remain
# unavailable until a host explicitly composes services and authentication.
app = create_api_app()
