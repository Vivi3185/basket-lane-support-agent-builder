"""Secure provider-neutral orchestration over identity, policy, approval, and adapters.

This module contains no LLM, network client, payment implementation, or production
identity provider. All adapter failures fail closed. Refund timeouts and unexpected
execution errors are treated as UNKNOWN because the provider may have acted before
the response was lost. The approval request ID is reused for every execution retry.
"""

from __future__ import annotations

import uuid
import hashlib
import json
import threading
from decimal import Decimal
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Protocol, runtime_checkable

from .approval import (
    ApprovalRecord,
    ApprovalState,
    ApprovalWorkflow,
    AuthenticatedPrincipal,
    CommittedAuditFailure,
    _request_digest,
)
from .errors import (
    AdapterTimeout,
    ApprovalNotExecutable,
    ApprovalPublicationError,
    CustomerOrderAccessError,
    ExecutionAuditFailure,
    IdempotencyConflictError,
    IntegrationError,
)
from .integration_models import (
    ApprovedRefundCommand,
    OrderSnapshot,
    RefundExecutionResult,
    RefundExecutionStatus,
    RefundIntakeResult,
    RefundIntakeStatus,
)
from .models import AuditEvent, CustomerIdentity, DeliveryStatus, OrderSummary
from .policy import PolicyConfiguration
from .ports import (
    AuditSink,
    CustomerIdentityProvider,
    DeliveryTracker,
    HumanReviewProvider,
    OrderRepository,
    PolicyProvider,
    RefundExecutionAdapter,
)
from .refund_policy import evaluate_refund


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _IntakeEntry:
    """Private mutable publication bookkeeping for one deduplication key."""

    request_id: str
    canonical_identity: str
    publication_claimed: bool = False
    published: bool = False
    audit_blocked: bool = False


class InMemoryRefundIntakeStore:
    """Thread-safe, process-local deduplication for equivalent refund intake.

    Entries are retained for the life of this object so terminal approval records
    are reused too. This is not durable or cross-process uniqueness. Production
    needs a durable unique constraint over the canonical intake key and a
    transactional outbox that atomically creates the approval and review event.
    """

    def __init__(self) -> None:
        self._entries: dict[str, _IntakeEntry] = {}
        self._by_request_id: dict[str, _IntakeEntry] = {}
        self._lock = threading.RLock()

    def get_or_create(
        self,
        key: str,
        canonical_identity: str,
        create_record: Callable[[], ApprovalRecord],
    ) -> tuple[str, bool, bool]:
        """Return request ID, whether newly created, and publication claim status."""

        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                if entry.canonical_identity != canonical_identity:
                    raise IntegrationError("refund intake digest collision detected")
                if entry.audit_blocked:
                    raise IntegrationError("approval creation audit requires reconciliation")
                claim = self._claim(entry)
                return entry.request_id, False, claim
            try:
                record = create_record()
            except CommittedAuditFailure as exc:
                entry = _IntakeEntry(exc.record.request.request_id, canonical_identity, audit_blocked=True)
                self._entries[key] = entry
                self._by_request_id[entry.request_id] = entry
                raise
            entry = _IntakeEntry(record.request.request_id, canonical_identity)
            self._entries[key] = entry
            self._by_request_id[entry.request_id] = entry
            claim = self._claim(entry)
            return entry.request_id, True, claim

    @staticmethod
    def _claim(entry: _IntakeEntry) -> bool:
        if entry.published or entry.publication_claimed or entry.audit_blocked:
            return False
        entry.publication_claimed = True
        return True

    def claim_publication(self, request_id: str) -> bool:
        with self._lock:
            entry = self._by_request_id.get(request_id)
            return False if entry is None else self._claim(entry)

    def mark_published(self, request_id: str) -> None:
        with self._lock:
            entry = self._by_request_id.get(request_id)
            if entry is not None:
                entry.published = True
                entry.publication_claimed = False

    def mark_publication_failed(self, request_id: str) -> None:
        with self._lock:
            entry = self._by_request_id.get(request_id)
            if entry is not None:
                entry.publication_claimed = False

    def is_known(self, request_id: str) -> bool:
        with self._lock:
            return request_id in self._by_request_id

    def is_audit_blocked(self, request_id: str) -> bool:
        with self._lock:
            entry = self._by_request_id.get(request_id)
            return entry is not None and entry.audit_blocked


