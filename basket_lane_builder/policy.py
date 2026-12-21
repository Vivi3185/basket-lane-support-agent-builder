"""Validated, provider-neutral refund policy configuration models."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal


class PolicyValidationError(ValueError):
    """Raised when refund policy configuration is incomplete or invalid."""


@dataclass(frozen=True)
class PolicyConfiguration:
    """Refund rules for one deployment; amount limits use exact Decimal values."""

    currency: str
    refund_window_days: int
    maximum_refund_amount: Decimal
    manager_approval_limit: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.currency, str) or re.fullmatch(r"[A-Z]{3}", self.currency) is None:
            raise PolicyValidationError("currency must be a three-letter uppercase code")
        if isinstance(self.refund_window_days, bool) or not isinstance(self.refund_window_days, int):
            raise PolicyValidationError("refund_window_days must be an integer")
        if self.refund_window_days <= 0:
            raise PolicyValidationError("refund_window_days must be greater than zero")
        for name, amount in (
            ("maximum_refund_amount", self.maximum_refund_amount),
            ("manager_approval_limit", self.manager_approval_limit),
        ):
            if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= Decimal("0"):
                raise PolicyValidationError(f"{name} must be a finite positive Decimal")
        if self.manager_approval_limit > self.maximum_refund_amount:
            raise PolicyValidationError("manager_approval_limit must not exceed maximum_refund_amount")
