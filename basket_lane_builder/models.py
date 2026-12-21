"""Immutable typed values shared by builder ports and policy configuration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class CustomerIdentity:
    """Trusted identity supplied by the host application's authenticated session."""

    subject: str
    email: str | None = None

    def __post_init__(self) -> None:
        if not self.subject.strip():
            raise ValueError("customer subject must not be empty")
        if self.email is not None and (not self.email.strip() or "@" not in self.email):
            raise ValueError("email must be a non-empty email-like value when provided")


@dataclass(frozen=True)
class OrderSummary:
    """Minimum order fields needed by a support workflow; money is represented exactly."""

    order_id: str
    owner_subject: str
    status: str
    amount_paid: Decimal
    currency: str
    ordered_on: date | None = None
    delivered_on: date | None = None

    def __post_init__(self) -> None:
        if not self.order_id.strip() or not self.owner_subject.strip():
            raise ValueError("order_id and owner_subject must not be empty")
        if not self.status.strip():
            raise ValueError("status must not be empty")
        if not isinstance(self.amount_paid, Decimal) or not self.amount_paid.is_finite():
            raise ValueError("amount_paid must be a finite Decimal")
        if self.amount_paid < Decimal("0"):
            raise ValueError("amount_paid must not be negative")
        if len(self.currency) != 3 or not self.currency.isalpha() or self.currency.upper() != self.currency:
            raise ValueError("currency must be a three-letter uppercase code")


@dataclass(frozen=True)
class DeliveryStatus:
    """Delivery information returned by a delivery adapter."""

    order_id: str
    status: str
    expected_on: date | None = None
    delivered_on: date | None = None

    def __post_init__(self) -> None:
        if not self.order_id.strip() or not self.status.strip():
            raise ValueError("order_id and delivery status must not be empty")


@dataclass(frozen=True)
class RefundRequest:
    """A proposed refund whose amount and currency can be shown to an approver."""

    request_id: str
    customer_subject: str
    order_id: str
    amount: Decimal
    currency: str
    reason: str

    def __post_init__(self) -> None:
        if not all(value.strip() for value in (self.request_id, self.customer_subject, self.order_id, self.reason)):
            raise ValueError("refund request identifiers and reason must not be empty")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= Decimal("0"):
            raise ValueError("refund amount must be a finite positive Decimal")
        if len(self.currency) != 3 or not self.currency.isalpha() or self.currency.upper() != self.currency:
            raise ValueError("currency must be a three-letter uppercase code")


@dataclass(frozen=True)
class ApprovalDecision:
    """Human decision tied to a specific refund request identifier."""

    request_id: str
    approved: bool
    approver_subject: str
    decided_at: datetime
    note: str | None = None

    def __post_init__(self) -> None:
        if not self.request_id.strip() or not self.approver_subject.strip():
            raise ValueError("request_id and approver_subject must not be empty")
        if self.decided_at.tzinfo is None or self.decided_at.utcoffset() is None:
            raise ValueError("decided_at must be timezone-aware")


@dataclass(frozen=True)
class AuditEvent:
    """Provider-neutral audit record; adapters decide storage and retention."""

    event_id: str
    event_type: str
    occurred_at: datetime
    actor_subject: str | None = None
    request_id: str | None = None
    details: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.event_id.strip() or not self.event_type.strip():
            raise ValueError("event_id and event_type must not be empty")
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
