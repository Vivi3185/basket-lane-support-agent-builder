"""Load the synthetic demo's business configuration without adding core coupling."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import tomllib

from basket_lane_builder.policy import PolicyConfiguration


@dataclass(frozen=True)
class DemoConfiguration:
    business_name: str
    support_identity: str
    policy: PolicyConfiguration
    approval_required: bool
    request_expiry_days: int
    confirmation_minutes: int
    order_id_pattern: str
    escalate_on_dependency_failure: bool
    adapter_profiles: tuple[tuple[str, str], ...]
    customer_subject: str
    order_id: str
    order_amount: Decimal
    sample_refund_amount: Decimal
    sample_reason: str


def _section(data: dict[str, object], name: str) -> dict[str, object]:
    value = data.get(name)
    if not isinstance(value, dict):
        raise ValueError(f"configuration section [{name}] is required")
    return value


def _text(section: dict[str, object], key: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"configuration value {key} must be a non-empty string")
    return value.strip()


def _positive_int(section: dict[str, object], key: str) -> int:
    value = section.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"configuration value {key} must be a positive integer")
    return value


def _money(section: dict[str, object], key: str) -> Decimal:
    raw = section.get(key)
    if not isinstance(raw, str):
        raise ValueError(f"configuration value {key} must be a decimal string")
    try:
        result = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"configuration value {key} must be a decimal string") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError(f"configuration value {key} must be finite and positive")
    return result


def load_demo_configuration(path: str | Path) -> DemoConfiguration:
    """Read and validate the demo TOML; all amounts remain exact Decimal values."""

    with Path(path).open("rb") as stream:
        data = tomllib.load(stream)
    business = _section(data, "business")
    policy_data = _section(data, "refund_policy")
    conversation = _section(data, "conversation")
    adapters = _section(data, "adapters")
    demo = _section(data, "synthetic_demo_data")

    currency = _text(policy_data, "currency")
    policy = PolicyConfiguration(
        currency=currency,
        refund_window_days=_positive_int(policy_data, "refund_window_days"),
        maximum_refund_amount=_money(policy_data, "maximum_refund_amount"),
        manager_approval_limit=_money(policy_data, "manager_approval_limit"),
    )
    approval_required = policy_data.get("human_approval_required")
    if approval_required is not True:
        raise ValueError("human_approval_required must be true for this refund workflow")
    order_pattern = _text(conversation, "order_id_pattern")
    try:
        re.compile(order_pattern, re.IGNORECASE)
    except re.error as exc:
        raise ValueError("order_id_pattern is not a valid regular expression") from exc
    if _text(demo, "order_currency") != currency:
        raise ValueError("synthetic order currency must match the configured policy currency")
    order_id = _text(demo, "order_id")
    if re.fullmatch(order_pattern, order_id, re.IGNORECASE) is None:
        raise ValueError("synthetic order_id must match order_id_pattern")
    order_amount = _money(demo, "order_amount")
    sample_refund_amount = _money(demo, "sample_refund_amount")
    if sample_refund_amount > min(order_amount, policy.maximum_refund_amount):
        raise ValueError("sample_refund_amount must not exceed the order or configured maximum")
    escalation = conversation.get("escalate_on_dependency_failure")
    if not isinstance(escalation, bool):
        raise ValueError("escalate_on_dependency_failure must be Boolean")

    profile_names = ("identity", "orders", "delivery", "human_review", "refund_execution")
    profile_pairs: list[tuple[str, str]] = []
    for name in profile_names:
        profile = _text(adapters, name)
        if profile != "test_fake":
            raise ValueError(f"demo adapter {name} must use the explicit test_fake profile")
        profile_pairs.append((name, profile))

    return DemoConfiguration(
        business_name=_text(business, "name"),
        support_identity=_text(business, "support_identity"),
        policy=policy,
        approval_required=approval_required,
        request_expiry_days=_positive_int(policy_data, "request_expiry_days"),
        confirmation_minutes=_positive_int(conversation, "confirmation_minutes"),
        order_id_pattern=order_pattern,
        escalate_on_dependency_failure=escalation,
        adapter_profiles=tuple(profile_pairs),
        customer_subject=_text(demo, "customer_subject"),
        order_id=order_id,
        order_amount=order_amount,
        sample_refund_amount=sample_refund_amount,
        sample_reason=_text(demo, "sample_reason"),
    )
