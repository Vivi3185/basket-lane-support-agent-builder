"""Independent tests for deterministic builder refund policy evaluation."""

from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from basket_lane_builder.models import CustomerIdentity, OrderSummary
from basket_lane_builder.policy import PolicyConfiguration
from basket_lane_builder.refund_policy import (
    RefundEligibility,
    RefundReasonCode,
    evaluate_refund,
)


CUSTOMER = CustomerIdentity("customer-stage2")
POLICY = PolicyConfiguration("USD", 14, Decimal("500.00"), Decimal("200.00"))
DELIVERED_ON = date(2026, 5, 1)


def make_order(
    *,
    status: str = "delivered",
    delivered_on: date | None = DELIVERED_ON,
    amount_paid: Decimal = Decimal("150.00"),
    currency: str = "USD",
) -> OrderSummary:
    return OrderSummary("ORDER-STAGE2", CUSTOMER.subject, status, amount_paid, currency, delivered_on=delivered_on)


def evaluate(
    *,
    order: OrderSummary | None = None,
    customer: CustomerIdentity = CUSTOMER,
    policy: PolicyConfiguration = POLICY,
    amount: Decimal = Decimal("50.00"),
    currency: str = "USD",
    today: date = DELIVERED_ON + timedelta(days=14),
):
    return evaluate_refund(customer, order or make_order(), policy, amount, currency, today)


def test_valid_refund_is_eligible_on_final_window_day() -> None:
    result = evaluate()

    assert result.eligibility is RefundEligibility.ELIGIBLE
    assert result.reason_code is RefundReasonCode.ELIGIBLE
    assert result.days_since_delivery == 14
    assert result.amount == Decimal("50.00")


def test_refund_beyond_final_window_day_is_rejected() -> None:
    result = evaluate(today=DELIVERED_ON + timedelta(days=15))

    assert result.eligibility is RefundEligibility.INELIGIBLE
    assert result.reason_code is RefundReasonCode.REFUND_WINDOW_EXPIRED
    assert result.days_since_delivery == 15


def test_undelivered_order_is_rejected() -> None:
    result = evaluate(order=make_order(status="shipped", delivered_on=None))

    assert result.reason_code is RefundReasonCode.ORDER_NOT_DELIVERED


def test_delivered_order_without_delivery_date_is_rejected() -> None:
    result = evaluate(order=make_order(delivered_on=None))

    assert result.reason_code is RefundReasonCode.DELIVERY_DATE_MISSING


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity")])
def test_invalid_amount_is_rejected(amount: Decimal) -> None:
    result = evaluate(amount=amount)

    assert result.reason_code is RefundReasonCode.AMOUNT_INVALID


def test_non_decimal_amount_is_rejected() -> None:
    result = evaluate(amount=50)  # type: ignore[arg-type]

    assert result.reason_code is RefundReasonCode.AMOUNT_INVALID


def test_amount_above_paid_amount_is_rejected() -> None:
    result = evaluate(amount=Decimal("150.01"))

    assert result.reason_code is RefundReasonCode.AMOUNT_EXCEEDS_PAID


def test_currency_mismatch_is_rejected() -> None:
    result = evaluate(currency="EUR")

    assert result.reason_code is RefundReasonCode.CURRENCY_MISMATCH


def test_order_currency_mismatch_is_rejected() -> None:
    result = evaluate(order=make_order(currency="EUR"))

    assert result.reason_code is RefundReasonCode.CURRENCY_MISMATCH


def test_maximum_refund_limit_is_enforced() -> None:
    policy = PolicyConfiguration("USD", 14, Decimal("40.00"), Decimal("40.00"))
    result = evaluate(policy=policy, amount=Decimal("50.00"))

    assert result.reason_code is RefundReasonCode.AMOUNT_EXCEEDS_MAXIMUM


def test_manager_approval_limit_is_enforced_as_stage_policy_ceiling() -> None:
    order = make_order(amount_paid=Decimal("300.00"))
    result = evaluate(order=order, amount=Decimal("200.01"))

    assert result.reason_code is RefundReasonCode.AMOUNT_EXCEEDS_MANAGER_LIMIT


def test_customer_ownership_mismatch_is_rejected() -> None:
    result = evaluate(customer=CustomerIdentity("someone-else"))

    assert result.reason_code is RefundReasonCode.CUSTOMER_MISMATCH


def test_future_delivery_date_is_rejected() -> None:
    result = evaluate(today=DELIVERED_ON - timedelta(days=1))

    assert result.reason_code is RefundReasonCode.DELIVERY_DATE_INVALID


def test_datetime_evaluation_date_is_rejected() -> None:
    aware_datetime = datetime(2026, 5, 15, tzinfo=timezone.utc)

    with pytest.raises(TypeError, match="must be a date, not a datetime"):
        evaluate_refund(CUSTOMER, make_order(), POLICY, Decimal("50"), "USD", aware_datetime)  # type: ignore[arg-type]


def test_decision_is_immutable() -> None:
    result = evaluate()

    with pytest.raises(FrozenInstanceError):
        result.reason_code = RefundReasonCode.REFUND_WINDOW_EXPIRED  # type: ignore[misc]
