"""Compose the real builder layers with synthetic, test-only adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from basket_lane_builder.approval import ApprovalWorkflow, AuthenticatedPrincipal, InMemoryApprovalStore
from basket_lane_builder.conversation import ConversationController, ConversationSettings
from basket_lane_builder.models import CustomerIdentity, DeliveryStatus, OrderSummary
from basket_lane_builder.orchestration import SupportOrchestrator
from basket_lane_builder.testing.conversation_fakes import FakeConversationStateStore, FakeHumanSupportHandoff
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

from .demo_config import DemoConfiguration, load_demo_configuration


@dataclass
class DemoSystem:
    config: DemoConfiguration
    controller: ConversationController
    customer: CustomerIdentity
    staff_principal: AuthenticatedPrincipal
    approvals: ApprovalWorkflow
    review: FakeHumanReviewProvider
    refund_adapter: FakeRefundExecutionAdapter


def build_demo_system(
    config_path: str | Path | None = None,
    *,
    order_owner_subject: str | None = None,
) -> DemoSystem:
    """Build a complete local graph; every external-facing port is a fake."""

    chosen_path = Path(config_path) if config_path is not None else Path(__file__).with_name("demo_config.toml")
    config = load_demo_configuration(chosen_path)
    now = datetime.now(timezone.utc)
    customer = CustomerIdentity(config.customer_subject)
    customer_principal = AuthenticatedPrincipal(customer.subject, frozenset(), now)
    staff_principal = AuthenticatedPrincipal("demo-staff-001", frozenset(), now)
    order = OrderSummary(
        order_id=config.order_id,
        owner_subject=order_owner_subject or customer.subject,
        status="delivered",
        amount_paid=config.order_amount,
        currency=config.policy.currency,
        delivered_on=now.date(),
    )
    identities = FakeCustomerIdentityProvider(customer, customer_principal)
    orders = FakeOrderLookup([order])
    delivery = FakeDeliveryTracker([DeliveryStatus(order.order_id, "delivered", delivered_on=order.delivered_on)])
    policies = FakePolicyProvider(config.policy)
    audit = FakeAuditSink()
    approvals = ApprovalWorkflow(
        InMemoryApprovalStore(),
        FakeApprovalAuthorizer(
            {
                customer.subject: frozenset({"create"}),
                staff_principal.subject: frozenset({"approve", "reject", "cancel"}),
            }
        ),
        audit,
    )
    review = FakeHumanReviewProvider()
    refunds = FakeRefundExecutionAdapter()
    orchestrator = SupportOrchestrator(
        identities, orders, delivery, policies, approvals, review, refunds, audit
    )
    settings = ConversationSettings(
        currency=config.policy.currency,
        refund_request_expiry=timedelta(days=config.request_expiry_days),
        order_id_pattern=config.order_id_pattern,
        confirmation_lifetime=timedelta(minutes=config.confirmation_minutes),
    )
    controller = ConversationController(
        orchestrator,
        FakeConversationStateStore(),
        FakeHumanSupportHandoff(),
        settings,
    )
    return DemoSystem(config, controller, customer, staff_principal, approvals, review, refunds)
