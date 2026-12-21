"""Self-contained tests for the new builder package's typed values and ports."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from basket_lane_builder.models import (
    ApprovalDecision,
    AuditEvent,
    CustomerIdentity,
    DeliveryStatus,
    OrderSummary,
    RefundRequest,
)
from basket_lane_builder.ports import AuditSink, DeliveryTracker, HumanApprover, OrderLookup, RefundRequester


def test_domain_values_accept_valid_data() -> None:
    customer = CustomerIdentity("customer-1", "buyer@example.test")
    order = OrderSummary("ORDER-1", customer.subject, "delivered", Decimal("25.50"), "USD", date(2026, 1, 1))
    delivery = DeliveryStatus(order.order_id, "delivered", delivered_on=date(2026, 1, 2))
    request = RefundRequest("request-1", customer.subject, order.order_id, Decimal("10.00"), "USD", "Damaged item")
    decision = ApprovalDecision("request-1", True, "approver-1", datetime.now(timezone.utc))
    event = AuditEvent("event-1", "refund_approved", datetime.now(timezone.utc), "approver-1", "request-1")

    assert customer.subject == "customer-1"
    assert order.amount_paid == Decimal("25.50")
    assert delivery.status == "delivered"
    assert request.amount == Decimal("10.00")
    assert decision.approved is True
    assert event.request_id == request.request_id


def test_protocols_are_structural_contracts() -> None:
    class Adapter:
        def get_order(self, customer: CustomerIdentity, order_id: str) -> OrderSummary | None:
            return None

        def get_delivery(self, customer: CustomerIdentity, order_id: str) -> DeliveryStatus | None:
            return None

        def request_refund(self, request: RefundRequest) -> str:
            return "adapter-reference"

        def request_approval(self, request: RefundRequest) -> ApprovalDecision:
            return ApprovalDecision(request.request_id, False, "reviewer", datetime.now(timezone.utc))

        def record(self, event: AuditEvent) -> None:
            return None

    adapter = Adapter()
    assert isinstance(adapter, OrderLookup)
    assert isinstance(adapter, DeliveryTracker)
    assert isinstance(adapter, RefundRequester)
    assert isinstance(adapter, HumanApprover)
    assert isinstance(adapter, AuditSink)


@pytest.mark.parametrize(
    "factory",
    [
        lambda: CustomerIdentity(" "),
        lambda: OrderSummary("O-1", "customer", "paid", Decimal("NaN"), "USD"),
        lambda: RefundRequest("R-1", "customer", "O-1", Decimal("0"), "USD", "reason"),
        lambda: ApprovalDecision("R-1", True, "reviewer", datetime(2026, 1, 1)),
        lambda: AuditEvent("E-1", "created", datetime(2026, 1, 1)),
    ],
)
def test_invalid_domain_values_are_rejected(factory) -> None:
    with pytest.raises(ValueError):
        factory()
