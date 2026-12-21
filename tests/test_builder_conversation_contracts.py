"""Schema and state-store contract tests for Stage 5."""

import json
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from basket_lane_builder.conversation_models import ConversationIntent, ConversationState
from basket_lane_builder.conversation import ConversationSettings
from basket_lane_builder.conversation_ports import ConversationStateStore, HumanSupportHandoff, LLMProvider, LLMRequest
from basket_lane_builder.conversation_schema import InvalidModelOutput, parse_interpretation
from basket_lane_builder.errors import IntegrationError
from basket_lane_builder.testing.conversation_fakes import (
    FakeConversationStateStore,
    FakeHumanSupportHandoff,
    FakeLLMProvider,
)


def valid_json(**changes) -> str:
    value = {
        "intent": "tracking",
        "order_id_candidates": ["BL-10001"],
        "amount_candidates": [],
        "currency_candidates": [],
        "reason_excerpt": None,
        "needs_clarification": False,
    }
    value.update(changes)
    return json.dumps(value)


def test_schema_parses_exact_allowlisted_output() -> None:
    interpretation = parse_interpretation(valid_json())

    assert interpretation.intent is ConversationIntent.TRACKING
    assert interpretation.order_id_candidates == ("BL-10001",)


@pytest.mark.parametrize(
    "raw",
    [
        valid_json(extra="field"),
        valid_json().replace('"intent": "tracking"', '"intent": "admin"'),
        valid_json().replace('"needs_clarification": false', '"needs_clarification": "false"'),
        '{"intent":"tracking","intent":"refund"}',
        "[]",
        "not JSON",
    ],
)
def test_schema_rejects_invalid_or_adversarial_json(raw: str) -> None:
    with pytest.raises(InvalidModelOutput):
        parse_interpretation(raw)


def test_schema_rejects_oversized_candidate_and_wrong_candidate_types() -> None:
    with pytest.raises(InvalidModelOutput):
        parse_interpretation(valid_json(order_id_candidates=["x" * 129]))
    with pytest.raises(InvalidModelOutput):
        parse_interpretation(valid_json(amount_candidates=[123]))


def test_fake_ports_satisfy_protocols() -> None:
    assert isinstance(FakeLLMProvider("{}"), LLMProvider)
    assert isinstance(FakeConversationStateStore(), ConversationStateStore)
    assert isinstance(FakeHumanSupportHandoff(), HumanSupportHandoff)


def test_state_store_isolates_keys_and_enforces_compare_and_swap() -> None:
    store = FakeConversationStateStore()
    first = ConversationState("session", "customer-a", version=1)
    store.save(first, expected_version=0)
    assert store.load("session", "customer-a") == first
    assert store.load("session", "customer-b") is None

    with pytest.raises(IntegrationError, match="stale"):
        store.save(ConversationState("session", "customer-a", version=2), expected_version=0)


def test_concurrent_stale_state_writes_allow_one_winner() -> None:
    store = FakeConversationStateStore()
    barrier = Barrier(2)
    proposals = [ConversationState("session", "customer", version=1), ConversationState("session", "customer", version=1)]

    def save(proposal: ConversationState) -> bool:
        barrier.wait()
        try:
            store.save(proposal, expected_version=0)
            return True
        except IntegrationError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        winners = list(executor.map(save, proposals))

    assert sum(winners) == 1
    assert store.load("session", "customer").version == 1


def test_llm_request_has_no_identity_fields_or_business_tool_surface() -> None:
    request = LLMRequest("system", '{"untrusted_customer_turns":["hello"]}', "interpretation", "{}")
    provider = FakeLLMProvider("{}")
    provider.complete_json(request)

    assert "customer_subject" not in request.untrusted_user_payload
    assert "email" not in request.untrusted_user_payload
    assert not hasattr(request, "tools")
    assert request.timeout_seconds > 0


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_llm_request_rejects_invalid_timeout(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout_seconds"):
        LLMRequest("system", "{}", "schema", "{}", timeout_seconds=timeout)


def test_conversation_settings_reject_invalid_confirmation_lifetime_and_llm_timeout() -> None:
    with pytest.raises(ValueError, match="confirmation_lifetime"):
        ConversationSettings("INR", timedelta(seconds=10), r"BL-\d+", confirmation_lifetime=timedelta(0))
    with pytest.raises(ValueError, match="llm_timeout_seconds"):
        ConversationSettings("INR", timedelta(seconds=10), r"BL-\d+", llm_timeout_seconds=0)
