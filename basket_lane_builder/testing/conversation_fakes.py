"""Test-only fakes for Stage 5 conversational interfaces."""

from __future__ import annotations

import threading

from ..conversation_models import ConversationState
from ..conversation_ports import LLMRequest
from ..errors import IntegrationError


class FakeLLMProvider:
    def __init__(self, response: str | Exception) -> None:
        self.response = response
        self.requests: list[LLMRequest] = []

    def complete_json(self, request: LLMRequest) -> str:
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class FakeSensitiveDataFilter:
    """Test-only explicit filter; configured markers make the prompt unsafe."""

    def __init__(self, blocked_markers: tuple[str, ...] = ()) -> None:
        self.blocked_markers = blocked_markers
        self.seen: list[str] = []

    def filter_for_llm(self, text: str) -> str | None:
        self.seen.append(text)
        if any(marker.casefold() in text.casefold() for marker in self.blocked_markers):
            return None
        return text


class FakeConversationStateStore:
    """In-memory CAS store scoped by (session, customer); test use only."""

    def __init__(self) -> None:
        self._states: dict[tuple[str, str], ConversationState] = {}
        self._lock = threading.RLock()

    def load(self, session_id: str, customer_subject: str) -> ConversationState | None:
        with self._lock:
            return self._states.get((session_id, customer_subject))

    def save(self, state: ConversationState, expected_version: int) -> ConversationState:
        key = (state.session_id, state.customer_subject)
        with self._lock:
            current = self._states.get(key)
            actual_version = 0 if current is None else current.version
            if actual_version != expected_version or state.version != expected_version + 1:
                raise IntegrationError("stale conversation state version")
            self._states[key] = state
            return state


class FakeHumanSupportHandoff:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, str]] = []
        self.error: Exception | None = None

    def request_handoff(self, session_id: str, customer_subject: str, reason_code: str) -> None:
        if self.error is not None:
            raise self.error
        self.requests.append((session_id, customer_subject, reason_code))
