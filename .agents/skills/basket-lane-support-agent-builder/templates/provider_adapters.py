"""Typed starting shapes for host adapters; methods are deliberately unimplemented.

Copy only the adapters a business needs. Implement authentication and provider
error mapping in the host application. Never put credentials in these classes,
customer messages, returned display text, or LLM prompts.
"""

from basket_lane_builder.approval import ApprovalRecord
from basket_lane_builder.integration_models import ApprovedRefundCommand, OrderSnapshot, RefundExecutionResult
from basket_lane_builder.models import CustomerIdentity, DeliveryStatus
from basket_lane_builder.ports import DeliveryTracker, HumanReviewProvider, OrderRepository, RefundExecutionAdapter


class BusinessOrderRepository(OrderRepository):
    def get_order_snapshot(self, customer: CustomerIdentity, order_id: str) -> OrderSnapshot | None:
        """Read authoritative ownership and order revision from the business system."""
        raise NotImplementedError("bind this method to the host's least-privilege order client")


class BusinessDeliveryTracker(DeliveryTracker):
    def get_delivery(self, customer: CustomerIdentity, order_id: str) -> DeliveryStatus | None:
        """Return validated status only after the caller established order access."""
        raise NotImplementedError("bind this method to the host's shipment system")


class BusinessHumanReviewPublisher(HumanReviewProvider):
    def publish_for_review(self, record: ApprovalRecord) -> None:
        """Deduplicate review publication by the exact approval request ID."""
        raise NotImplementedError("implement durable provider-side deduplication")


class BusinessRefundAdapter(RefundExecutionAdapter):
    def execute(self, command: ApprovedRefundCommand, idempotency_key: str) -> RefundExecutionResult:
        """Atomically enforce same-key/same-payload idempotency and order revision."""
        raise NotImplementedError("only implement after provider sandbox and security review")

    def reconcile(self, command: ApprovedRefundCommand, idempotency_key: str) -> RefundExecutionResult:
        """Query the original operation using exactly the same key and command."""
        raise NotImplementedError("query-only reconciliation; never create a new refund")
