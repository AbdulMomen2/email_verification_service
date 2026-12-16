"""Release gate and Target invariants (PRD M1). Synthetic addresses only."""

from datetime import UTC, datetime, timedelta

import pytest

from oikko_email.campaigns.decision import decide
from oikko_email.campaigns.holds import describe
from oikko_email.campaigns.profile import PROFILES
from oikko_email.campaigns.release import (
    FIRST_WAVE_MAX,
    eligibility,
    gate,
    is_degraded,
    max_wave,
    release_blockers,
)
from oikko_email.campaigns.suppression import Suppression
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

NOW = datetime(2026, 12, 1, tzinfo=UTC)
TARGET = {
    "normalized_email": "person@example.org",
    "campaign_decision": "TARGET",
    "routing_status": "MX_PRESENT",
    "mailbox_status": "MAILBOX_ACCEPTED",
}
EMPTY = Suppression(frozenset(), frozenset())


@pytest.mark.parametrize(
    "routing",
    [
        None,
        RoutingEvidence(RoutingStatus.DESTINATION_BLOCKED),
        RoutingEvidence(RoutingStatus.TIMEOUT),
        RoutingEvidence(RoutingStatus.TEMPORARY_FAILURE),
    ],
)
def test_accepted_mailbox_without_usable_route_is_held(routing):
    decision = decide(
        inspect_address("person@example.org"),
        routing,
        mailbox=MailboxEvidence.ACCEPTED,
        profile=PROFILES["conservative"],
    )
    assert decision.campaign_decision == "REVIEW"
    assert "ROUTING_REQUIRED_FOR_TARGET" in decision.reason_codes
    # The observed fact is preserved independently of the hold.
    assert decision.mailbox_status == "MAILBOX_ACCEPTED"


def test_accepted_mailbox_with_route_still_targets():
    decision = decide(
        inspect_address("person@example.org"),
        RoutingEvidence(RoutingStatus.MX_PRESENT),
        mailbox=MailboxEvidence.ACCEPTED,
    )
    assert decision.campaign_decision == "TARGET"


def test_current_target_is_releasable():
    result = gate(TARGET, EMPTY, now=NOW)
    assert result.released and result.status == "RELEASABLE" and result.reasons == ()


@pytest.mark.parametrize(
    ("suppression", "reason"),
    [
        (Suppression(frozenset({"person@example.org"}), frozenset()), "SUPPRESSED_EMAIL"),
        (Suppression(frozenset(), frozenset({"example.org"})), "SUPPRESSED_DOMAIN"),
    ],
)
def test_suppression_added_after_decision_holds_release(suppression, reason):
    result = gate(TARGET, suppression, now=NOW)
    assert not result.released and result.reasons == (reason,)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"routing_status": "DNS_TIMEOUT"}, "ROUTING_REQUIRED_FOR_TARGET"),
        ({"routing_status": None}, "ROUTING_REQUIRED_FOR_TARGET"),
        ({"mailbox_status": "ACCEPT_ALL_CONFIRMED"}, "MAILBOX_EVIDENCE_REQUIRED"),
        ({"campaign_decision": "REVIEW"}, "NOT_TARGET"),
        ({"normalized_email": None}, "ADDRESS_UNAVAILABLE"),
        (
            {"mailbox_evidence_expires_at": (NOW - timedelta(seconds=1)).isoformat()},
            "MAILBOX_EVIDENCE_EXPIRED",
        ),
    ],
)
def test_stale_or_incomplete_targets_are_held(change, reason):
    result = gate({**TARGET, **change}, EMPTY, now=NOW)
    assert not result.released and reason in result.reasons


def test_fresh_evidence_is_releasable():
    record = {**TARGET, "mailbox_evidence_expires_at": (NOW + timedelta(days=1)).isoformat()}
    assert gate(record, EMPTY, now=NOW).released


def test_synthetic_evidence_is_never_releasable():
    result = gate(TARGET, EMPTY, now=NOW, evidence_route="synthetic-loopback-v1")
    assert not result.released and result.reasons == ("SYNTHETIC_EVIDENCE",)


# ----- release-v2: one eligibility check and campaign blockers -------------------

