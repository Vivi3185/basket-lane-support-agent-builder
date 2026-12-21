"""Pure deterministic refund eligibility evaluation; no approvals or side effects."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from .models import CustomerIdentity, OrderSummary
from .policy import PolicyConfiguration


class RefundEligibility(str, Enum):
    """Whether the supplied refund request satisfies configured policy rules."""

    ELIGIBLE = "eligible"
    INELIGIBLE = "ineligible"


class RefundReasonCode(str, Enum):
    """Stable machine-readable explanation for a refund evaluation result."""

    ELIGIBLE = "eligible"
    CUSTOMER_MISMATCH = "customer_mismatch"
    ORDER_NOT_DELIVERED = "order_not_delivered"
    DELIVERY_DATE_MISSING = "delivery_date_missing"
    DELIVERY_DATE_INVALID = "delivery_date_invalid"
    REFUND_WINDOW_EXPIRED = "refund_window_expired"
    CURRENCY_MISMATCH = "currency_mismatch"
    AMOUNT_INVALID = "amount_invalid"
    AMOUNT_EXCEEDS_PAID = "amount_exceeds_paid"
    AMOUNT_EXCEEDS_MAXIMUM = "amount_exceeds_maximum"
    AMOUNT_EXCEEDS_MANAGER_LIMIT = "amount_exceeds_manager_limit"


@dataclass(frozen=True)
class RefundEvaluation:
    """Immutable result of a policy-only evaluation."""

    eligibility: RefundEligibility
    reason_code: RefundReasonCode
    order_id: str
    amount: Decimal
    currency: str
    days_since_delivery: int | None
    refund_window_days: int

    @property
    def eligible(self) -> bool:
        """Return whether the decision's eligibility status is eligible."""

        return self.eligibility is RefundEligibility.ELIGIBLE


def evaluate_refund(
    customer: CustomerIdentity,
    order: OrderSummary,
    policy: PolicyConfiguration,
    requested_amount: Decimal,
    requested_currency: str,
    evaluated_on: date,
) -> RefundEvaluation:
    """Evaluate refund policy without interpreting messages or performing actions.

    The refund window is inclusive: a request is within the window when its age is
    between zero and ``policy.refund_window_days``, including the final day. Dates
    are calendar dates with no time zone. ``datetime`` values are rejected because
    they carry time and potentially timezone semantics that this policy does not use.

    ``manager_approval_limit`` is treated as an eligibility ceiling in this stage.
    This function does not initiate or simulate an approval workflow.
    """

    if isinstance(evaluated_on, datetime) or not isinstance(evaluated_on, date):
        raise TypeError("evaluated_on must be a date, not a datetime")

    days_since_delivery: int | None = None

    def decision(reason_code: RefundReasonCode) -> RefundEvaluation:
        return RefundEvaluation(
            eligibility=(
                RefundEligibility.ELIGIBLE
                if reason_code is RefundReasonCode.ELIGIBLE
                else RefundEligibility.INELIGIBLE
            ),
            reason_code=reason_code,
            order_id=order.order_id,
            amount=requested_amount,
            currency=requested_currency,
            days_since_delivery=days_since_delivery,
            refund_window_days=policy.refund_window_days,
        )

    if customer.subject != order.owner_subject:
        return decision(RefundReasonCode.CUSTOMER_MISMATCH)
    if order.status.casefold() != "delivered":
        return decision(RefundReasonCode.ORDER_NOT_DELIVERED)
    if order.delivered_on is None:
        return decision(RefundReasonCode.DELIVERY_DATE_MISSING)
    if isinstance(order.delivered_on, datetime) or not isinstance(order.delivered_on, date):
        return decision(RefundReasonCode.DELIVERY_DATE_INVALID)

    days_since_delivery = (evaluated_on - order.delivered_on).days
    if days_since_delivery < 0:
        return decision(RefundReasonCode.DELIVERY_DATE_INVALID)
    if days_since_delivery > policy.refund_window_days:
        return decision(RefundReasonCode.REFUND_WINDOW_EXPIRED)

    if requested_currency != policy.currency or order.currency != policy.currency:
        return decision(RefundReasonCode.CURRENCY_MISMATCH)
    if not isinstance(requested_amount, Decimal) or not requested_amount.is_finite() or requested_amount <= Decimal("0"):
        return decision(RefundReasonCode.AMOUNT_INVALID)
    if requested_amount > order.amount_paid:
        return decision(RefundReasonCode.AMOUNT_EXCEEDS_PAID)
    if requested_amount > policy.maximum_refund_amount:
        return decision(RefundReasonCode.AMOUNT_EXCEEDS_MAXIMUM)
    if requested_amount > policy.manager_approval_limit:
        return decision(RefundReasonCode.AMOUNT_EXCEEDS_MANAGER_LIMIT)
    return decision(RefundReasonCode.ELIGIBLE)
