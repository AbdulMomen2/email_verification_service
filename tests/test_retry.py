from datetime import UTC, datetime, timedelta

import pytest

from oikko_email.verification.pacing import CircuitOpen, Pacer, PacingSettings
from oikko_email.verification.retry import first_delay_s, next_retry, settled

START = datetime(2026, 12, 16, tzinfo=UTC)


def schedule(sub_status: str, **result) -> list[float]:
    """Minutes after the first check at which each retry runs."""
    now, attempts, minutes = START, 1, []
    while due := next_retry(
        {"sub_status": sub_status, **result}, attempts, START, now, jitter=lambda low, _: low
    ):
        minutes.append((due - START).total_seconds() / 60)
        now, attempts = due, attempts + 1
    return minutes


def test_greylisting_backs_off_and_stops_within_24_hours():
    assert schedule("greylisted") == [10, 30, 70, 150, 310, 630, 1270]
    assert schedule("greylisted", retry_after_seconds=300)[0] == 5


def test_other_failure_types_have_their_own_schedule():
    assert schedule("mailbox_full") == [24 * 60]
    assert schedule("timeout") == [10, 30]  # two retries, then the domain cools off


@pytest.mark.parametrize(
    "sub_status",
    ["blocked", "infra_error", "cannot_verify", "mailbox_not_found", "smtp_accepted", "suppressed"],
)
def test_answers_a_retry_cannot_change_are_not_retried(sub_status):
    assert schedule(sub_status) == [] and first_delay_s(sub_status) is None


def test_known_greylisters_are_retried_sooner():
    assert first_delay_s("greylisted", known_greylister=True) < first_delay_s("greylisted")
    assert settled({"final": False, "retry_after_seconds": 5}) == {
        "final": True,
        "retry_after_seconds": None,
    }


def test_domain_cools_off_for_an_hour_after_repeated_timeouts():
    clock = [0.0]
    pacer = Pacer(
        PacingSettings(domain_sessions_per_min=0), clock=lambda: clock[0], sleeper=lambda _: None
    )
    for _ in range(2):
        pacer.record("slow.example.org", timed_out=True)
    pacer.record("slow.example.org")  # an answer resets the count
    for _ in range(3):
        assert not pacer.is_open("slow.example.org")
        pacer.record("slow.example.org", timed_out=True)
    with pytest.raises(CircuitOpen), pacer.slot("slow.example.org"):
        pass
    clock[0] = timedelta(minutes=61).total_seconds()
    assert not pacer.is_open("slow.example.org")
