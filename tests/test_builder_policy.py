"""Self-contained validation tests for builder refund policy configuration."""

from decimal import Decimal

import pytest

from basket_lane_builder.policy import PolicyConfiguration, PolicyValidationError


def test_valid_policy_accepts_decimal_limits() -> None:
    policy = PolicyConfiguration("USD", 30, Decimal("500.00"), Decimal("100.00"))

    assert policy.currency == "USD"
    assert policy.refund_window_days == 30
    assert policy.maximum_refund_amount == Decimal("500.00")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"currency": "usd", "refund_window_days": 30, "maximum_refund_amount": Decimal("500"), "manager_approval_limit": Decimal("100")},
        {"currency": "US", "refund_window_days": 30, "maximum_refund_amount": Decimal("500"), "manager_approval_limit": Decimal("100")},
        {"currency": "USD", "refund_window_days": 0, "maximum_refund_amount": Decimal("500"), "manager_approval_limit": Decimal("100")},
        {"currency": "USD", "refund_window_days": True, "maximum_refund_amount": Decimal("500"), "manager_approval_limit": Decimal("100")},
        {"currency": "USD", "refund_window_days": 30, "maximum_refund_amount": Decimal("0"), "manager_approval_limit": Decimal("0")},
        {"currency": "USD", "refund_window_days": 30, "maximum_refund_amount": Decimal("NaN"), "manager_approval_limit": Decimal("100")},
        {"currency": "USD", "refund_window_days": 30, "maximum_refund_amount": Decimal("100"), "manager_approval_limit": Decimal("101")},
        {"currency": "USD", "refund_window_days": 30, "maximum_refund_amount": 500, "manager_approval_limit": Decimal("100")},
    ],
)
def test_invalid_policy_is_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(PolicyValidationError):
        PolicyConfiguration(**kwargs)
