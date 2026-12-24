"""What happened when a workspace's mail was actually sent: the strongest evidence there is.

A delivered email proves its address and its company's pattern, and counts for the person's
segment more than any prior or second opinion (`inference.source_weights.customer_delivery`).
A hard bounce rules the address out for that workspace. Patterns and segment totals are
shared without addresses; bounces stay with the workspace.

Results come from the workspace's own sending tool (Instantly today), with its key, as
`{"email", "first_name", "last_name", "job_title", "outcome", "sent_at"}` items.
"""

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from oikko_email.finder.engine import _size_from_title
from oikko_email.finder.learn import observe
from oikko_email.finder.names import NeedsLatinName, parse_name
from oikko_email.finder.patterns import size_band
from oikko_email.finder.segments import segment_key, weight_of

BOUNCE_WINDOW = timedelta(days=3)  # sent this long ago without a bounce counts as delivered


def instantly_items(leads: Iterable[dict]) -> Iterable[dict]:
    """Instantly leads as outcome items (status -1 is a bounce; opens and replies prove
    delivery; a quiet send counts once the bounce window has passed)."""
    now = datetime.now(UTC)
    for lead in leads:
        email = (lead.get("email") or "").strip().lower()
        if not email:
            continue
        sent = lead.get("timestamp_last_contact")
        sent_at = datetime.fromisoformat(sent.replace("Z", "+00:00")) if sent else None
        if lead.get("status") == -1:
            outcome = "bounced"
        elif any((lead.get(f) or 0) > 0 for f in ("email_reply_count", "email_open_count",
                                                   "email_click_count")):  # fmt: skip
            outcome = "delivered"
        elif sent_at and now - sent_at >= BOUNCE_WINDOW:
            outcome = "delivered"
        else:
            continue  # not sent, or too recent to know
        yield {
            "email": email,
            "first_name": lead.get("first_name") or "",
            "last_name": lead.get("last_name") or "",
            "job_title": lead.get("job_title") or "",
            "country": (lead.get("payload") or {}).get("country", ""),
            "outcome": outcome,
        }


def apply(items: Iterable[dict], *, patterns, segments, bounces) -> Counter:
    """Teach patterns and segments from deliveries; record bounces. Returns counts.

    `patterns`: a PatternStore; `segments`: a SegmentStore; `bounces(addresses)` records
    hard bounces for the workspace."""
    counts: Counter = Counter()
    bounced: list[str] = []
    for item in items:
        email = item["email"]
        if item["outcome"] == "bounced":
            bounced.append(email)
            counts["bounced"] += 1
            continue
        try:
            name = parse_name(None, item.get("first_name"), item.get("last_name"))
        except NeedsLatinName:
            name = None
        found = observe(name, email, "customer_delivery") if name else []
        if not found:
            counts["delivered_without_pattern"] += 1
            continue
        pattern = found[0].pattern
        domain = email.rsplit("@", 1)[1]
        patterns.record(domain, email, pattern, "customer_delivery")
        segment = segment_key(
            _band(item.get("job_title")), item.get("job_title"), item.get("country")
        )
        segments.add(segment, pattern, weight_of("customer_delivery"))
        counts["delivered"] += 1
    if bounced:
        bounces(bounced)
    return counts


def _band(title: str | None) -> str:
    """The size band the finder uses when only the job title is known."""
    return _size_from_title(title) or size_band(None)
