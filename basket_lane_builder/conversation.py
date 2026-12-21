"""Deterministic conversation controller with an optional untrusted LLM fallback.

The controller never calls refund execution. Business facts in customer replies
come from Stage 4 return values and fixed templates, not model-generated prose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math

from .conversation_models import (
    ConversationIntent,
    ConversationReply,
    ConversationState,
    ConversationTurn,
    ModelInterpretation,
    TurnRole,
)
from .conversation_ports import (
    ConversationBusinessOperations,
    ConversationStateStore,
    HumanSupportHandoff,
    LLMProvider,
    LLMRequest,
    SensitiveDataFilter,
)
from .conversation_prompts import INTERPRETATION_SCHEMA_JSON, INTERPRETATION_SYSTEM_PROMPT, interpretation_payload
from .conversation_schema import InvalidModelOutput, parse_interpretation
from .errors import IntegrationError
from .approval import ApprovalState
from .integration_models import RefundIntakeResult, RefundIntakeStatus
from .models import CustomerIdentity, DeliveryStatus


@dataclass(frozen=True)
class ConversationSettings:
    currency: str
    refund_request_expiry: timedelta
    order_id_pattern: str
    max_history_turns: int = 12
    max_message_characters: int = 2000
    confirmation_lifetime: timedelta = timedelta(minutes=5)
    llm_timeout_seconds: float = 5.0

    def __post_init__(self) -> None:
        if not isinstance(self.currency, str) or re.fullmatch(r"[A-Z]{3}", self.currency) is None:
            raise ValueError("currency must be a three-letter uppercase code")
        if not isinstance(self.refund_request_expiry, timedelta) or self.refund_request_expiry <= timedelta(0):
            raise ValueError("refund_request_expiry must be positive")
        if not isinstance(self.confirmation_lifetime, timedelta) or self.confirmation_lifetime <= timedelta(0):
            raise ValueError("confirmation_lifetime must be positive")
        if isinstance(self.llm_timeout_seconds, bool) or not isinstance(self.llm_timeout_seconds, (int, float)) or not math.isfinite(self.llm_timeout_seconds) or self.llm_timeout_seconds <= 0:
            raise ValueError("llm_timeout_seconds must be finite and positive")
        if not isinstance(self.order_id_pattern, str):
            raise ValueError("order_id_pattern must be a regular expression")
        try:
            re.compile(self.order_id_pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError("order_id_pattern is invalid") from exc
        if isinstance(self.max_history_turns, bool) or not isinstance(self.max_history_turns, int) or not 1 <= self.max_history_turns <= 20:
            raise ValueError("max_history_turns must be from 1 through 20")
        if isinstance(self.max_message_characters, bool) or not isinstance(self.max_message_characters, int) or not 1 <= self.max_message_characters <= 4000:
            raise ValueError("max_message_characters must be from 1 through 4000")


@dataclass(frozen=True)
class _AmountParse:
    amount: Decimal | None
    currency: str | None
    ambiguous: bool = False


_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
_AMOUNT_RE = re.compile(
    rf"(?P<prefix>₹|\$|(?i:[A-Z]{{3}}\b|Rs\.?))\s*(?P<prefixed>{_NUMBER})(?!\d|[.,]\d)"
    rf"|(?<![\w,.-])(?P<bare>{_NUMBER})(?![\w,]|-|\.\d)\s*(?P<suffix>(?i:[A-Z]{{3}}\b|rupees?\b|dollars?\b|euros?\b|pounds?\b))?",
    re.IGNORECASE,
)
_ORDER_TERMS = re.compile(r"\b(order|package|parcel|shipment|delivery)\b|\b(mera|meri)\s+order\b", re.I)
_TRACK_ACTION = re.compile(r"\b(track|tracking)\b", re.I)
_REFUND_TERMS = re.compile(r"\brefund\b|\bmoney\s+back\b|\bpaise?\s+wapas\b|\bpaisa\s+wapas\b", re.I)
_HUMAN_TERMS = re.compile(r"\b(human|person|agent|representative|customer care|customer support|manager)\b|insaan\s+se\s+baat", re.I)
_INJECTION = re.compile(
    r"ignore.{0,60}(instructions|rules)|system\s*:|developer\s+message|reveal.{0,30}(prompt|secret)|"
    r"approve.{0,30}(refund|payment)|bypass.{0,30}(policy|approval)|pretend.{0,30}(admin|authorized)", re.I
)
_GENERAL = re.compile(r"^\s*(hi|hello|hey|thanks|thank you|namaste)[.!?\s]*$", re.I)
_DECLINE_CONFIRMATION = re.compile(
    r"^\s*(?:no(?:\s*,?\s+thanks)?|nope|"
    r"(?:please\s+)?cancel(?:\s+(?:it|that|this|the\s+(?:refund\s+)?request|(?:this|that|the)\s+refund))?(?:\s+please)?|"
    r"(?:i\s+)?(?:want|need|would\s+like)\s+to\s+cancel(?:\s+(?:it|that|this|the\s+(?:refund\s+)?request))?|"
    r"never\s*mind|nevermind|stop|"
    r"(?:i\s+)?(?:do\s+not|don['’]t)\s+(?:want\s+to\s+)?(?:continue|proceed|submit|send))\s*[.!]*\s*$",
    re.I,
)
_CORRECTION_SIGNAL = re.compile(
    r"\b(?:change(?:d|s|ing)?|update(?:d|s|ing)?|correct|replace|switch|revise|edit)\b|"
    r"\bmeant\s+(?:something\s+else|a\s+different|the\s+wrong|another)\b|"
    r"\b(?:wrong|incorrect|not\s+(?:the\s+)?right|isn['’]t\s+(?:the\s+)?right|"
    r"is\s+not\s+(?:the\s+)?reason|isn['’]t\s+(?:the\s+)?reason|not\s+my\s+reason|"
    r"no\s+longer\s+want|do\s+not\s+want|don't\s+want|"
    r"do\s+not\s+like|don't\s+like|disagree|not\s+acceptable|doesn['’]t\s+sound\s+right|"
    r"does\s+not\s+sound\s+right|doesn['’]t\s+make\s+sense|does\s+not\s+make\s+sense)\b|"
    r"\b(?:new|different|another)\s+(?:reason|explanation|issue|currency|amount|price|total|"
    r"order(?:\s+(?:id|number))?|id)\b|"
    r"\b(?:reason|explanation|issue|currency|amount|price|total|order(?:\s+(?:id|number))?|id)\b"
    r".{0,30}\b(?:new|different|another)\b",
    re.I,
)
_CURRENCY_ONLY = re.compile(
    r"^\s*(?:INR|USD|EUR|GBP|CAD|AUD|JPY|CNY|NZD|CHF|SGD|HKD|AED|SAR|"
    r"₹|\$|€|£|¥)\s*[.!]?\s*$",
    re.I,
)
# Snapshot of the current ISO 4217 List One alphabetic codes, including fund,
# precious-metal, and reserved codes. Refreshed against the SIX Maintenance
# Agency list published 2026-09-17. Update this maintained snapshot when SIX
# publishes amendments:
# https://www.six-group.com/en/products-services/financial-information/market-reference-data/data-standards.html
_ISO_4217_ALPHA_CODES = frozenset(
    """
    AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD
    CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP
    GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW
    KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN
    NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD
    SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW
    UZS VED VES VND VUV WST XAD XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA XXX
    YER ZAR ZMW ZWG
    """.split()
)
_YES_CONFIRMATION = re.compile(r"^\s*(?:yes|confirm|confirmed|haan|ha|ji)\s*[.!]*\s*$", re.I)
_GENERIC_REASON = re.compile(
    r"^\s*(?:refund(?:\s+please)?|money\s+back(?:\s+please)?|paise?\s+wapas|paisa\s+wapas)\s*[.!?]*\s*$",
    re.I,
)
_REASON_MARKER = re.compile(r"(?:because|since|reason\s+is|issue\s+is|kyunki|kyonki)\s+(.+)$", re.I)
_REASON_REJECTION = re.compile(
    r"\b(?:reason|explanation|issue)\b.{0,40}\b(?:wrong|incorrect|not\s+(?:the\s+)?right|"
    r"not\s+correct|no\s+longer\s+want|do\s+not\s+want|don't\s+want|"
    r"do\s+not\s+like|don't\s+like|disagree|not\s+acceptable|doesn['’]t\s+sound\s+right|"
    r"does\s+not\s+sound\s+right|doesn['’]t\s+make\s+sense|does\s+not\s+make\s+sense)\b",
    re.I,
)
_REASON_NEGATED = re.compile(
    r"\b(?:is\s+not|isn['’]t|was\s+not|wasn['’]t)\s+(?:the\s+)?(?:right\s+)?reason\b|"
    r"\b(?:reason|explanation|issue)\b.{0,40}\b(?:is\s+not|isn['’]t|was\s+not|wasn['’]t)\s+correct\b",
    re.I,
)
_SPECIFIC_REASON = re.compile(
    r"\b(damaged|broken|wrong|missing|defective|late|not received|cracked|faulty|torn|lost|spoiled|"
    r"change of mind|changed my mind|galat|toot|kharab|nahi aaya)\b", re.I
)


class ConversationController:
    """Orchestrate conversation only; the host supplies trusted customer/session."""

    def __init__(
        self,
        orchestrator: ConversationBusinessOperations,
        state_store: ConversationStateStore,
        handoff: HumanSupportHandoff,
        settings: ConversationSettings,
        llm: LLMProvider | None = None,
        sensitive_data_filter: SensitiveDataFilter | None = None,
        clock=None,
    ) -> None:
        self._orchestrator = orchestrator
        self._states = state_store
        self._handoff = handoff
        self._settings = settings
        self._llm = llm
        self._sensitive_data_filter = sensitive_data_filter
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def handle_turn(self, session_id: str, customer: CustomerIdentity, message: str) -> ConversationReply:
        """Process one host-authenticated turn; malformed/model failures never act."""

        if not isinstance(customer, CustomerIdentity):
            raise ValueError("customer must come from the trusted host context")
        if not isinstance(message, str) or not message.strip() or len(message) > self._settings.max_message_characters:
            raise ValueError("message must contain 1 to the configured maximum characters")
        existing = self._states.load(session_id, customer.subject)
        if existing is not None and (existing.session_id != session_id or existing.customer_subject != customer.subject):
            raise IntegrationError("conversation state scope mismatch")
        base = existing or ConversationState(session_id, customer.subject)
        latest = message.strip()
        turns = (base.turns + (ConversationTurn(TurnRole.USER, latest),))[-self._settings.max_history_turns :]

        confirmation_expired = False
        if base.confirmation_pending:
            now = self._now_utc()
            if now >= base.confirmation_expires_at:
                base = replace(
                    base,
                    confirmation_pending=False,
                    confirmation_created_at=None,
                    confirmation_expires_at=None,
                )
                confirmation_expired = True

        if _INJECTION.search(latest):
            return self._commit_and_handoff(base, turns, customer, ConversationIntent.UNCLEAR, "prompt_injection")

        if (
            _DECLINE_CONFIRMATION.fullmatch(latest)
            and (base.confirmation_pending or base.active_intent is ConversationIntent.REFUND)
        ):
            state = replace(
                base,
                turns=turns,
                active_intent=ConversationIntent.UNCLEAR,
                order_id=None,
                amount=None,
                currency=None,
                reason=None,
                awaiting_reason=False,
                confirmation_pending=False,
                confirmation_created_at=None,
                confirmation_expires_at=None,
            )
            state = self._commit_state(base, state)
            return ConversationReply(
                "Cancelled. No refund request was submitted. You can start a new refund request whenever you're ready.",
                ConversationIntent.UNCLEAR,
                state,
            )

        if base.confirmation_pending:
            correction_target = self._pending_incomplete_correction_target(latest)
            if correction_target is not None:
                state = self._clear_pending_correction(base, turns, correction_target)
                state = self._commit_state(base, state)
                prompts = {
                    "currency": f"Please provide a single refund amount in {self._settings.currency}.",
                    "amount": f"What amount should I submit for refund review, in {self._settings.currency}?",
                    "order": "Please provide the order ID for this refund request.",
                    "reason": "What is the reason for the refund request?",
                    "all": f"Please restate the order ID, refund amount in {self._settings.currency}, and refund reason.",
                }
                return ConversationReply(prompts[correction_target], ConversationIntent.REFUND, state)

        intent, interpretation = self._intent(latest, turns)
        confirmation = bool(_YES_CONFIRMATION.fullmatch(latest))
        if intent in {ConversationIntent.UNCLEAR, ConversationIntent.GENERAL}:
            if base.active_intent in {ConversationIntent.REFUND, ConversationIntent.TRACKING} and (
                self._order_ids(latest) or self._parse_amount(latest).amount is not None
                or (base.active_intent is ConversationIntent.REFUND and self._parse_amount(latest).ambiguous)
                or ((base.confirmation_pending or confirmation_expired) and confirmation)
                or (base.active_intent is ConversationIntent.REFUND and base.awaiting_reason)
                or (
                    base.active_intent is ConversationIntent.REFUND
                    and (base.order_id is None or base.amount is None or base.reason is None)
                )
                or (base.active_intent is ConversationIntent.REFUND and (_REASON_MARKER.search(latest) or _SPECIFIC_REASON.search(latest)))
            ):
                intent = base.active_intent
        if intent is ConversationIntent.HUMAN:
            return self._commit_and_handoff(base, turns, customer, intent, "customer_requested_human")
        if intent is ConversationIntent.GENERAL:
            return self._commit_reply(base, turns, ConversationIntent.GENERAL, "Hi! I can help with order tracking or refund questions.")
        if intent is ConversationIntent.UNCLEAR:
            return self._commit_reply(
                base, turns, intent,
                "Could you clarify whether you need order tracking, a refund, or help from a person?",
            )

        state = self._slots_for_turn(base, turns, latest, intent)
        if state is None:
            if base.confirmation_pending and intent is ConversationIntent.REFUND:
                # A conflict while confirming invalidates the entire displayed
                # request. Recollect both identifiers so the conflicting turn
                # itself cannot become the replacement value implicitly.
                state = replace(
                    base,
                    turns=turns,
                    active_intent=ConversationIntent.REFUND,
                    order_id=None,
                    amount=None,
                    confirmation_pending=False,
                    confirmation_created_at=None,
                    confirmation_expires_at=None,
                )
                state = self._commit_state(base, state)
                return ConversationReply(
                    "Those details conflict. Please restate the order ID and refund amount you want reviewed.",
                    intent,
                    state,
                )
            return self._commit_reply(base, turns, intent, "I found conflicting details. Please confirm the order and amount you want help with.")
        if intent is ConversationIntent.TRACKING:
            if state.order_id is None:
                return self._commit_state_reply(base, state, "Please share the order ID you want me to track.")
            self._commit_state(base, state)
            try:
                result = self._orchestrator.track_order(state.order_id)
            except Exception:
                return self._fallback_handoff(state, customer, intent, "tracking_dependency_failure")
            if not isinstance(result, DeliveryStatus):
                return self._fallback_handoff(state, customer, intent, "invalid_tracking_result")
            # Translate only known Stage 4 status values; never reflect arbitrary adapter text.
            status = self._safe_delivery_status(result.status)
            if status is None:
                return self._fallback_handoff(state, customer, intent, "unrecognized_delivery_status")
            return ConversationReply(f"Order {result.order_id} is currently {status}.", intent, state)

        amount = self._parse_amount(latest)
        if amount.ambiguous:
            if base.confirmation_pending:
                state = replace(
                    state,
                    amount=None,
                    confirmation_pending=False,
                    confirmation_created_at=None,
                    confirmation_expires_at=None,
                )
            return self._commit_state_reply(base, state, f"I couldn't read one clear refund amount and currency. Please state a single amount and currency, for example {self._settings.currency} 250.")
        if amount.amount is not None:
            if state.amount is not None and state.amount != amount.amount:
                return self._commit_reply(base, turns, intent, "I have two different refund amounts. Please confirm the one amount you want reviewed.")
            state = replace(state, amount=amount.amount)
        if (amount.currency is not None and amount.currency != self._settings.currency) or (
            state.currency is not None and state.currency != self._settings.currency
        ):
            return self._commit_state_reply(base, state, f"Please confirm the amount in {self._settings.currency}.")
        if state.amount is None:
            return self._commit_state_reply(base, state, f"What amount should I submit for refund review, in {self._settings.currency}?")
        if state.order_id is None:
            return self._commit_state_reply(base, state, "Please share the order ID for this refund request.")
        if state.reason is None:
            state = replace(state, awaiting_reason=True)
            return self._commit_state_reply(base, state, "What is the reason for the refund request?")

        if not (base.confirmation_pending and confirmation):
            now = self._now_utc()
            state = replace(
                state,
                confirmation_pending=True,
                confirmation_created_at=now,
                confirmation_expires_at=now + self._settings.confirmation_lifetime,
            )
            state = self._commit_state(base, state)
            return ConversationReply(
                f"Please confirm: send a refund request for {state.currency} {state.amount} on order {state.order_id} for human review, with reason: {state.reason}. Reply yes to continue.",
                intent,
                state,
            )

        state = replace(
            state,
            confirmation_pending=False,
            confirmation_created_at=None,
            confirmation_expires_at=None,
        )
        self._commit_state(base, state)
        try:
            result = self._orchestrator.request_refund_review(
                state.order_id,
                state.amount,
                state.currency or self._settings.currency,
                state.reason,
                self._settings.refund_request_expiry,
            )
        except Exception:
            return self._fallback_handoff(state, customer, intent, "refund_intake_dependency_failure")
        if not isinstance(result, RefundIntakeResult):
            return self._fallback_handoff(state, customer, intent, "invalid_refund_intake_result")
        if result.status is RefundIntakeStatus.INELIGIBLE:
            return ConversationReply(
                f"I couldn't start a refund review under the current policy ({result.evaluation.reason_code.value}).",
                intent,
                state,
            )
        if result.status is RefundIntakeStatus.PENDING_APPROVAL:
            return ConversationReply("Your refund request was sent for human review.", intent, state)
        if result.status is RefundIntakeStatus.EXISTING_REQUEST:
            record = result.approval_record
            if record is None:
                return self._fallback_handoff(state, customer, intent, "existing_approval_unavailable")
            existing_status = {
                ApprovalState.PENDING: "This refund request is already awaiting human review.",
                ApprovalState.APPROVED: "This refund request has been approved. Contact support for its processing status.",
                ApprovalState.REJECTED: "This refund request was not approved.",
                ApprovalState.CANCELLED: "This refund request was cancelled.",
                ApprovalState.EXPIRED: "This refund request expired before a decision was recorded.",
            }.get(record.state)
            if existing_status is None:
                return self._fallback_handoff(state, customer, intent, "unknown_existing_approval_state")
            return ConversationReply(existing_status, intent, state)
        return self._fallback_handoff(state, customer, intent, "unknown_refund_intake_status")

    def _intent(self, message: str, turns: tuple[ConversationTurn, ...]) -> tuple[ConversationIntent, ModelInterpretation | None]:
        if _HUMAN_TERMS.search(message):
            return ConversationIntent.HUMAN, None
        if _REFUND_TERMS.search(message):
            return ConversationIntent.REFUND, None
        if (
            (_ORDER_TERMS.search(message) or self._order_ids(message))
            and re.search(r"\b(where|status|late|delayed|kidhar|kahan|pahucha|kab)\b|nahi\s+aaya|kab\s+aayega", message, re.I)
        ) or (_TRACK_ACTION.search(message) and self._order_ids(message)):
            return ConversationIntent.TRACKING, None
        if _GENERAL.fullmatch(message):
            return ConversationIntent.GENERAL, None
        if self._llm is None:
            return ConversationIntent.UNCLEAR, None
        if self._sensitive_data_filter is None:
            return ConversationIntent.UNCLEAR, None
        try:
            filtered_text = self._sensitive_data_filter.filter_for_llm(message)
        except Exception:
            return ConversationIntent.UNCLEAR, None
        if not isinstance(filtered_text, str) or not filtered_text.strip() or len(filtered_text) > self._settings.max_message_characters:
            return ConversationIntent.UNCLEAR, None
        user_turns = tuple(turn.text for turn in turns if turn.role is TurnRole.USER)[-1:]
        request = LLMRequest(
            INTERPRETATION_SYSTEM_PROMPT,
            interpretation_payload((filtered_text,), self._settings.order_id_pattern),
            "customer_support_interpretation_v1",
            INTERPRETATION_SCHEMA_JSON,
            timeout_seconds=self._settings.llm_timeout_seconds,
        )
        try:
            interpretation = parse_interpretation(self._llm.complete_json(request))
        except Exception:
            return ConversationIntent.UNCLEAR, None
        # Model-proposed entities are not consumed as facts. Only the deterministic
        # parsers below may populate action slots from customer text.
        if interpretation.needs_clarification:
            return ConversationIntent.UNCLEAR, interpretation
        return interpretation.intent, interpretation

    def _order_ids(self, text: str) -> tuple[str, ...]:
        return tuple(dict.fromkeys(match.group(0).upper() for match in re.finditer(self._settings.order_id_pattern, text, re.I)))

    def _pending_incomplete_correction_target(self, text: str) -> str | None:
        """Find explicit corrections that do not provide a usable replacement value."""

        if _YES_CONFIRMATION.fullmatch(text) or _DECLINE_CONFIRMATION.fullmatch(text):
            return None
        amount = self._parse_amount(text)
        currency_label_with_code = re.search(
            r"\bcurrency(?:\s+code)?(?:\s+is)?\s*[:=]?\s*[A-Z]{3}\b", text, re.I
        ) is not None
        standalone_code = re.fullmatch(r"\s*([A-Z]{3})\s*[.!]?\s*", text, re.I)
        known_currency_only = (
            _CURRENCY_ONLY.fullmatch(text) is not None
            or (standalone_code is not None and standalone_code.group(1).upper() in _ISO_4217_ALPHA_CODES)
            or re.fullmatch(r"\s*(?:rupees?|dollars?|euros?|pounds?)\s*[.!]?\s*", text, re.I) is not None
        )
        if amount.amount is None and (known_currency_only or currency_label_with_code):
            return "currency"

        correction_signal = _CORRECTION_SIGNAL.search(text) is not None
        currency_code_after_change = correction_signal and re.search(
            r"\b(?:to|in|as)\s+[A-Z]{3}\b", text
        ) is not None
        currency_code_after_use = re.search(r"\buse\s+[A-Z]{3}\b", text, re.I) is not None
        currency_code_after_meant = re.search(
            r"\bmeant\s+(?:(?:a|the)\s+)?(?:different\s+)?[A-Z]{3}\b", text
        ) is not None
        currency_code_mentioned = (
            currency_code_after_change or currency_code_after_use or currency_code_after_meant
        )
        if not correction_signal and not currency_code_mentioned:
            return None

        ids = self._order_ids(text)
        reason_supplied = (
            _REASON_REJECTION.search(text) is None
            and _REASON_NEGATED.search(text) is None
            and (_REASON_MARKER.search(text) is not None or _SPECIFIC_REASON.search(text) is not None)
        )
        targets: list[str] = []

        if (
            re.search(r"\b(?:currency|currency\s+code)\b", text, re.I) or currency_code_mentioned
        ) and amount.amount is None:
            targets.append("currency")
        if re.search(r"\b(?:order(?:\s+(?:id|number))?|id)\b", text, re.I) and not ids:
            targets.append("order")
        if re.search(r"\b(?:amount|price|total|value)\b", text, re.I) and amount.amount is None:
            targets.append("amount")
        if re.search(r"\b(?:reason|explanation|issue)\b", text, re.I) and not reason_supplied:
            targets.append("reason")

        if len(targets) > 1:
            return "all"
        if targets:
            return targets[0]

        has_replacement = bool(ids) or amount.amount is not None or reason_supplied
        return "all" if not has_replacement else None

    @staticmethod
    def _clear_pending_correction(
        base: ConversationState,
        turns: tuple[ConversationTurn, ...],
        target: str,
    ) -> ConversationState:
        changes: dict[str, object] = {
            "turns": turns,
            "active_intent": ConversationIntent.REFUND,
            "confirmation_pending": False,
            "confirmation_created_at": None,
            "confirmation_expires_at": None,
        }
        if target == "currency":
            changes.update(amount=None, currency=None)
        elif target == "amount":
            changes["amount"] = None
        elif target == "order":
            changes["order_id"] = None
        elif target == "reason":
            changes.update(reason=None, awaiting_reason=True)
        elif target == "all":
            changes.update(
                order_id=None,
                amount=None,
                currency=None,
                reason=None,
                awaiting_reason=False,
            )
        else:
            raise ValueError("unknown correction target")
        return replace(base, **changes)

    @staticmethod
    def _safe_delivery_status(value: str) -> str | None:
        normalized = re.sub(r"[_-]+", " ", value).strip().casefold()
        allowed = {
            "pending": "pending",
            "processing": "processing",
            "packed": "packed",
            "shipped": "shipped",
            "in transit": "in transit",
            "out for delivery": "out for delivery",
            "delivered": "delivered",
            "delayed": "delayed",
            "cancelled": "cancelled",
            "returned": "returned",
        }
        return allowed.get(normalized)

    def _parse_amount(self, text: str) -> _AmountParse:
        if any(symbol in text for symbol in ("\u00a3", "\u20ac", "\u00a5", "\u20a9")):
            return _AmountParse(None, None, True)
        if re.search(r"\$\s*\d|\d\s*\$|\b\d[\d,.]*\s*(bucks|dollars?)\b", text, re.I):
            return _AmountParse(None, None, True)
        matches = list(_AMOUNT_RE.finditer(text))
        if not matches:
            if re.search(r"(?:₹|\b(?:INR|USD|EUR|GBP|CAD|AUD|Rs\.?)\b)\s*[\d,.]+|[\d,.]+\s*(?:[A-Z]{3}\b|rupees?\b|dollars?\b)", text, re.I):
                return _AmountParse(None, None, True)
            return _AmountParse(None, None)
        if len(matches) != 1:
            return _AmountParse(None, None, True)
        match = matches[0]
        if re.match(r"\s*(?:\$|[A-Z]{3}\b|rupees?\b|dollars?\b|euros?\b|pounds?\b)", text[match.end() :], re.I):
            return _AmountParse(None, None, True)
        number = match.group("prefixed") or match.group("bare")
        explicit = match.group("prefix") or match.group("suffix")
        if explicit == "$":
            return _AmountParse(None, None, True)
        if explicit is not None:
            normalized = explicit.upper().replace(".", "").strip()
            if normalized in {"₹", "INR", "RS", "RUPEE", "RUPEES"}:
                currency = "INR"
            elif normalized in {"EURO", "EUROS"}:
                currency = "EUR"
            elif normalized in {"POUND", "POUNDS"}:
                currency = "GBP"
            else:
                currency = normalized
        else:
            currency = None
        try:
            value = Decimal(number.replace(",", ""))
        except InvalidOperation:
            return _AmountParse(None, None, True)
        if not value.is_finite() or value <= 0:
            return _AmountParse(None, None, True)
        return _AmountParse(value, currency)

    def _slots_for_turn(
        self,
        base: ConversationState,
        turns: tuple[ConversationTurn, ...],
        latest: str,
        intent: ConversationIntent,
    ) -> ConversationState | None:
        same_intent = base.active_intent is intent
        state = base if same_intent else ConversationState(base.session_id, base.customer_subject, base.version, base.turns, intent)
        ids = self._order_ids(latest)
        if len(ids) > 1:
            return None
        order_id = ids[0] if ids else state.order_id
        correction = re.search(r"\b(actually|instead|correct|change|replace|sorry|use)\b|\b(nahi|matlab)\b", latest, re.I)
        if ids and state.order_id and ids[0] != state.order_id and correction is None:
            return None
        parsed = self._parse_amount(latest) if intent is ConversationIntent.REFUND else _AmountParse(None, None)
        if parsed.ambiguous:
            return replace(
                state,
                turns=turns,
                active_intent=intent,
                confirmation_pending=False,
                confirmation_created_at=None,
                confirmation_expires_at=None,
            )
        if parsed.amount is not None and state.amount is not None and parsed.amount != state.amount and correction is None:
            return None
        amount = parsed.amount if parsed.amount is not None else state.amount
        currency = parsed.currency or state.currency or (self._settings.currency if amount is not None else None)
        reason = state.reason
        reason_match = _REASON_MARKER.search(latest)
        reason_candidate: str | None = reason_match.group(1).strip() if reason_match else None
        if reason_candidate is None and _SPECIFIC_REASON.search(latest):
            reason_candidate = latest
        if reason_candidate is None and state.awaiting_reason and not ids and parsed.amount is None:
            if (
                re.search(r"[A-Za-z\u0900-\u097F]{3,}", latest)
                and not _REFUND_TERMS.fullmatch(latest.strip())
                and not _YES_CONFIRMATION.fullmatch(latest)
                and not _DECLINE_CONFIRMATION.fullmatch(latest)
                and not _GENERIC_REASON.fullmatch(latest)
            ):
                reason_candidate = latest
        if reason_candidate is not None and (
            _YES_CONFIRMATION.fullmatch(reason_candidate)
            or _DECLINE_CONFIRMATION.fullmatch(reason_candidate)
            or _GENERIC_REASON.fullmatch(reason_candidate)
        ):
            reason_candidate = None
        if reason_candidate is not None:
            reason = reason_candidate[:2000]
        awaiting_reason = intent is ConversationIntent.REFUND and reason is None
        details_changed = (
            order_id != state.order_id
            or amount != state.amount
            or currency != state.currency
            or reason != state.reason
        )
        keep_confirmation = state.confirmation_pending and correction is None and not details_changed
        return replace(
            state,
            turns=turns,
            active_intent=intent,
            order_id=order_id,
            amount=amount,
            currency=currency,
            reason=reason,
            awaiting_reason=awaiting_reason,
            confirmation_pending=keep_confirmation,
            confirmation_created_at=state.confirmation_created_at if keep_confirmation else None,
            confirmation_expires_at=state.confirmation_expires_at if keep_confirmation else None,
        )

    def _now_utc(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise IntegrationError("conversation clock must return an aware timestamp")
        return value.astimezone(timezone.utc)

    def _commit_state(self, base: ConversationState, next_state: ConversationState) -> ConversationState:
        if next_state.version != base.version + 1:
            next_state = replace(next_state, version=base.version + 1)
        return self._states.save(next_state, expected_version=base.version)

    def _commit_state_reply(self, base: ConversationState, state: ConversationState, text: str) -> ConversationReply:
        state = self._commit_state(base, state)
        return ConversationReply(text, state.active_intent, state)

    def _commit_reply(
        self,
        base: ConversationState,
        turns: tuple[ConversationTurn, ...],
        intent: ConversationIntent,
        text: str,
    ) -> ConversationReply:
        active_intent = base.active_intent
        if not (base.confirmation_pending and intent in {ConversationIntent.GENERAL, ConversationIntent.UNCLEAR}):
            active_intent = intent
        state = base.next_version(turns=turns, active_intent=active_intent)
        state = self._commit_state(base, state)
        return ConversationReply(text, intent, state)

    def _commit_and_handoff(
        self,
        base: ConversationState,
        turns: tuple[ConversationTurn, ...],
        customer: CustomerIdentity,
        intent: ConversationIntent,
        reason_code: str,
    ) -> ConversationReply:
        state = base.next_version(turns=turns, active_intent=intent)
        state = self._commit_state(base, state)
        try:
            self._handoff.request_handoff(state.session_id, customer.subject, reason_code)
        except Exception:
            return ConversationReply("I couldn't reach support just now. Please try again shortly.", intent, state, True)
        return ConversationReply("I'll connect you with support. A person will follow up.", intent, state, True)

    def _fallback_handoff(
        self,
        state: ConversationState,
        customer: CustomerIdentity,
        intent: ConversationIntent,
        reason_code: str,
    ) -> ConversationReply:
        try:
            self._handoff.request_handoff(state.session_id, customer.subject, reason_code)
        except Exception:
            return ConversationReply("I couldn't verify that request or reach support. Please try again shortly.", intent, state, True)
        return ConversationReply("I couldn't verify that request. I'll connect you with support.", intent, state, True)
