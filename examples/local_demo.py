"""Run an end-to-end synthetic support conversation with no live integrations."""

from __future__ import annotations

import argparse

from basket_lane_builder.approval import ApprovalState

from .demo_app import build_demo_system


def run_scenario(scenario: str = "pending") -> tuple[str, ...]:
    """Run a deterministic customer conversation and return its displayed transcript."""

    if scenario not in {"pending", "approved", "rejected", "unsupported", "ownership", "ambiguous"}:
        raise ValueError("scenario must be pending, approved, rejected, unsupported, ownership, or ambiguous")
    system = build_demo_system(
        order_owner_subject="someone-else" if scenario == "ownership" else None
    )
    config = system.config
    session = f"demo-session-{scenario}"
    lines = [f"{config.business_name} | {config.support_identity}"]

    def say(message: str) -> None:
        reply = system.controller.handle_turn(session, system.customer, message)
        lines.extend((f"Customer: {message}", f"Support: {reply.text}"))

    say("Hello")
    if scenario == "ambiguous":
        say("Can you help me?")
        return tuple(lines)
    if scenario == "ownership":
        say(f"Track order {config.order_id}")
        lines.append("Demo note: owner mismatch is denied by Stage 4 before delivery details are shown.")
        return tuple(lines)
    say(f"Track order {config.order_id}")
    if scenario == "unsupported":
        say(f"Please refund order {config.order_id} for USD 45 because the item arrived damaged")
        lines.append("Demo note: unsupported currency is clarified; no review request is created.")
        return tuple(lines)

    refund_text = (
        f"Please refund order {config.order_id} for {config.policy.currency} "
        f"{config.sample_refund_amount} because {config.sample_reason}"
    )
    say(refund_text)
    say("yes")
    if not system.review.records:
        lines.append("No approval request was created.")
        return tuple(lines)
    record = system.review.records[0]
    lines.append(f"Review queue: {record.request.request_id} is {record.state.value}.")

    if scenario in {"approved", "rejected"}:
        if scenario == "approved":
            system.approvals.approve(record.request.request_id, system.staff_principal)
            expected_state = ApprovalState.APPROVED
        else:
            system.approvals.reject(record.request.request_id, system.staff_principal)
            expected_state = ApprovalState.REJECTED
        lines.append(f"Demo staff action: {expected_state.value}; no refund execution was called.")
        # Repeat the same immutable request through a fresh conversation so Stage 4
        # returns its authoritative existing approval record to the customer flow.
        followup_session = f"demo-followup-{scenario}"
        system.controller.handle_turn(followup_session, system.customer, refund_text)
        reply = system.controller.handle_turn(followup_session, system.customer, "yes")
        lines.extend(("Customer: Reconfirm the same request", f"Support: {reply.text}"))

    lines.append(f"Fake refund executions: {system.refund_adapter.execution_count}")
    return tuple(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=("pending", "approved", "rejected", "unsupported", "ownership", "ambiguous"),
        default="pending",
        help="synthetic approval or clarification path to demonstrate",
    )
    args = parser.parse_args()
    print("Synthetic local demo. All adapters are test fakes; no payment is processed.\n")
    print("\n".join(run_scenario(args.scenario)))


if __name__ == "__main__":
    main()
