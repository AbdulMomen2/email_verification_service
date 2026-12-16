"""Classify sending-platform events and summarize campaign outcomes."""

import csv
import math
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO

from oikko_email.verification.address import inspect_address

OUTCOME_RULES_VERSION = "esp-outcomes-v1"
MAX_EVENT_ROWS = 500_000
HARD_BOUNCE_STOP = 0.02
COMPLAINT_STOP = 0.003
# Mailbox-related hard bounces, complaints and opt-outs go to suppression.
SUPPRESSING = frozenset({"hard_bounce_mailbox", "complaint", "unsubscribe"})
CLASSES = (
    "delivered",
    "hard_bounce_mailbox",
    "hard_bounce_policy",
    "hard_bounce_other",
    "soft_bounce",
    "complaint",
    "unsubscribe",
    "engagement",
    "deferred",
)
# Any of these, matched to a handed-off recipient, proves the platform attempted delivery.
ATTEMPT_CLASSES = frozenset(CLASSES)

_EVENTS = {
    "delivered": "delivered",
    "delivery": "delivered",
    "accepted": "delivered",
    "bounce": "bounce",
    "bounced": "bounce",
    "hard_bounce": "bounce",
    "hardbounce": "bounce",
    "failed": "bounce",
    "permanent_fail": "bounce",
    "soft_bounce": "soft_bounce",
    "softbounce": "soft_bounce",
    "blocked": "soft_bounce",
    "deferred": "deferred",
    "spamreport": "complaint",
    "spam_report": "complaint",
    "complaint": "complaint",
    "complained": "complaint",
    "spam": "complaint",
    "unsubscribe": "unsubscribe",
    "unsubscribed": "unsubscribe",
    "group_unsubscribe": "unsubscribe",
    "open": "engagement",
    "opened": "engagement",
    "click": "engagement",
    "clicked": "engagement",
    "processed": "ignored",
    "sent": "ignored",
    "request": "ignored",
    "requests": "ignored",
    "dropped": "ignored",
}


class OutcomeFileError(ValueError):
    """The events file cannot be classified safely."""


@dataclass(frozen=True)
class Outcome:
    normalized_email: str
    classification: str
    occurred_at: datetime
    smtp_code: str
    enhanced_status: str
    message_id: str


def classify(event: str, smtp_code: str = "", enhanced: str = "") -> str | None:
    kind = _EVENTS.get(event.strip().lower().replace(" ", "_"))
    if kind is None:
        raise KeyError(event)
    if kind == "ignored":
        return None
    if kind != "bounce":
        return kind
    enhanced = enhanced.strip()
    code = smtp_code.strip()
    if enhanced.startswith("5.1."):
        return "hard_bounce_mailbox"
    if enhanced.startswith("5.7.") or enhanced.startswith("5.4."):
        return "hard_bounce_policy"
    if enhanced.startswith("4.") or code.startswith("4"):
        return "soft_bounce"
    if code in {"550", "551", "553"} and not enhanced:
        # Without an enhanced code a 550 is ambiguous; keep it out of mailbox labels.
        return "hard_bounce_other"
    return "hard_bounce_other"


