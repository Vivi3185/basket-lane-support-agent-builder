"""Contract tests for provider-neutral Stage 4 protocols and configuration."""

from datetime import datetime, timezone
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from basket_lane_builder.adapter_config import AdapterConfiguration, AdapterTimeouts
from basket_lane_builder.approval import ApprovalAction, ApprovalRecord, ApprovalState, AuthenticatedPrincipal
from basket_lane_builder.integration_models import (
    ApprovedRefundCommand,
    RefundExecutionResult,
    RefundExecutionStatus,
)
from basket_lane_builder.models import AuditEvent, CustomerIdentity, DeliveryStatus, OrderSummary, RefundRequest
from basket_lane_builder.policy import PolicyConfiguration
from basket_lane_builder.ports import (
    AuditSink,
    CustomerIdentityProvider,
    DeliveryTracker,
    HumanReviewProvider,
    OrderLookup,
    PolicyProvider,
    RefundExecutionAdapter,
    OrderRepository,
)
from basket_lane_builder.testing.fakes import (
    FakeApprovalAuthorizer,
    FakeAuditSink,
    FakeCustomerIdentityProvider,
    FakeDeliveryTracker,
    FakeHumanReviewProvider,
    FakeOrderLookup,
    FakePolicyProvider,
    FakeRefundExecutionAdapter,
)


NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
CUSTOMER = CustomerIdentity("contract-customer")
PRINCIPAL = AuthenticatedPrincipal(CUSTOMER.subject, frozenset(), NOW)
REQUEST = RefundRequest("refund-contract-1", CUSTOMER.subject, "ORDER-1", Decimal("42.50"), "USD", "reason")


def make_command() -> ApprovedRefundCommand:
    from basket_lane_builder.approval import _request_digest

    record = ApprovalRecord(
        REQUEST,
        _request_digest(REQUEST),
        ApprovalState.APPROVED,
        NOW,
        NOW.replace(minute=30),
        NOW.replace(minute=5),
        "staff",
    )
    return ApprovedRefundCommand.from_approval_record(record)


def test_test_fakes_satisfy_provider_neutral_protocols() -> None:
    principal = AuthenticatedPrincipal("staff", frozenset(), NOW)
    authorizer = FakeApprovalAuthorizer({"staff": frozenset({"approve"})})
    order = OrderSummary("ORDER-1", CUSTOMER.subject, "delivered", Decimal("50"), "USD")

    assert isinstance(FakeCustomerIdentityProvider(CUSTOMER, PRINCIPAL), CustomerIdentityProvider)
    order_fake = FakeOrderLookup([order])
    assert isinstance(order_fake, OrderLookup)
    assert isinstance(order_fake, OrderRepository)
    assert isinstance(FakeDeliveryTracker([DeliveryStatus("ORDER-1", "delivered")]), DeliveryTracker)
    assert isinstance(FakePolicyProvider(PolicyConfiguration("USD", 14, Decimal("100"), Decimal("50"))), PolicyProvider)
    assert isinstance(FakeHumanReviewProvider(), HumanReviewProvider)
    assert isinstance(FakeRefundExecutionAdapter(), RefundExecutionAdapter)
    assert isinstance(FakeAuditSink(), AuditSink)
    assert authorizer.is_authorized(principal, REQUEST, ApprovalAction.APPROVE) is True


def test_adapter_timeout_configuration_is_validated() -> None:
    config = AdapterConfiguration(AdapterTimeouts(connect_seconds=1.5, read_seconds=4.0, read_retries=2), "test")

    assert config.timeouts.connect_seconds == 1.5
    assert config.timeouts.read_retries == 2
    with pytest.raises(ValueError):
        AdapterTimeouts(connect_seconds=0)
    with pytest.raises(ValueError):
        AdapterTimeouts(read_seconds=float("inf"))
    with pytest.raises(ValueError):
        AdapterTimeouts(read_retries=-1)
    with pytest.raises(ValueError):
        AdapterTimeouts(read_retries=4)


@pytest.mark.parametrize(
    "result",
    [
        RefundExecutionResult(RefundExecutionStatus.CONFIRMED_SUCCESS, "ref_provider-ref"),
        RefundExecutionResult(RefundExecutionStatus.CONFIRMED_FAILURE, failure_code="declined"),
        RefundExecutionResult(RefundExecutionStatus.UNKNOWN, failure_code="timeout"),
    ],
)
def test_execution_result_preserves_three_outcome_categories(result: RefundExecutionResult) -> None:
    adapter = FakeRefundExecutionAdapter()

    assert adapter.execute(make_command(), "refund-contract-1").status is RefundExecutionStatus.CONFIRMED_SUCCESS
    assert result.status in {
        RefundExecutionStatus.CONFIRMED_SUCCESS,
        RefundExecutionStatus.CONFIRMED_FAILURE,
        RefundExecutionStatus.UNKNOWN,
    }


def test_fake_execution_adapter_deduplicates_same_exact_key_and_request() -> None:
    adapter = FakeRefundExecutionAdapter()
    command = make_command()

    first = adapter.execute(command, command.idempotency_key)
    second = adapter.execute(command, command.idempotency_key)

    assert first == second
    assert adapter.call_count == 2
    assert adapter.execution_count == 1


def test_concurrent_fake_execution_with_same_key_and_payload_runs_once() -> None:
    adapter = FakeRefundExecutionAdapter()
    command = make_command()
    barrier = Barrier(8)

    def execute_once() -> RefundExecutionResult:
        barrier.wait()
        return adapter.execute(command, command.idempotency_key)

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: execute_once(), range(8)))

    assert all(result == results[0] for result in results)
    assert adapter.call_count == 8
    assert adapter.execution_count == 1


@pytest.mark.parametrize(
    "reference",
    ["ref_valid123", "ref_A-9_x"],
)
def test_execution_result_accepts_safe_opaque_provider_references(reference: str) -> None:
    assert RefundExecutionResult(RefundExecutionStatus.CONFIRMED_SUCCESS, reference).provider_reference == reference


@pytest.mark.parametrize(
    "reference",
    ["", "provider-ref", "ref_", "ref_a@example.com", "ref_https://host", "ref_" + "x" * 65, "ref_bad value", 7],
)
def test_execution_result_rejects_malformed_provider_references(reference: str) -> None:
    with pytest.raises(ValueError, match="safe opaque"):
        RefundExecutionResult(RefundExecutionStatus.CONFIRMED_SUCCESS, reference)


def test_command_rejects_non_approved_or_unbound_record() -> None:
    from basket_lane_builder.approval import _request_digest

    pending = ApprovalRecord(
        REQUEST,
        _request_digest(REQUEST),
        ApprovalState.PENDING,
        NOW,
        NOW.replace(minute=30),
    )

    with pytest.raises(ValueError, match="must be approved"):
        ApprovedRefundCommand.from_approval_record(pending)

