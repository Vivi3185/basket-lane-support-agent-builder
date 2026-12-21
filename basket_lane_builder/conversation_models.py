"""Typed, provider-neutral conversation values for the Stage 5 layer."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import Enum


class ConversationIntent(str, Enum):
    TRACKING = "tracking"
    REFUND = "refund"
    HUMAN = "human"
    GENERAL = "general"
    UNCLEAR = "unclear"


class TurnRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True)
class ConversationTurn:
    role: TurnRole
    text: str

    def __post_init__(self) -> None:
        if not isinstance(self.role, TurnRole):
            raise ValueError("role must be a TurnRole")
        if not isinstance(self.text, str) or not self.text.strip() or len(self.text) > 4000:
            raise ValueError("turn text must contain 1 to 4000 characters")


@dataclass(frozen=True)
class ModelInterpretation:
    """Untrusted, schema-validated model suggestions; never business authority."""

    intent: ConversationIntent
    order_id_candidates: tuple[str, ...] = ()
    amount_candidates: tuple[str, ...] = ()
    currency_candidates: tuple[str, ...] = ()
    reason_excerpt: str | None = None
    needs_clarification: bool = False


@dataclass(frozen=True)
class ConversationState:
    """Minimal session/customer-scoped slots and bounded conversational history."""

    session_id: str
    customer_subject: str
    version: int = 0
    turns: tuple[ConversationTurn, ...] = ()
    active_intent: ConversationIntent = ConversationIntent.UNCLEAR
    order_id: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    reason: str | None = None
    awaiting_reason: bool = False
    confirmation_pending: bool = False
    confirmation_created_at: datetime | None = None
    confirmation_expires_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id must not be empty")
        if not isinstance(self.customer_subject, str) or not self.customer_subject.strip():
            raise ValueError("customer_subject must not be empty")
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 0:
            raise ValueError("version must be a non-negative integer")
        if not isinstance(self.active_intent, ConversationIntent):
            raise ValueError("active_intent must be a ConversationIntent")
        if not isinstance(self.turns, tuple) or any(not isinstance(turn, ConversationTurn) for turn in self.turns):
            raise ValueError("turns must be an immutable tuple of ConversationTurn values")
        if self.order_id is not None and (not isinstance(self.order_id, str) or not self.order_id.strip()):
            raise ValueError("order_id must be a non-empty string when supplied")
        if self.amount is not None and (
            not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= 0
        ):
            raise ValueError("amount must be a finite positive Decimal when supplied")
        if self.currency is not None and (
            not isinstance(self.currency, str) or len(self.currency) != 3 or not self.currency.isalpha()
            or self.currency.upper() != self.currency
        ):
            raise ValueError("currency must be a three-letter code when supplied")
        if self.reason is not None and (not isinstance(self.reason, str) or not self.reason.strip() or len(self.reason) > 2000):
            raise ValueError("reason must contain 1 to 2000 characters when supplied")
        if len(self.turns) > 20:
            raise ValueError("conversation state history must contain at most 20 turns")
        if not isinstance(self.confirmation_pending, bool):
            raise ValueError("confirmation_pending must be Boolean")
        if not isinstance(self.awaiting_reason, bool):
            raise ValueError("awaiting_reason must be Boolean")
        if self.confirmation_pending:
            if self.confirmation_created_at is None or self.confirmation_expires_at is None:
                raise ValueError("pending confirmation requires creation and expiry timestamps")
            for value in (self.confirmation_created_at, self.confirmation_expires_at):
                if value.tzinfo is None or value.utcoffset() is None:
                    raise ValueError("confirmation timestamps must be timezone-aware")
            if self.confirmation_expires_at <= self.confirmation_created_at:
                raise ValueError("confirmation expiry must be after creation")
        elif self.confirmation_created_at is not None or self.confirmation_expires_at is not None:
            raise ValueError("confirmation timestamps require a pending confirmation")

    def next_version(self, **changes: object) -> "ConversationState":
        return replace(self, version=self.version + 1, **changes)


@dataclass(frozen=True)
class ConversationReply:
    text: str
    intent: ConversationIntent
    state: ConversationState
    handed_off: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("reply text must not be empty")
        if not isinstance(self.intent, ConversationIntent):
            raise ValueError("intent must be a ConversationIntent")
        if not isinstance(self.state, ConversationState):
            raise ValueError("state must be a ConversationState")
