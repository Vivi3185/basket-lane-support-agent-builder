"""Release checks for generic config and the synthetic end-to-end demonstration."""

from pathlib import Path

import pytest

from basket_lane_builder.approval import ApprovalState
from examples.demo_app import build_demo_system
from examples.demo_config import load_demo_configuration
from examples.local_demo import run_scenario


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "examples" / "demo_config.toml"


def _start_refund(system):
    session = "release-demo-test"
    config = system.config
    first = system.controller.handle_turn(
        session,
        system.customer,
        f"Please refund order {config.order_id} for {config.policy.currency} "
        f"{config.sample_refund_amount} because {config.sample_reason}",
    )
    assert config.order_id in first.text
    assert str(config.sample_refund_amount) in first.text
    assert config.policy.currency in first.text
    assert config.sample_reason in first.text
    result = system.controller.handle_turn(session, system.customer, "yes")
    return result


def test_synthetic_configuration_uses_validated_exact_policy_values():
    config = load_demo_configuration(CONFIG)

    assert config.business_name == "Northwind Demo Shop"
    assert config.policy.currency == "CAD"
    assert str(config.policy.maximum_refund_amount) == "250.00"
    assert config.approval_required is True
    assert all(profile == "test_fake" for _, profile in config.adapter_profiles)


def test_demo_routes_tracking_and_refund_intake_through_real_controller_and_orchestrator():
    system = build_demo_system(CONFIG)
    tracking = system.controller.handle_turn(
        "track-demo", system.customer, f"Track order {system.config.order_id}"
    )
    assert system.config.order_id in tracking.text
    assert "delivered" in tracking.text

    reply = _start_refund(system)

    assert "sent for human review" in reply.text
    assert len(system.review.records) == 1
    request = system.review.records[0].request
    assert request.order_id == system.config.order_id
    assert request.amount == system.config.sample_refund_amount
    assert request.currency == system.config.policy.currency
    assert request.reason == system.config.sample_reason
    assert system.refund_adapter.execution_count == 0


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("pending", "sent for human review"),
        ("approved", "has been approved"),
        ("rejected", "was not approved"),
        ("unsupported", "Please confirm the amount in CAD"),
        ("ownership", "connect you with support"),
        ("ambiguous", "whether you need order tracking"),
    ],
)
def test_demo_scenarios_cover_pending_approved_rejected_and_unsupported(scenario, expected):
    transcript = "\n".join(run_scenario(scenario))

    assert expected in transcript
    if scenario == "unsupported":
        assert "no review request is created" in transcript
    elif scenario not in {"ownership", "ambiguous"}:
        assert "Fake refund executions: 0" in transcript
    else:
        assert "human review" not in transcript


def test_owner_mismatch_is_denied_before_tracking_details_are_returned():
    system = build_demo_system(CONFIG, order_owner_subject="unrelated-demo-customer")
    reply = system.controller.handle_turn(
        "ownership-check", system.customer, f"Track order {system.config.order_id}"
    )

    assert "delivered" not in reply.text
    assert "support" in reply.text.casefold()
    assert not system.review.records
    assert system.refund_adapter.execution_count == 0


def test_stage_three_staff_action_is_authoritative_and_never_executes_refund():
    system = build_demo_system(CONFIG)
    _start_refund(system)
    record = system.review.records[0]

    changed = system.approvals.reject(record.request.request_id, system.staff_principal)

    assert changed.state is ApprovalState.REJECTED
    assert system.refund_adapter.execution_count == 0


def test_demo_rejects_non_fake_adapter_configuration(tmp_path):
    source = CONFIG.read_text(encoding="utf-8")
    modified = source.replace('orders = "test_fake"', 'orders = "real_provider"')
    path = tmp_path / "unsafe.toml"
    path.write_text(modified, encoding="utf-8")

    with pytest.raises(ValueError, match="test_fake"):
        load_demo_configuration(path)


def test_demo_rejects_inconsistent_approval_and_policy_values(tmp_path):
    source = CONFIG.read_text(encoding="utf-8")
    modified = source.replace('manager_approval_limit = "100.00"', 'manager_approval_limit = "300.00"')
    path = tmp_path / "invalid-policy.toml"
    path.write_text(modified, encoding="utf-8")

    with pytest.raises(ValueError, match="manager_approval_limit"):
        load_demo_configuration(path)


def test_demo_requires_human_approval_and_valid_escalation_setting(tmp_path):
    source = CONFIG.read_text(encoding="utf-8")
    no_approval = tmp_path / "no-approval.toml"
    no_approval.write_text(source.replace("human_approval_required = true", "human_approval_required = false"), encoding="utf-8")
    with pytest.raises(ValueError, match="human_approval_required"):
        load_demo_configuration(no_approval)

    bad_escalation = tmp_path / "bad-escalation.toml"
    bad_escalation.write_text(source.replace("escalate_on_dependency_failure = true", 'escalate_on_dependency_failure = "yes"'), encoding="utf-8")
    with pytest.raises(ValueError, match="escalate_on_dependency_failure"):
        load_demo_configuration(bad_escalation)