@runtime_checkable
class RefundIntakeStore(Protocol):
    """Process- or database-backed implementation of refund intake deduplication."""

    def get_or_create(
        self,
        key: str,
        canonical_identity: str,
        create_record: Callable[[], ApprovalRecord],
    ) -> tuple[str, bool, bool]: ...

    def claim_publication(self, request_id: str) -> bool: ...

    def mark_published(self, request_id: str) -> None: ...

    def mark_publication_failed(self, request_id: str) -> None: ...

    def is_known(self, request_id: str) -> bool: ...

    def is_audit_blocked(self, request_id: str) -> bool: ...


class SupportOrchestrator:
    """Coordinate safe tracking, refund intake, and separately gated execution.

    The identity provider must read the current customer and principal from the
    host's trusted authenticated request context. This orchestrator does not
    authenticate users and does not accept identity, policy, approval, or tool
    decisions from an LLM.
    """

    def __init__(
        self,
        identities: CustomerIdentityProvider,
        orders: OrderRepository,
        delivery: DeliveryTracker,
        policies: PolicyProvider,
        approvals: ApprovalWorkflow,
        human_review: HumanReviewProvider,
        refunds: RefundExecutionAdapter,
        audit: AuditSink,
        clock: Callable[[], datetime] = _utc_now,
        intakes: RefundIntakeStore | None = None,
    ) -> None:
        self._identities = identities
        self._orders = orders
        self._delivery = delivery
        self._policies = policies
        self._approvals = approvals
        self._human_review = human_review
        self._refunds = refunds
        self._audit = audit
        self._clock = clock
        self._intakes = intakes or InMemoryRefundIntakeStore()
        self._execution_command_lock = threading.RLock()
        self._execution_commands: dict[str, ApprovedRefundCommand] = {}

    def track_order(self, order_id: str) -> DeliveryStatus:
        """Return delivery status only after ownership is checked against trusted identity."""

        customer = self._current_customer()
        snapshot = self._owned_order(customer.subject, customer, order_id)
        try:
            status = self._delivery.get_delivery(customer, order_id)
        except Exception as exc:
            raise IntegrationError("delivery tracking dependency failed") from exc
        if not isinstance(status, DeliveryStatus) or status.order_id != order_id:
            raise IntegrationError("delivery tracking result was unavailable or mismatched")
        return status

    def request_refund_review(
        self,
        order_id: str,
        amount: Decimal,
        currency: str,
        reason: str,
        expires_in: timedelta,
    ) -> RefundIntakeResult:
        """Check deterministic eligibility, then create and publish an approval request."""

        customer = self._current_customer()
        principal = self._current_principal()
        if principal.subject != customer.subject:
            raise CustomerOrderAccessError("trusted customer and initiating principal do not match")
        snapshot = self._owned_order(customer.subject, customer, order_id)
        order = snapshot.order
        policy = self._current_policy()
        evaluation = evaluate_refund(
            customer,
            order,
            policy,
            amount,
            currency,
            self._today(),
        )
        if not evaluation.eligible:
            return RefundIntakeResult(RefundIntakeStatus.INELIGIBLE, evaluation)

        intake_key, canonical_identity = self._intake_identity(
            customer.subject, order.order_id, amount, currency, reason
        )

        def create_record() -> ApprovalRecord:
            try:
                return self._approvals.create_request(
                    initiator=principal,
                    customer_subject=customer.subject,
                    order_id=order.order_id,
                    amount=amount,
                    currency=currency,
                    reason=reason,
                    expires_in=expires_in,
                )
            except CommittedAuditFailure:
                # The intake store records this committed ID and blocks publication
                # so a retry cannot silently create an independent approval.
                raise
            except Exception as exc:
                raise IntegrationError("approval request creation failed") from exc

        request_id, created, should_publish = self._intakes.get_or_create(
            intake_key, canonical_identity, create_record
        )
        try:
            record = self._approvals.get(request_id)
        except Exception as exc:
            raise IntegrationError("authoritative approval request unavailable") from exc
        if self._intakes.is_audit_blocked(request_id):
            raise IntegrationError("approval creation audit requires reconciliation")
        if should_publish:
            if record.state is ApprovalState.PENDING:
                try:
                    self._human_review.publish_for_review(record)
                except Exception as exc:
                    self._intakes.mark_publication_failed(request_id)
                    raise ApprovalPublicationError(request_id) from exc
            self._intakes.mark_published(request_id)
        status = RefundIntakeStatus.PENDING_APPROVAL if created else RefundIntakeStatus.EXISTING_REQUEST
        return RefundIntakeResult(status, evaluation, record)

    def retry_review_publication(self, request_id: str) -> ApprovalRecord:
        """Retry publication of the existing pending request without creating another ID."""

        if not self._intakes.is_known(request_id):
            raise ApprovalNotExecutable("approval request is not known to this intake store")
        if self._intakes.is_audit_blocked(request_id):
            raise IntegrationError("approval creation audit requires reconciliation")
        try:
            record = self._approvals.get(request_id)
        except Exception as exc:
            raise ApprovalNotExecutable("authoritative approval record unavailable") from exc
        if record.state is not ApprovalState.PENDING:
            return record
        if not self._intakes.claim_publication(request_id):
            return record
        try:
            self._human_review.publish_for_review(record)
        except Exception as exc:
            self._intakes.mark_publication_failed(request_id)
            raise ApprovalPublicationError(request_id) from exc
        self._intakes.mark_published(request_id)
        return record

    def execute_approved_refund(self, request_id: str) -> RefundExecutionResult:
        """Revalidate and execute only the exact request approved in Stage 3.

        The refund adapter receives the complete immutable request snapshot and
        request ID as its stable idempotency key. A timeout or adapter exception
        returns UNKNOWN; callers must query/retry using this same request ID.
        """

        command, principal = self._prepare_execution(request_id)
        return self._run_execution(command, principal, reconcile=False)

    def reconcile_refund_execution(self, request_id: str) -> RefundExecutionResult:
        """Query a prior execution using its cached exact command and stable key.

        This path does not re-evaluate current eligibility or create a command from
        current order data. It is query-only and requires the original command to
        remain available in this process; production needs durable execution intent.
        """

        command, principal = self._prepare_reconciliation(request_id)
        return self._run_execution(command, principal, reconcile=True)

    def _prepare_reconciliation(self, request_id: str) -> tuple[ApprovedRefundCommand, AuthenticatedPrincipal]:
        customer = self._current_customer()
        principal = self._current_principal()
        try:
            record = self._approvals.get(request_id)
        except Exception as exc:
            raise ApprovalNotExecutable("authoritative approval record unavailable") from exc
        if not self._is_executable_record(record, request_id):
            raise ApprovalNotExecutable("authoritative approval is not approved for this request")
        if record.request.customer_subject != customer.subject or principal.subject != customer.subject:
            raise CustomerOrderAccessError("trusted identity does not match the approved customer")
        with self._execution_command_lock:
            command = self._execution_commands.get(request_id)
        if command is None:
            raise ApprovalNotExecutable("original execution command is unavailable for reconciliation")
        if command.request != record.request or command.request_digest != record.request_digest:
            raise ApprovalNotExecutable("cached execution command does not match authoritative approval")
        if command.idempotency_key != request_id:
            raise ApprovalNotExecutable("cached execution command has an invalid idempotency key")
        return command, principal

    def _prepare_execution(self, request_id: str) -> tuple[ApprovedRefundCommand, AuthenticatedPrincipal]:
        customer = self._current_customer()
        principal = self._current_principal()
        try:
            record = self._approvals.get(request_id)
        except Exception as exc:
            raise ApprovalNotExecutable("authoritative approval record unavailable") from exc
        if not self._is_executable_record(record, request_id):
            raise ApprovalNotExecutable("authoritative approval is not approved for this request")
        request = record.request
        if request.customer_subject != customer.subject or principal.subject != customer.subject:
            raise CustomerOrderAccessError("trusted identity does not match the approved customer")

        snapshot = self._owned_order(customer.subject, customer, request.order_id)
        order = snapshot.order
        policy = self._current_policy()
        evaluation = evaluate_refund(
            customer,
            order,
            policy,
            request.amount,
            request.currency,
            self._today(),
        )
        if not evaluation.eligible:
            raise ApprovalNotExecutable(f"current refund policy denied execution: {evaluation.reason_code.value}")
        command = ApprovedRefundCommand.from_approval_record(record, snapshot.revision)
        if command.request != request or command.idempotency_key != request_id:
            raise ApprovalNotExecutable("approved command does not match the authoritative request")

        return command, principal

    def _run_execution(
        self,
        command: ApprovedRefundCommand,
        principal: AuthenticatedPrincipal,
        reconcile: bool,
    ) -> RefundExecutionResult:
        command = self._bind_execution_command(command)
        attempt_id = uuid.uuid4().hex
        prefix = "refund_execution_reconciliation" if reconcile else "refund_execution"
        self._write_execution_audit(
            command, f"{prefix}_attempted", principal.subject, "started", attempt_id=attempt_id
        )
        result = self._execute(command, reconcile)
        self._write_execution_audit(
            command,
            f"{prefix}_outcome",
            principal.subject,
            result.status.value,
            attempt_id=attempt_id,
            failure_code=result.failure_code,
            result=result,
        )
        return result

    def _bind_execution_command(self, candidate: ApprovedRefundCommand) -> ApprovedRefundCommand:
        """Keep one exact in-process payload per approval ID across execution retries."""

        with self._execution_command_lock:
            existing = self._execution_commands.get(candidate.idempotency_key)
            if existing is None:
                self._execution_commands[candidate.idempotency_key] = candidate
                return candidate
            if existing.request != candidate.request or existing.request_digest != candidate.request_digest:
                raise ApprovalNotExecutable("approval request binding changed between execution attempts")
            # A refreshed order revision can differ after an unknown/committed
            # attempt. Reconciliation must use the original payload; the adapter
            # checks that revision atomically before any new execution.
            return existing

    def _current_customer(self) -> CustomerIdentity:
        try:
            customer = self._identities.current_customer()
        except Exception as exc:
            raise IntegrationError("trusted customer identity unavailable") from exc
        if not isinstance(customer, CustomerIdentity):
            raise IntegrationError("trusted customer identity unavailable")
        return customer

    def _current_principal(self):
        try:
            principal = self._identities.current_principal()
        except Exception as exc:
            raise IntegrationError("trusted host principal unavailable") from exc
        if not isinstance(principal, AuthenticatedPrincipal):
            raise IntegrationError("trusted host principal unavailable")
        return principal

    def _current_policy(self) -> PolicyConfiguration:
        try:
            policy = self._policies.current_policy()
        except Exception as exc:
            raise IntegrationError("authoritative refund policy unavailable") from exc
        if not isinstance(policy, PolicyConfiguration):
            raise IntegrationError("authoritative refund policy invalid")
        return policy

    def _owned_order(self, subject: str, customer: CustomerIdentity, order_id: str) -> OrderSnapshot:
        try:
            snapshot = self._orders.get_order_snapshot(customer, order_id)
        except Exception as exc:
            raise IntegrationError("order repository dependency failed") from exc
        if (
            not isinstance(snapshot, OrderSnapshot)
            or snapshot.order.order_id != order_id
            or snapshot.order.owner_subject != subject
        ):
            # Do not reveal whether an order exists for another customer.
            raise CustomerOrderAccessError("order unavailable")
        return snapshot

    @staticmethod
    def _canonical_decimal(amount: Decimal) -> tuple[int, tuple[int, ...], int]:
        """Return exact numeric Decimal identity without consulting decimal context."""

        parts = amount.as_tuple()
        digits = list(parts.digits)
        exponent = parts.exponent
        if not any(digits):
            return 0, (0,), 0
        while digits[-1] == 0:
            digits.pop()
            exponent += 1
        return parts.sign, tuple(digits), exponent

    @classmethod
    def _intake_identity(
        cls,
        customer_subject: str,
        order_id: str,
        amount: Decimal,
        currency: str,
        reason: str,
    ) -> tuple[str, str]:
        payload = {
            "customer_subject": customer_subject,
            "order_id": order_id,
            "amount": cls._canonical_decimal(amount),
            "currency": currency,
            "reason": reason,
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), canonical

    def _today(self) -> date:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise IntegrationError("orchestrator clock must return an aware timestamp")
        return now.astimezone(timezone.utc).date()

    @staticmethod
    def _is_executable_record(record: ApprovalRecord, request_id: str) -> bool:
        if not isinstance(record, ApprovalRecord):
            return False
        request = record.request
        if record.state is not ApprovalState.APPROVED or request.request_id != request_id:
            return False
        if (
            record.transitioned_at is None
            or record.transitioned_at < record.created_at
            or record.transitioned_at >= record.expires_at
        ):
            return False
        if record.request_digest != _request_digest(request):
            return False
        return True

    def _execute(self, command: ApprovedRefundCommand, reconcile: bool = False) -> RefundExecutionResult:
        key = command.idempotency_key
        try:
            result = (
                self._refunds.reconcile(command, key)
                if reconcile
                else self._refunds.execute(command, key)
            )
        except IdempotencyConflictError:
            # The provider rejected this payload, but the key may belong to an
            # earlier operation whose outcome is not known to this caller.
            return RefundExecutionResult(RefundExecutionStatus.UNKNOWN, failure_code="idempotency_conflict")
        except AdapterTimeout:
            return RefundExecutionResult(RefundExecutionStatus.UNKNOWN, failure_code="adapter_timeout")
        except Exception:
            # An adapter may have completed the operation before its response failed.
            return RefundExecutionResult(RefundExecutionStatus.UNKNOWN, failure_code="adapter_error")
        if not isinstance(result, RefundExecutionResult):
            return RefundExecutionResult(RefundExecutionStatus.UNKNOWN, failure_code="invalid_adapter_response")
        return result

    def _write_execution_audit(
        self,
        command: ApprovedRefundCommand,
        event_type: str,
        actor_subject: str,
        outcome: str,
        attempt_id: str,
        failure_code: str | None = None,
        result: RefundExecutionResult | None = None,
    ) -> None:
        details = [
            ("request_digest", command.request_digest),
            ("idempotency_key", command.idempotency_key),
            ("attempt_id", attempt_id),
            ("outcome", outcome),
        ]
        if failure_code is not None:
            details.append(("failure_code", failure_code))
        if result is not None and result.provider_reference is not None:
            details.append(("provider_reference", result.provider_reference))
        try:
            event = AuditEvent(
                event_id=f"refund-execution-event-{attempt_id}-{event_type}",
                event_type=event_type,
                occurred_at=self._utc_now(),
                actor_subject=actor_subject,
                request_id=command.request.request_id,
                details=tuple(details),
            )
            self._audit.record(event)
        except Exception as exc:
            raise ExecutionAuditFailure(command, result) from exc

    def _utc_now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise IntegrationError("orchestrator clock must return an aware timestamp")
        return value.astimezone(timezone.utc)
