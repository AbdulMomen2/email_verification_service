"""Delivered mail teaches patterns and segments; bounces are recorded for the workspace."""

from datetime import UTC, datetime, timedelta

from oikko_email.finder.learn import MemoryPatternStore
from oikko_email.finder.segments import MemorySegmentStore
from oikko_email.saas.send_results import apply, instantly_items


def lead(email, **values):
    return {"email": email, "first_name": "Mark", "last_name": "Katzin", **values}


def test_instantly_leads_become_outcomes():
    old = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    new = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    items = list(
        instantly_items(
            [
                lead("A@x.example", status=-1),
                lead("b@x.example", email_reply_count=1),
                lead("c@x.example", timestamp_last_contact=old),
                lead("d@x.example", timestamp_last_contact=new),  # too recent to know
                lead("e@x.example"),  # never sent
            ]
        )
    )
    assert [(i["email"], i["outcome"]) for i in items] == [
        ("a@x.example", "bounced"),
        ("b@x.example", "delivered"),
        ("c@x.example", "delivered"),
    ]


def test_deliveries_teach_and_bounces_are_recorded():
    patterns, segments, bounced = MemoryPatternStore(), MemorySegmentStore(), []
    items = [
        {"email": "katzinm@kkbs.example", "first_name": "Mark", "last_name": "Katzin",
         "job_title": "President", "country": "United States", "outcome": "delivered"},
        {"email": "gone@kkbs.example", "outcome": "bounced"},
        {"email": "info@kkbs.example", "first_name": "", "last_name": "", "outcome": "delivered"},
    ]  # fmt: skip
    counts = apply(items, patterns=patterns, segments=segments, bounces=bounced.extend)
    assert counts == {"delivered": 1, "bounced": 1, "delivered_without_pattern": 1}
    assert [o.pattern for o in patterns.observations("kkbs.example")] == ["lastf"]
    assert patterns.observations("kkbs.example")[0].source == "customer_delivery"
    ((segment, totals),) = segments._counts.items()
    assert segment.endswith("|exec|us") and totals == {"lastf": 1.5}
    assert bounced == ["gone@kkbs.example"]
