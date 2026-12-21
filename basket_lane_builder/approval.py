"""In-process secure approval workflow contracts and state machine.

This module records approval decisions only. It has no refund execution path.
The included store is process-local and is not durable production replay protection.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Callable, Protocol, runtime_checkable

from .models import AuditEvent, RefundRequest


class ApprovalState(str, Enum):
    """Lifecycle states for one immutable refund approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ApprovalAction(str, Enum):
    """Actions a trusted approver may be authorized to perform."""

    APPROVE = "approve"
    REJECT = "reject"
    CANCEL = "cancel"


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Identity claims passed by the host application to its authorizer.

    Constructing this dataclass does not prove authentication. A host must only
    pass values derived from its authenticated session, and its authorizer must
    verify trusted identity and current permissions. Never build it from customer
    messages, model output, or untrusted request payloads.
    """

    subject: str
    roles: frozenset[str]
    authenticated_at: datetime

    def __post_init__(self) -> None:
        if not self.subject.strip():
            raise ValueError("principal subject must not be empty")
        if any(not role.strip() for role in self.roles):
            raise ValueError("principal roles must not contain empty values")
        if self.authenticated_at.tzinfo is None or self.authenticated_at.utcoffset() is None:
            raise ValueError("authenticated_at must be timezone-aware")


@dataclass(frozen=True)
class ApprovalRecord:
    """Immutable request snapshot and its current workflow state."""

    request: RefundRequest
    request_digest: str
    state: ApprovalState
    created_at: datetime
    expires_at: datetime
    transitioned_at: datetime | None = None
    actor_subject: str | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, RefundRequest):
            raise ValueError("request must be a RefundRequest")
        if not isinstance(self.state, ApprovalState):
            raise ValueError("state must be an ApprovalState")
        if not isinstance(self.request_digest, str) or len(self.request_digest) != 64:
            raise ValueError("request_digest must be a SHA-256 hex digest")
        if any(character not in "0123456789abcdef" for character in self.request_digest):
            raise ValueError("request_digest must be lowercase hexadecimal")
        if self.request_digest != _request_digest(self.request):
            raise ValueError("request_digest does not match the bound request")
        if self.created_at.tzinfo is None or self.created_at.utcoffset() is None:
            raise ValueError("created_at must be timezone-aware")
        if self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware")
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at must be later than created_at")
        if self.transitioned_at is not None and (
            self.transitioned_at.tzinfo is None or self.transitioned_at.utcoffset() is None
        ):
            raise ValueError("transitioned_at must be timezone-aware")


@runtime_checkable
class ApprovalAuthorizer(Protocol):
    """Host-provided authorization checks over trusted identity and current permissions.

    The protocol does not authenticate a principal. Implementations must verify
    that the principal came from the host's trusted authentication boundary and
    check current permissions; they must not rely on caller-supplied role claims.
    """

    def is_authorized_to_create(
        self,
        principal: AuthenticatedPrincipal,
        customer_subject: str,
        order_id: str,
        amount: Decimal,
        currency: str,
        reason: str,
    ) -> bool:
        """Authorize this trusted initiator to create the proposed request."""

    def is_authorized(
        self,
        principal: AuthenticatedPrincipal,
        request: RefundRequest,
        action: ApprovalAction,
    ) -> bool:
        """Return whether this principal may perform this action on this request."""


@runtime_checkable
class ApprovalStore(Protocol):
    """Store approval records and atomically transition pending requests."""

    def create(self, record: ApprovalRecord) -> bool:
        """Create a record; return False if its request ID already exists."""

    def get(self, request_id: str) -> ApprovalRecord | None:
        """Return the current record for an ID, if present."""

    def transition_pending(
        self,
        request_id: str,
        new_state: ApprovalState,
        transitioned_at: datetime,
        actor_subject: str,
        note: str | None = None,
    ) -> ApprovalRecord | None:
        """Atomically apply a terminal transition, enforcing expiry at commit time."""


@runtime_checkable
class ApprovalAuditSink(Protocol):
    """Record immutable approval workflow events."""

    def record(self, event: AuditEvent) -> None:
        """Persist or retain one audit event."""


class ApprovalError(RuntimeError):
    """Base class for workflow errors."""


class ApprovalNotFoundError(ApprovalError):
    """Raised when an approval request ID is unknown."""


class ApprovalAuthorizationError(ApprovalError):
    """Raised when the trusted principal is not authorized for an action."""


class ApprovalStateError(ApprovalError):
    """Raised when a request cannot make the requested state transition."""


class CommittedAuditFailure(ApprovalError):
    """State was committed, but its audit event could not be recorded.

    This exception explicitly distinguishes an audit failure from a rolled-back
    operation. It does not provide transactional consistency; production systems
    need a durable transactional outbox or equivalent atomic state-and-audit store.
    """

    def __init__(self, operation: str, record: ApprovalRecord) -> None:
        super().__init__(f"{operation} committed, but audit recording failed")
        self.operation = operation
        self.record = record
        self.committed = True


class ApprovalAuditRolledBack(ApprovalError):
    """Approval/audit operation failed inside a transaction that will roll back."""

    def __init__(self, operation: str, record: ApprovalRecord) -> None:
        super().__init__(f"{operation} and its audit event failed; transaction rolled back")
        self.operation = operation
        self.record = record
        self.committed = False


class InMemoryApprovalStore:
    """Thread-safe process-local store intended for tests and local development.

    Its contents disappear when the process exits. It does not provide durable or
    cross-process replay protection and is not a production database replacement.
    """

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._records: dict[str, ApprovalRecord] = {}
        self._lock = threading.RLock()
        self._clock = clock or _utc_now

    def create(self, record: ApprovalRecord) -> bool:
        if not isinstance(record, ApprovalRecord):
            raise ValueError("record must be an ApprovalRecord")
        if record.request_digest != _request_digest(record.request):
            raise ValueError("request digest does not match the bound request")
        with self._lock:
            if record.request.request_id in self._records:
                return False
            self._records[record.request.request_id] = record
            return True

    def get(self, request_id: str) -> ApprovalRecord | None:
        with self._lock:
            return self._records.get(request_id)

    def transition_pending(
        self,
        request_id: str,
        new_state: ApprovalState,
        transitioned_at: datetime,
        actor_subject: str,
        note: str | None = None,
    ) -> ApprovalRecord | None:
        if not isinstance(new_state, ApprovalState) or new_state is ApprovalState.PENDING:
            raise ValueError("transition target must be a terminal ApprovalState")
        if transitioned_at.tzinfo is None or transitioned_at.utcoffset() is None:
            raise ValueError("transitioned_at must be timezone-aware")
        with self._lock:
            current = self._records.get(request_id)
            if current is None or current.state is not ApprovalState.PENDING:
                return None
            # Use the later of the workflow's observation and a fresh clock read
            # while holding the same lock as the pending-state check and update.
            atomic_now = max(
                transitioned_at.astimezone(timezone.utc),
                _as_utc(self._clock(), "store clock value"),
            )
            effective_state = (
                ApprovalState.EXPIRED if atomic_now >= current.expires_at else new_state
            )
            updated = replace(
                current,
                state=effective_state,
                transitioned_at=atomic_now,
                actor_subject=actor_subject,
                note="approval request expired" if effective_state is ApprovalState.EXPIRED else note,
            )
            self._records[request_id] = updated
            return updated


def _utc_now() -> datetime:
    """Return the current aware UTC time."""

    return datetime.now(timezone.utc)


def _as_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _request_digest(request: RefundRequest) -> str:
    """Hash canonical exact request values, preserving the Decimal text form."""

    payload = {
        "request_id": request.request_id,
        "customer_subject": request.customer_subject,
        "order_id": request.order_id,
        "amount": str(request.amount),
        "currency": request.currency,
        "reason": request.reason,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ApprovalWorkflow:
    """Create, decide, cancel, and expire requests without executing refunds."""

    def __init__(
        self,
        store: ApprovalStore,
        authorizer: ApprovalAuthorizer,
        audit_sink: ApprovalAuditSink,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._store = store
        self._authorizer = authorizer
        self._audit_sink = audit_sink
        self._clock = clock

    def create_request(
        self,
        initiator: AuthenticatedPrincipal,
        customer_subject: str,
        order_id: str,
        amount: Decimal,
        currency: str,
        reason: str,
        expires_in: timedelta,
    ) -> ApprovalRecord:
        """Create a request after host authorization of the trusted initiator.

        The workflow cannot authenticate ``initiator``. The host must obtain it
        from trusted middleware, and the injected authorizer must validate that
        provenance and current request-creation permissions.
        """

        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= Decimal("0"):
            raise ValueError("amount must be a finite positive Decimal")
        if expires_in <= timedelta(0):
            raise ValueError("expires_in must be positive")
        if self._authorizer.is_authorized_to_create(
            initiator, customer_subject, order_id, amount, currency, reason
        ) is not True:
            raise ApprovalAuthorizationError("principal is not authorized to create this approval request")
        now = _as_utc(self._clock(), "clock value")

        for _ in range(5):
            request = RefundRequest(
                request_id=f"refund-approval-{uuid.uuid4().hex}",
                customer_subject=customer_subject,
                order_id=order_id,
                amount=amount,
                currency=currency,
                reason=reason,
            )
            record = ApprovalRecord(
                request=request,
                request_digest=_request_digest(request),
                state=ApprovalState.PENDING,
                created_at=now,
                expires_at=now + expires_in,
            )
            if self._store.create(record):
                self._record_audit_safely(record, None, ApprovalState.PENDING, initiator.subject, now)
                return record
        raise ApprovalError("could not generate a unique approval request ID")

    def approve(
        self,
        request_id: str,
        principal: AuthenticatedPrincipal,
        note: str | None = None,
    ) -> ApprovalRecord:
        """Approve one exact request if the trusted principal is authorized."""

        return self._decide(request_id, principal, ApprovalAction.APPROVE, ApprovalState.APPROVED, note)

    def reject(
        self,
        request_id: str,
        principal: AuthenticatedPrincipal,
        note: str | None = None,
    ) -> ApprovalRecord:
        """Reject one exact request if the trusted principal is authorized."""

        return self._decide(request_id, principal, ApprovalAction.REJECT, ApprovalState.REJECTED, note)

    def cancel(
        self,
        request_id: str,
        principal: AuthenticatedPrincipal,
        note: str | None = None,
    ) -> ApprovalRecord:
        """Cancel one pending request if the trusted principal is authorized."""

        return self._decide(request_id, principal, ApprovalAction.CANCEL, ApprovalState.CANCELLED, note)

    def get(self, request_id: str) -> ApprovalRecord:
        """Return a request record or raise when it does not exist."""

        record = self._store.get(request_id)
        if record is None:
            raise ApprovalNotFoundError("approval request was not found")
        return record

    def _decide(
        self,
        request_id: str,
        principal: AuthenticatedPrincipal,
        action: ApprovalAction,
        target: ApprovalState,
        note: str | None,
    ) -> ApprovalRecord:
        record = self._store.get(request_id)
        if record is None:
            raise ApprovalNotFoundError("approval request was not found")
        if self._authorizer.is_authorized(principal, record.request, action) is not True:
            raise ApprovalAuthorizationError("principal is not authorized for this approval action")

        now = _as_utc(self._clock(), "clock value")
        if record.state is not ApprovalState.PENDING:
            raise ApprovalStateError(f"request is terminal: {record.state.value}")

        updated = self._store.transition_pending(
            request_id,
            target,
            now,
            principal.subject,
            note,
        )
        if updated is None:
            raise ApprovalStateError("request is no longer pending; duplicate or replayed transition rejected")
        self._record_audit_safely(
            updated, ApprovalState.PENDING, updated.state, principal.subject, updated.transitioned_at or now
        )
        return updated

    def _record_audit_safely(
        self,
        record: ApprovalRecord,
        previous: ApprovalState | None,
        new: ApprovalState,
        actor_subject: str,
        occurred_at: datetime,
    ) -> None:
        try:
            self._record_audit(record, previous, new, actor_subject, occurred_at)
        except Exception as exc:
            if (
                getattr(self._store, "transaction_active", False) is True
                and getattr(self._audit_sink, "transaction_active", False) is True
            ):
                raise ApprovalAuditRolledBack(
                    operation="request creation" if previous is None else "state transition",
                    record=record,
                ) from exc
            raise CommittedAuditFailure(
                operation="request creation" if previous is None else "state transition",
                record=record,
            ) from exc

    def _record_audit(
        self,
        record: ApprovalRecord,
        previous: ApprovalState | None,
        new: ApprovalState,
        actor_subject: str,
        occurred_at: datetime,
    ) -> None:
        event = AuditEvent(
            event_id=f"approval-event-{uuid.uuid4().hex}",
            event_type="approval_request_created" if previous is None else "approval_state_transition",
            occurred_at=occurred_at,
            actor_subject=actor_subject,
            request_id=record.request.request_id,
            details=(
                ("previous_state", previous.value if previous is not None else "none"),
                ("new_state", new.value),
                ("request_digest", record.request_digest),
            ),
        )
        self._audit_sink.record(event)
