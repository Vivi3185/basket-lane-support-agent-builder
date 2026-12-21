"""Provider-neutral conversational intelligence interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
import math
from typing import Protocol, runtime_checkable

from .conversation_models import ConversationState
from .integration_models import RefundIntakeResult
from .models import DeliveryStatus


@dataclass(frozen=True)
class LLMRequest:
    system_prompt: str
    untrusted_user_payload: str
    output_schema_name: str
    output_schema_json: str
    max_output_characters: int = 4096
    timeout_seconds: float = 5.0

    def __post_init__(self) -> None:
        if isinstance(self.max_output_characters, bool) or not isinstance(self.max_output_characters, int) or not 1 <= self.max_output_characters <= 4096:
            raise ValueError("max_output_characters must be from 1 through 4096")
        if isinstance(self.timeout_seconds, bool) or not isinstance(self.timeout_seconds, (int, float)) or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")


@runtime_checkable
class LLMProvider(Protocol):
    """Model boundary only; concrete providers must enforce request deadlines."""

    def complete_json(self, request: LLMRequest) -> str:
        """Return raw JSON before request.timeout_seconds or raise on timeout/failure."""


@runtime_checkable
class SensitiveDataFilter(Protocol):
    """Host-controlled filter; None means the text is not safe to send to an LLM."""

    def filter_for_llm(self, text: str) -> str | None:
        """Return minimized safe text or None when safety cannot be established."""


@runtime_checkable
class ConversationStateStore(Protocol):
    """Load and compare-and-swap state scoped by host session and customer."""

    def load(self, session_id: str, customer_subject: str) -> ConversationState | None:
        """Return state only for the exact host session/customer key."""

    def save(self, state: ConversationState, expected_version: int) -> ConversationState:
        """Atomically save when the currently stored version equals expected_version."""


@runtime_checkable
class HumanSupportHandoff(Protocol):
    """Host-owned human-support handoff boundary."""

    def request_handoff(self, session_id: str, customer_subject: str, reason_code: str) -> None:
        """Request human follow-up using minimal identifiers and a safe reason code."""


@runtime_checkable
class ConversationBusinessOperations(Protocol):
    """Narrow Stage 4 surface available to conversation code; execution is absent."""

    def track_order(self, order_id: str) -> DeliveryStatus:
        """Track an order after Stage 4 verifies trusted ownership."""

    def request_refund_review(
        self,
        order_id: str,
        amount: Decimal,
        currency: str,
        reason: str,
        expires_in: timedelta,
    ) -> RefundIntakeResult:
        """Start deterministic policy evaluation and human review only."""
