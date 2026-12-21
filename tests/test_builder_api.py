"""API composition and tenant isolation tests using only local test fakes."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from basket_lane_builder.api.app import ApiServices, create_api_app
from basket_lane_builder.api.dependencies import get_trusted_request_context
from basket_lane_builder.conversation import ConversationController, ConversationSettings
from basket_lane_builder.conversation_ports import ConversationStateStore
from basket_lane_builder.composition import create_application
from basket_lane_builder.errors import IntegrationError
from basket_lane_builder.models import CustomerIdentity
from basket_lane_builder.security.request_context import TrustedRequestContext
from basket_lane_builder.testing.conversation_fakes import (
    FakeConversationStateStore,
    FakeHumanSupportHandoff,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def api_client(app, *, raise_server_exceptions: bool = True) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_server_exceptions)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


class StaticReadiness:
    def __init__(self, ready: bool = True, error: Exception | None = None) -> None:
        self.ready = ready
        self.error = error

    async def is_ready(self) -> bool:
        if self.error is not None:
            raise self.error
        return self.ready


class NoBusinessActions:
    """Fake business port for greeting and state-boundary tests only."""

    def track_order(self, _order_id: str):
        raise AssertionError("tracking is outside this API test")

    def request_refund_review(self, *_args, **_kwargs):
        raise AssertionError("refund intake is outside this API test")


def make_app(
    context: object | None = None,
    *,
    ready: bool = True,
    store: ConversationStateStore | None = None,
    authentication_provider=None,
):
    state_store = store or FakeConversationStateStore()
    controller = ConversationController(
        NoBusinessActions(),  # type: ignore[arg-type]
        state_store,
        FakeHumanSupportHandoff(),
        ConversationSettings("INR", timedelta(minutes=10), r"\bBL-\d{5}\b"),
    )
    app = create_api_app(
        ApiServices(controller, state_store, StaticReadiness(ready)), authentication_provider
    )
    if context is not None:
        app.dependency_overrides[get_trusted_request_context] = lambda: context
    return app


def customer_context(tenant: str = "tenant-a", subject: str = "customer-a") -> TrustedRequestContext:
    return TrustedRequestContext(tenant, subject, True, frozenset({"customer"}))


@pytest.mark.anyio
async def test_application_starts_and_live_is_non_sensitive() -> None:
    app = create_api_app()
    async with api_client(app) as client:
        response = await client.get("/live")

    assert response.status_code == 200
    assert response.json() == {"status": "live"}


@pytest.mark.anyio
async def test_uncomposed_application_is_not_ready() -> None:
    async with api_client(create_api_app()) as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_host_composition_factory_returns_an_unprivileged_api_shell() -> None:
    state_store = FakeConversationStateStore()
    controller = ConversationController(
        NoBusinessActions(),  # type: ignore[arg-type]
        state_store,
        FakeHumanSupportHandoff(),
        ConversationSettings("INR", timedelta(minutes=10), r"\bBL-\d{5}\b"),
    )
    app = create_application(ApiServices(controller, state_store, StaticReadiness()), None)

    assert app.state.authentication_provider is None
    assert {route.path for route in app.routes} >= {
        "/live",
        "/ready",
        "/api/v1/conversations",
        "/api/v1/conversations/{conversation_id}",
        "/api/v1/conversations/{conversation_id}/messages",
    }


@pytest.mark.anyio
async def test_ready_reports_injected_dependency_state_without_details() -> None:
    async with api_client(make_app(ready=False)) as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert "error" not in response.text.lower()


@pytest.mark.anyio
async def test_ready_probe_exception_fails_closed_without_leaking_error() -> None:
    state_store = FakeConversationStateStore()
    controller = ConversationController(
        NoBusinessActions(),  # type: ignore[arg-type]
        state_store,
        FakeHumanSupportHandoff(),
        ConversationSettings("INR", timedelta(minutes=10), r"\bBL-\d{5}\b"),
    )

    class BrokenProbe:
        async def is_ready(self) -> bool:
            raise RuntimeError("postgres password=secret")

    app = create_api_app(ApiServices(controller, state_store, BrokenProbe()))
    async with api_client(app) as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert "secret" not in response.text


@pytest.mark.anyio
async def test_missing_authentication_fails_closed() -> None:
    async with api_client(make_app()) as client:
        response = await client.post("/api/v1/conversations", json={"message": "hello"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


@pytest.mark.anyio
async def test_host_authentication_provider_supplies_trusted_context() -> None:
    context = customer_context()

    class HostProvider:
        async def authenticate(self, _request):
            return context

    app = make_app(authentication_provider=HostProvider())
    async with api_client(app) as client:
        response = await client.post("/api/v1/conversations", json={"message": "hello"})

    assert response.status_code == 201
    assert response.json()["version"] == 1


@pytest.mark.anyio
async def test_invalid_trusted_context_override_fails_closed() -> None:
    async with api_client(make_app(object())) as client:
        response = await client.post("/api/v1/conversations", json={"message": "hello"})

    assert response.status_code == 401


def test_host_context_constructor_rejects_unauthenticated_or_invalid_tenant() -> None:
    import pytest

    with pytest.raises(ValueError):
        TrustedRequestContext("tenant-a", "customer-a", False)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        TrustedRequestContext("bad:tenant", "customer-a", True)


@pytest.mark.anyio
async def test_valid_conversation_creation_and_continuation_use_controller() -> None:
    app = make_app(customer_context())
    async with api_client(app) as client:
        created = await client.post("/api/v1/conversations", json={"message": "hello"})
        conversation_id = created.json()["conversation_id"]
        continued = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"message": "Thanks"}
        )

    assert created.status_code == 201
    assert created.json()["reply"].startswith("Hi!")
    assert created.json()["version"] == 1
    assert continued.status_code == 200
    assert continued.json()["version"] == 2


@pytest.mark.anyio
async def test_get_returns_only_permitted_status_fields() -> None:
    app = make_app(customer_context())
    async with api_client(app) as client:
        created = (await client.post("/api/v1/conversations", json={"message": "hello"})).json()
        response = await client.get(f"/api/v1/conversations/{created['conversation_id']}")

    assert response.status_code == 200
    assert response.json() == {
        "conversation_id": created["conversation_id"],
        "status": "active",
        "intent": "general",
        "version": 1,
    }
    assert "customer_subject" not in response.json()
    assert "reason" not in response.json()


@pytest.mark.anyio
async def test_customer_a_cannot_read_or_continue_customer_b_conversation() -> None:
    context = [customer_context("tenant-a", "customer-a")]
    app = make_app()
    app.dependency_overrides[get_trusted_request_context] = lambda: context[0]
    async with api_client(app) as client:
        created = (await client.post("/api/v1/conversations", json={"message": "hello"})).json()
        context[0] = customer_context("tenant-a", "customer-b")
        read = await client.get(f"/api/v1/conversations/{created['conversation_id']}")
        continued = await client.post(
            f"/api/v1/conversations/{created['conversation_id']}/messages", json={"message": "yes"}
        )

    assert read.status_code == continued.status_code == 404
    assert read.json()["error"]["code"] == "not_found"


@pytest.mark.anyio
async def test_tenant_a_cannot_read_tenant_b_conversation_even_for_same_subject() -> None:
    context = [customer_context("tenant-a", "customer-a")]
    app = make_app()
    app.dependency_overrides[get_trusted_request_context] = lambda: context[0]
    async with api_client(app) as client:
        created = (await client.post("/api/v1/conversations", json={"message": "hello"})).json()
        context[0] = customer_context("tenant-b", "customer-a")
        response = await client.get(f"/api/v1/conversations/{created['conversation_id']}")

    assert response.status_code == 404


@pytest.mark.anyio
async def test_body_cannot_override_tenant_or_customer_identity() -> None:
    app = make_app(customer_context())
    async with api_client(app) as client:
        response = await client.post(
            "/api/v1/conversations",
            json={"message": "hello", "tenant_id": "tenant-b", "customer_subject": "customer-b"},
        )

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "invalid_request", "message": "Request data was invalid."}
    }
    assert "tenant-b" not in response.text


@pytest.mark.anyio
async def test_invalid_and_oversized_messages_have_safe_errors() -> None:
    app = make_app(customer_context())
    async with api_client(app) as client:
        invalid = await client.post("/api/v1/conversations", json={"message": "   "})
        oversized = await client.post("/api/v1/conversations", json={"message": "x" * 2001})
        too_large = await client.post("/api/v1/conversations", content=b"x" * 9000)

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "invalid_request"
    assert oversized.status_code == 422
    assert oversized.json()["error"]["code"] == "invalid_request"
    assert too_large.status_code == 413
    assert too_large.json()["error"]["code"] == "request_too_large"


@pytest.mark.anyio
async def test_missing_conversation_is_not_created_by_message_route() -> None:
    store = FakeConversationStateStore()
    app = make_app(customer_context(), store=store)
    async with api_client(app) as client:
        response = await client.post(
            "/api/v1/conversations/00000000-0000-0000-0000-000000000001/messages",
            json={"message": "hello"},
        )

    assert response.status_code == 404
    assert store._states == {}


@pytest.mark.anyio
async def test_internal_dependency_errors_are_mapped_without_sensitive_details() -> None:
    class BrokenStore(FakeConversationStateStore):
        def save(self, state, expected_version):
            raise IntegrationError("postgres password=private-value")

    app = make_app(customer_context(), store=BrokenStore())
    async with api_client(app) as client:
        response = await client.post("/api/v1/conversations", json={"message": "hello"})

    assert response.status_code == 503
    assert response.json() == {
        "error": {"code": "service_unavailable", "message": "Service is unavailable."}
    }
    assert "private-value" not in response.text


@pytest.mark.anyio
async def test_unexpected_exception_response_does_not_include_stack_or_credentials() -> None:
    class BrokenStore(FakeConversationStateStore):
        def save(self, state, expected_version):
            raise RuntimeError("api_key=secret-value")

    app = make_app(customer_context(), store=BrokenStore())
    async with api_client(app, raise_server_exceptions=False) as client:
        response = await client.post("/api/v1/conversations", json={"message": "hello"})

    assert response.status_code == 500
    assert "secret-value" not in response.text
    assert "Traceback" not in response.text
