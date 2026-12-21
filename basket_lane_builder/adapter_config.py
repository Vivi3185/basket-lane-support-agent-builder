"""Validated timeout and retry configuration for provider adapters.

These settings are contracts for host implementations, not an HTTP client. A
concrete adapter must enforce its own network timeouts and retry semantics.
Credentials belong in host-managed secret configuration and must never be copied
into prompts, audit details, or customer-facing output.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MAX_READ_RETRIES = 3


@dataclass(frozen=True)
class AdapterTimeouts:
    """Provider-neutral per-call timeout and bounded read retry settings."""

    connect_seconds: float = 3.0
    read_seconds: float = 10.0
    read_retries: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.connect_seconds, bool) or not isinstance(self.connect_seconds, (int, float)) or not math.isfinite(self.connect_seconds) or self.connect_seconds <= 0:
            raise ValueError("connect_seconds must be finite and positive")
        if isinstance(self.read_seconds, bool) or not isinstance(self.read_seconds, (int, float)) or not math.isfinite(self.read_seconds) or self.read_seconds <= 0:
            raise ValueError("read_seconds must be finite and positive")
        if (
            isinstance(self.read_retries, bool)
            or not isinstance(self.read_retries, int)
            or not 0 <= self.read_retries <= MAX_READ_RETRIES
        ):
            raise ValueError(f"read_retries must be an integer from 0 through {MAX_READ_RETRIES}")


@dataclass(frozen=True)
class AdapterConfiguration:
    """Non-secret settings passed to host adapter factories."""

    timeouts: AdapterTimeouts = AdapterTimeouts()
    environment: str = "test"

    def __post_init__(self) -> None:
        if not isinstance(self.timeouts, AdapterTimeouts):
            raise ValueError("timeouts must be an AdapterTimeouts value")
        if not isinstance(self.environment, str) or not self.environment.strip():
            raise ValueError("environment must not be empty")
