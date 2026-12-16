"""When to check an address again (spec 5.4). Pure: no storage, clock or network.

Each failure type has its own schedule. A retry never turns a temporary answer into
INVALID; when the schedule runs out the row keeps its UNKNOWN (or mailbox_full) verdict.

- greylisted or busy: 5-15 min, then doubling, until 24 h after the first check
- mailbox full: once, after 24 h
- timeout: `timeout_retries` more tries (the pacer then cools the domain off)
- blocked, infra_error, cannot_verify: never; retrying from the same IP cannot help
"""

import random
from collections.abc import Callable
from datetime import datetime, timedelta

from oikko_email import settings


def _minutes(known_greylister: bool) -> float:
    low, high = settings.get("retry.greylist_first_retry_min")
    return low if known_greylister else (low + high) / 2


def first_delay_s(sub_status: str, *, known_greylister: bool = False) -> int | None:
    """Delay before the first retry, or None when a retry cannot help.

    RETRY-1: a domain already known to greylist clears on the first retry after its
    window, so it is scheduled at the short end.
    """
    if sub_status == "greylisted":
        return int(_minutes(known_greylister) * 60)
    if sub_status == "timeout":
        return int(_minutes(False) * 60)
    if sub_status == "mailbox_full":
        return int(settings.get("retry.mailbox_full_retry_hours") * 3600)
    return None


def next_retry(
    result: dict,
    attempts: int,
    first_at: datetime,
    now: datetime,
    jitter: Callable[[float, float], float] = random.uniform,
) -> datetime | None:
    """The next check of a verifier or finder result after `attempts` checks, or None."""
    sub_status = result.get("sub_status") or ""
    base = first_delay_s(sub_status)
    if base is None:
        return None
    if sub_status == "mailbox_full":
        return now + timedelta(seconds=base) if attempts <= 1 else None
    if sub_status == "timeout" and attempts > settings.get("retry.timeout_retries"):
        return None
    # The engine's hint is better informed (known greylister, rate-limit back-off).
    base = result.get("retry_after_seconds") or base
    delay = base * 2 ** max(attempts - 1, 0) * jitter(1.0, 1.2)
    due = now + timedelta(seconds=delay)
    if due > first_at + timedelta(hours=settings.get("retry.greylist_give_up_hours")):
        return None
    return due


def settled(result: dict) -> dict:
    """Mark a result as the last word once its retry schedule has run out."""
    return {**result, "final": True, "retry_after_seconds": None}
