"""Provider-neutral values used by the Stage 4 orchestration boundary."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import re

from .approval import ApprovalRecord, _request_digest
from .models import OrderSummary, RefundRequest
from .refund_policy import RefundEvaluation


class RefundExecutionStatus(str, Enum):
    """Certainty of a refund adapter's execution outcome."""

    CONFIRMED_SUCCESS = "confirmed_success"
    CONFIRMED_FAILURE = "confirmed_failure"
    UNKNOWN = "unknown"


class RefundIntakeStatus(str, Enum):
    """Result of a policy-gated request to start a refund review."""

    INELIGIBLE = "ineligible"
    PENDING_APPROVAL = "pending_approval"
    EXISTING_REQUEST = "existing_request"


@dataclass(frozen=True)
class OrderSnapshot:
    """Order data and optional authoritative revision from one repository read."""

    order: OrderSummary
    revision: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.order, OrderSummary):
            raise ValueError("order must be an OrderSummary")
        if self.revision is not None and not self.revision.strip():
            raise ValueError("revision must not be empty when provided")


@dataclass(frozen=True)
class RefundExecutionResult:
    """Provider-neutral outcome; UNKNOWN means the adapter cannot confirm either way.

    ``provider_reference`` uses the non-URL opaque form ``ref_`` followed by 1–64
    ASCII letters, digits, underscore, or hyphen characters. Adapters must never
    place credentials, tokens, or personal information in this field. The strict
    shape prevents common accidental disclosure forms but cannot establish the
    semantic safety of arbitrary provider data; production adapters must map
    provider references to locally generated opaque IDs where needed.
    """

    status: RefundExecutionStatus
    provider_reference: str | None = None
    failure_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, RefundExecutionStatus):
            raise ValueError("status must be a RefundExecutionStatus")
        if self.provider_reference is not None and (
            not isinstance(self.provider_reference, str)
            or re.fullmatch(r"ref_[A-Za-z0-9][A-Za-z0-9_-]{0,63}", self.provider_reference) is None
        ):
            raise ValueError("provider_reference must use the safe opaque ref_ format")
        if self.failure_code is not None and not self.failure_code.strip():
            raise ValueError("failure_code must not be empty when provided")


@dataclass(frozen=True)
class ApprovedRefundCommand:
    """Exact approved request snapshot passed to a refund execution adapter."""

    request: RefundRequest
    request_digest: str
    approved_at: datetime
    order_revision: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, RefundRequest):
            raise ValueError("request must be a RefundRequest")
        if not isinstance(self.request_digest, str) or len(self.request_digest) != 64:
            raise ValueError("request_digest must be a SHA-256 digest")
        if any(character not in "0123456789abcdef" for character in self.request_digest):
            raise ValueError("request_digest must be lowercase hexadecimal")
        if self.request_digest != _request_digest(self.request):
            raise ValueError("request_digest does not match the exact request")
        if self.approved_at.tzinfo is None or self.approved_at.utcoffset() is None:
            raise ValueError("approved_at must be timezone-aware")
        if self.order_revision is not None and not self.order_revision.strip():
            raise ValueError("order_revision must not be empty when provided")

    @classmethod
    def from_approval_record(
        cls,
        record: ApprovalRecord,
        order_revision: str | None = None,
    ) -> "ApprovedRefundCommand":
        """Build a command only from a verified authoritative approved record."""

        if not isinstance(record, ApprovalRecord):
            raise ValueError("record must be an ApprovalRecord")
        if record.state.value != "approved":
            raise ValueError("approval record must be approved")
        if record.transitioned_at is None:
            raise ValueError("approved record must have a transition timestamp")
        if record.transitioned_at < record.created_at:
            raise ValueError("approval decision cannot precede request creation")
        if record.transitioned_at >= record.expires_at:
            raise ValueError("approval decision must occur before request expiry")
        return cls(record.request, record.request_digest, record.transitioned_at, order_revision)

    @property
    def idempotency_key(self) -> str:
        """Use the unique approval request ID for stable retries."""

        return self.request.request_id


@dataclass(frozen=True)
class RefundIntakeResult:
    """Refund eligibility result and optional authoritative pending approval record."""

    status: RefundIntakeStatus
    evaluation: RefundEvaluation
    approval_record: ApprovalRecord | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, RefundIntakeStatus):
            raise ValueError("status must be a RefundIntakeStatus")
        if not isinstance(self.evaluation, RefundEvaluation):
            raise ValueError("evaluation must be a RefundEvaluation")
        if self.status is RefundIntakeStatus.PENDING_APPROVAL:
            if (
                not isinstance(self.approval_record, ApprovalRecord)
                or self.approval_record.state.value != "pending"
            ):
                raise ValueError("pending result requires an authoritative pending approval record")
        elif self.status is RefundIntakeStatus.INELIGIBLE and self.approval_record is not None:
            raise ValueError("ineligible result must not include an approval record")
        elif self.status is RefundIntakeStatus.EXISTING_REQUEST and not isinstance(
            self.approval_record, ApprovalRecord
        ):
            raise ValueError("existing-request result requires the authoritative approval record")