def _time(value: str) -> datetime:
    value = value.strip()
    if not value:
        return datetime.now(UTC)
    if value.isdigit():
        return datetime.fromtimestamp(int(value), UTC)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_events(text: str) -> Iterator[Outcome]:
    reader = csv.DictReader(StringIO(text.lstrip("﻿")), strict=True)
    fields = {"_".join(name.strip().lower().split()): name for name in reader.fieldnames or []}
    email = next((fields[k] for k in ("email", "recipient", "email_address") if k in fields), None)
    event = next(
        (fields[k] for k in ("event", "type", "event_type", "status") if k in fields), None
    )
    if email is None or event is None:
        raise OutcomeFileError("The file needs email and event columns")

    def get(row: dict, *names: str) -> str:
        for name in names:
            if name in fields:
                return (row.get(fields[name]) or "").strip()
        return ""

    try:
        for line, row in enumerate(reader, start=2):
            if line > MAX_EVENT_ROWS + 1:
                raise OutcomeFileError("The file exceeds 500,000 events")
            address = inspect_address((row.get(email) or "").strip())
            if address.normalized is None:
                continue
            smtp, enhanced = (
                get(row, "smtp_code", "status_code", "code"),
                get(row, "enhanced_status", "enhanced_code", "diagnostic"),
            )
            try:
                kind = classify(row.get(event) or "", smtp, enhanced)
            except KeyError:
                raise OutcomeFileError(f"Line {line}: unknown event type") from None
            try:
                occurred = _time(get(row, "timestamp", "time", "occurred_at", "date"))
            except ValueError:
                raise OutcomeFileError(f"Line {line}: unreadable timestamp") from None
            if kind is None:
                continue
            yield Outcome(
                address.normalized,
                kind,
                occurred,
                smtp,
                enhanced,
                get(row, "message_id", "sg_message_id", "message-id", "id"),
            )
    except csv.Error as error:
        raise OutcomeFileError(f"Malformed CSV near line {reader.line_num}") from error


def upper_bound(failures: int, trials: int, confidence: float = 0.95) -> float | None:
    """One-sided exact (Clopper-Pearson) upper bound for a binomial rate."""
    if trials <= 0:
        return None
    if failures >= trials:
        return 1.0
    alpha = 1 - confidence
    if failures == 0:
        return 1 - alpha ** (1 / trials)

    def cdf(p: float) -> float:
        log_p, log_q = math.log(p), math.log1p(-p)
        total = 0.0
        for k in range(failures + 1):
            total += math.exp(
                math.lgamma(trials + 1)
                - math.lgamma(k + 1)
                - math.lgamma(trials - k + 1)
                + k * log_p
                + (trials - k) * log_q
            )
        return total

    low, high = failures / trials, 1.0 - 1e-12
    for _ in range(80):
        middle = (low + high) / 2
        if cdf(middle) > alpha:
            low = middle
        else:
            high = middle
    return high


def outcome_status(attempted: int, handed_off: int) -> str:
    if not handed_off:
        return "NO_SENDS"
    if not attempted:
        return "AWAITING_OUTCOMES"
    return "PARTIAL" if attempted < handed_off else "COMPLETE"


def summarize(attempted: int, counts: dict[str, int], handed_off: int | None = None) -> dict:
    """Return rates, the exact bound, and stop-rule status for one campaign.

    `attempted` must count recipients with a matched sending-platform record.
    `handed_off` counts recipients in waves marked sent, with or without records.
    """
    handed_off = attempted if handed_off is None else handed_off
    hard = counts.get("hard_bounce_mailbox", 0)
    complaints = counts.get("complaint", 0)

    def rate(value: int) -> float | None:
        return value / attempted if attempted else None

    bound = upper_bound(hard, attempted)
    stops = []
    if attempted and hard / attempted > HARD_BOUNCE_STOP:
        stops.append("HARD_BOUNCE_ABOVE_2_PERCENT")
    if attempted and complaints / attempted > COMPLAINT_STOP:
        stops.append("COMPLAINTS_ABOVE_0_3_PERCENT")
    return {
        "attempted": attempted,
        "handed_off": handed_off,
        "awaiting_outcomes": max(handed_off - attempted, 0),
        "outcome_status": outcome_status(attempted, handed_off),
        "counts": {name: counts.get(name, 0) for name in CLASSES},
        "hard_bounce_rate": rate(hard),
        "hard_bounce_upper_95": bound,
        "complaint_rate": rate(complaints),
        "unsubscribe_rate": rate(counts.get("unsubscribe", 0)),
        "bound_meaningful": attempted >= 150,
        "stop_reasons": stops,
        "rules_version": OUTCOME_RULES_VERSION,
    }
