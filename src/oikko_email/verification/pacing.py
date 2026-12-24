"""Politeness and protection for SMTP probing (spec 5.6).

Receivers rate-limit probes per source IP and treat bursty or rotating traffic as
directory harvesting (Spamhaus). So we probe from one stable identity and:

- PACE-1: space sessions per **domain** with a token bucket (default one session a
  minute; Google and Microsoft 365 tolerate more), and back off on rate-limit replies.
- PACE-4: cap concurrent sessions globally, per domain and per provider.
- INFRA-6: stop probing a domain, or a whole provider, that keeps refusing us
  (circuit breaker). Blocked rows stay UNKNOWN and are retried later; we never evade.
"""

import threading
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic, sleep

from oikko_email import settings


class CircuitOpen(Exception):
    """The destination is paused after repeated refusals."""


class Deferred(Exception):
    """Not our turn yet. Nobody was asked; try again in `seconds`."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"wait {seconds:.1f}s")
        self.seconds = seconds


def _pacing(key: str, default):
    return settings.get(f"pacing.{key}", default)


@dataclass(frozen=True)
class PacingSettings:
    global_sessions: int = field(default_factory=lambda: _pacing("global_sessions", 8))
    domain_sessions_per_min: float = field(
        default_factory=lambda: _pacing("default_domain_sessions_per_min", 1)
    )
    provider_overrides: dict = field(default_factory=lambda: _pacing("provider_overrides", {}))
    provider_sessions: int = field(  # concurrent sessions to one provider across domains
        default_factory=lambda: _pacing("provider_sessions", 4)
    )
    breaker_threshold: int = field(default_factory=lambda: _pacing("breaker_threshold", 5))
    breaker_cooldown_s: float = field(
        default_factory=lambda: _pacing("breaker_cooldown_min", 30) * 60
    )
    rate_limit_backoff_s: float = field(
        default_factory=lambda: _pacing("rate_limit_backoff_min", 15) * 60
    )

    # Spec 5.4: after the first timeout and its retries, leave the domain alone.
    timeout_limit: int = field(default_factory=lambda: 1 + settings.get("retry.timeout_retries", 2))
    timeout_cooloff_s: float = field(
        default_factory=lambda: settings.get("retry.domain_cooloff_min", 60) * 60
    )

    def interval_s(self, provider: str) -> float:
        per_min = self.provider_overrides.get(provider, self.domain_sessions_per_min)
        return 60.0 / per_min if per_min > 0 else 0.0


class Pacer:
    def __init__(
        self,
        settings: PacingSettings | None = None,
        *,
        clock: Callable[[], float] = monotonic,
        sleeper: Callable[[float], None] = sleep,
    ) -> None:
        self.settings = settings or PacingSettings()
        self._clock = clock
        self._sleep = sleeper
        self._global = threading.BoundedSemaphore(self.settings.global_sessions)
        self._lock = threading.Lock()
        self._domain: dict[str, threading.BoundedSemaphore] = {}
        self._provider: dict[str, threading.BoundedSemaphore] = {}
        self._next_start: dict[str, float] = {}
        self._failures: dict[str, int] = defaultdict(int)
        self._timeouts: dict[str, int] = defaultdict(int)
        self._open_until: dict[str, float] = {}
        self.active: dict[str, int] = defaultdict(int)
        self.peak: dict[str, int] = defaultdict(int)
        self.waited_s = 0.0  # time callers spent waiting for their turn, all sessions

    # ----- breaker ------------------------------------------------------------

    def is_open(self, key: str) -> bool:
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return False
            if self._clock() >= until:
                del self._open_until[key]
                self._failures[key] = 0
                return False
            return True

    def open_circuits(self) -> dict[str, float]:
        now = self._clock()
        with self._lock:
            return {key: until - now for key, until in self._open_until.items() if until > now}

    def _trip(self, key: str, seconds: float) -> None:
        self._open_until[key] = max(self._open_until.get(key, 0), self._clock() + seconds)

    # ----- sessions -----------------------------------------------------------

    @contextmanager
    def slot(
        self, domain: str, provider: str = "other", max_wait: float | None = None, checks: int = 1
    ) -> Iterator[None]:
        """Hold a session slot for `domain`, honoring the bucket, caps and breakers.

        With `max_wait`, a longer wait raises `Deferred` instead of blocking the caller.
        `checks` (recipients to ask) matters only to pacers with a daily cap. A pacer that
        manages several sending addresses yields the one to use; this one yields None."""
        provider_key = f"provider:{provider}"
        if self.is_open(domain) or self.is_open(provider_key):
            raise CircuitOpen(domain)
        interval = self.settings.interval_s(provider)
        asked_at = self._clock()
        with self._lock:
            domain_gate = self._domain.setdefault(domain, threading.BoundedSemaphore(1))
            provider_gate = self._provider.setdefault(
                provider, threading.BoundedSemaphore(self.settings.provider_sessions)
            )
        with (
            _held(self._global, max_wait),
            _held(provider_gate, max_wait),
            _held(domain_gate, max_wait),
        ):
            with self._lock:
                now = self._clock()
                start = max(now, self._next_start.get(domain, now))
                if max_wait is not None and start - now > max_wait:
                    raise Deferred(start - now)
                self._next_start[domain] = start + interval
                wait = start - now
            if wait > 0:
                self._sleep(wait)
            with self._lock:
                self.waited_s += max(0.0, self._clock() - asked_at)
                self.active[domain] += 1
                self.peak[domain] = max(self.peak[domain], self.active[domain])
            try:
                yield
            finally:
                with self._lock:
                    self.active[domain] -= 1

    def record(
        self,
        domain: str,
        provider: str = "other",
        refused: bool = False,
        *,
        rate_limited: bool = False,
        timed_out: bool = False,
        blocked: bool = False,
        listed: str | None = None,
    ) -> None:
        """Count consecutive refusals and trip the domain or provider breaker. `blocked` and
        `listed` are about our address; see `saas.pacing_store`."""
        provider_key = f"provider:{provider}"
        with self._lock:
            if rate_limited:
                self._trip(domain, self.settings.rate_limit_backoff_s)
            self._timeouts[domain] = self._timeouts[domain] + 1 if timed_out else 0
            if self._timeouts[domain] >= self.settings.timeout_limit:
                self._trip(domain, self.settings.timeout_cooloff_s)
                self._timeouts[domain] = 0
            if not refused:
                self._failures[domain] = 0
                self._failures[provider_key] = 0
                return
            self._failures[domain] += 1
            self._failures[provider_key] += 1
            if self._failures[domain] >= self.settings.breaker_threshold:
                self._trip(domain, self.settings.breaker_cooldown_s)
            # Refusals across many domains of one provider mean our IP is the problem.
            if self._failures[provider_key] >= 2 * self.settings.breaker_threshold:
                self._trip(provider_key, self.settings.breaker_cooldown_s)


@contextmanager
def _held(gate: threading.BoundedSemaphore, max_wait: float | None) -> Iterator[None]:
    if not gate.acquire(timeout=max_wait):
        raise Deferred(max(max_wait or 0, 2.0))
    try:
        yield
    finally:
        gate.release()