LIVE = {"normalized_email": "person@example.org"}
ACCEPTED = {"mailbox": "MAILBOX_ACCEPTED", "expires_at": NOW + timedelta(days=1)}


def check(**changes):
    args = {"contact": LIVE, "evidence": ACCEPTED, "suppression": EMPTY, "now": NOW, **changes}
    return eligibility(TARGET, **args)


def test_current_facts_release():
    assert check().released


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"contact": None}, "CONTACT_DELETED"),
        ({"contact": {"normalized_email": "other@example.org"}}, "ADDRESS_CHANGED_SINCE_RUN"),
        ({"evidence": None}, "MAILBOX_EVIDENCE_REVOKED"),
        ({"evidence": {**ACCEPTED, "mailbox": "MAILBOX_NOT_FOUND"}}, "MAILBOX_EVIDENCE_CHANGED"),
        ({"evidence": {**ACCEPTED, "expires_at": NOW}}, "MAILBOX_EVIDENCE_EXPIRED"),
        (
            {"run_policy_version": "old", "pinned_policy_version": "new"},
            "POLICY_VERSION_MISMATCH",
        ),
        (
            {"suppression": Suppression(frozenset({"person@example.org"}), frozenset())},
            "SUPPRESSED_EMAIL",
        ),
    ],
)
def test_changed_facts_hold_release(changes, reason):
    result = check(**changes)
    assert not result.released and reason in result.reasons


DONE = [{"state": "done"}]
CAMPAIGN = {"status": "ACTIVE", "setup_approved_at": NOW}


def wave(number, status, rows=50):
    return {"wave": number, "status": status, "row_count": rows}


def test_wave_caps():
    assert max_wave([]) == FIRST_WAVE_MAX == 50
    assert max_wave([wave(1, "SENT")]) == 50  # only reconciled waves earn growth
    assert max_wave([wave(1, "RECONCILED", 50)]) == 100
    assert max_wave([wave(1, "RECONCILED", 50), wave(2, "RECONCILED", 700)]) == 1000
    assert max_wave([wave(1, "RECONCILED", 10)]) == 50


@pytest.mark.parametrize(
    ("campaign", "waves", "stops", "checklist", "limit", "expected"),
    [
        (CAMPAIGN, [], [], DONE, 50, []),
        ({**CAMPAIGN, "status": "PAUSED"}, [], [], DONE, 1, ["CAMPAIGN_PAUSED"]),
        ({**CAMPAIGN, "setup_approved_at": None}, [], [], DONE, 1, ["SETUP_NOT_APPROVED"]),
        (CAMPAIGN, [], [], [{"state": "warn"}], 1, ["SETUP_NOT_APPROVED"]),
        (CAMPAIGN, [wave(1, "APPROVED")], [], DONE, 1, ["PRIOR_WAVE_UNRESOLVED"]),
        (CAMPAIGN, [wave(1, "SENT")], [], DONE, 1, ["PRIOR_WAVE_UNRESOLVED"]),
        (CAMPAIGN, [wave(1, "CANCELLED"), wave(2, "STALE")], [], DONE, 1, []),
        (
            CAMPAIGN,
            [],
            ["HARD_BOUNCE_ABOVE_2_PERCENT"],
            DONE,
            1,
            ["STOP_RULE:HARD_BOUNCE_ABOVE_2_PERCENT"],
        ),
        (CAMPAIGN, [], [], DONE, 51, ["WAVE_LIMIT_EXCEEDED"]),
    ],
)
def test_release_blockers(campaign, waves, stops, checklist, limit, expected):
    assert release_blockers(campaign, waves, stops, checklist, limit) == expected


def test_degraded_run_blocks():
    assert is_degraded(6, 100) and not is_degraded(5, 100) and not is_degraded(0, 0)
    assert release_blockers(CAMPAIGN, [], [], DONE, run_degraded=True) == ["RUN_DEGRADED"]


def test_every_hold_has_an_owner_and_next_action():
    stop = describe("STOP_RULE:HARD_BOUNCE_ABOVE_2_PERCENT", 3)
    assert stop["owner"] == "Outreach lead" and stop["count"] == 3
    assert "hard bounce" in stop["label"]
    assert describe("UNKNOWN_CODE")["next_action"]
