"""Strict validation of untrusted JSON returned by an LLM provider."""

from __future__ import annotations

import json

from .conversation_models import ConversationIntent, ModelInterpretation

MAX_MODEL_OUTPUT_CHARACTERS = 4096
MAX_CANDIDATES = 3
MAX_CANDIDATE_LENGTH = 128


class InvalidModelOutput(ValueError):
    """LLM output was malformed, oversized, or outside the supported schema."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidModelOutput("duplicate JSON object key")
        result[key] = value
    return result


def _candidates(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > MAX_CANDIDATES:
        raise InvalidModelOutput(f"{field} must be a short candidate list")
    if any(not isinstance(item, str) or not item.strip() or len(item) > MAX_CANDIDATE_LENGTH for item in value):
        raise InvalidModelOutput(f"{field} contains an invalid candidate")
    return tuple(item.strip() for item in value)


def parse_interpretation(raw: str) -> ModelInterpretation:
    if not isinstance(raw, str) or len(raw) > MAX_MODEL_OUTPUT_CHARACTERS:
        raise InvalidModelOutput("model output is missing or oversized")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, TypeError) as exc:
        raise InvalidModelOutput("model output is not valid JSON") from exc
    if not isinstance(value, dict):
        raise InvalidModelOutput("model output must be a JSON object")
    expected = {
        "intent", "order_id_candidates", "amount_candidates", "currency_candidates",
        "reason_excerpt", "needs_clarification",
    }
    if set(value) != expected:
        raise InvalidModelOutput("model output has missing or extra fields")
    try:
        intent = ConversationIntent(value["intent"])
    except (TypeError, ValueError) as exc:
        raise InvalidModelOutput("intent is not supported") from exc
    reason = value["reason_excerpt"]
    if reason is not None and (not isinstance(reason, str) or len(reason) > 500):
        raise InvalidModelOutput("reason_excerpt is invalid")
    if not isinstance(value["needs_clarification"], bool):
        raise InvalidModelOutput("needs_clarification must be Boolean")
    return ModelInterpretation(
        intent=intent,
        order_id_candidates=_candidates(value["order_id_candidates"], "order_id_candidates"),
        amount_candidates=_candidates(value["amount_candidates"], "amount_candidates"),
        currency_candidates=_candidates(value["currency_candidates"], "currency_candidates"),
        reason_excerpt=reason,
        needs_clarification=value["needs_clarification"],
    )
