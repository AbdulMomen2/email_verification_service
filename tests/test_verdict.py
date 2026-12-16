from itertools import product

import pytest

from oikko_email import settings
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.routing import RoutingStatus
from oikko_email.verification.verdict import (
    SUB_STATUSES,
    CatchAllEvidence,
    Facts,
    Status,
    catch_all_band,
    catch_all_score,
    decide_verdict,
)

OK = "SYNTAX_OK"
MX = "MX_PRESENT"


@pytest.mark.parametrize(
    ("facts", "status", "sub_status"),
    [
        (Facts("INVALID_SYNTAX"), Status.INVALID, "bad_syntax"),
        (Facts("EMAIL_MISSING"), Status.INVALID, "bad_syntax"),
        (Facts("DOMAIN_LITERAL_UNSUPPORTED"), Status.UNKNOWN, "cannot_verify"),
        (Facts(OK, MX, did_you_mean="a@gmail.com"), Status.RISKY, "possible_typo"),
        (Facts(OK, "DOMAIN_NOT_FOUND"), Status.INVALID, "no_mail_host"),
        (Facts(OK, "NULL_MX"), Status.INVALID, "no_mail_host"),
        (Facts(OK, "NO_MAIL_SERVER"), Status.INVALID, "no_mail_host"),
        (Facts(OK, "DNS_TIMEOUT"), Status.UNKNOWN, "timeout"),
        (Facts(OK, "DNS_TEMPORARY_FAILURE"), Status.UNKNOWN, "timeout"),
        (Facts(OK, None), Status.UNKNOWN, "cannot_verify"),
        (Facts(OK, MX, MailboxEvidence.ACCEPTED), Status.VALID, "smtp_accepted"),
        (Facts(OK, "IMPLICIT_MX", MailboxEvidence.ACCEPTED), Status.VALID, "smtp_accepted"),
        (Facts(OK, MX, MailboxEvidence.ACCEPTED, role=True), Status.RISKY, "role_based"),
        (Facts(OK, MX, MailboxEvidence.NOT_FOUND), Status.INVALID, "mailbox_not_found"),
        (Facts(OK, MX, MailboxEvidence.DISABLED), Status.INVALID, "mailbox_disabled"),
        (Facts(OK, MX, MailboxEvidence.CATCH_ALL), Status.RISKY, "catch_all_low_confidence"),
        (Facts(OK, MX, MailboxEvidence.QUOTA), Status.RISKY, "mailbox_full"),
        (Facts(OK, MX, MailboxEvidence.GREYLISTED), Status.UNKNOWN, "greylisted"),
        (Facts(OK, MX, MailboxEvidence.RATE_LIMITED), Status.UNKNOWN, "greylisted"),
        (Facts(OK, MX, MailboxEvidence.POLICY_BLOCKED), Status.UNKNOWN, "blocked"),
        (Facts(OK, MX, MailboxEvidence.TIMEOUT), Status.UNKNOWN, "timeout"),
        (Facts(OK, MX, MailboxEvidence.INFRA_ERROR), Status.UNKNOWN, "infra_error"),
        (Facts(OK, MX, MailboxEvidence.CANNOT_VERIFY), Status.UNKNOWN, "cannot_verify"),
        (Facts(OK, MX, MailboxEvidence.INCONCLUSIVE), Status.UNKNOWN, "cannot_verify"),
        (Facts(OK, MX, MailboxEvidence.ACCEPTED_UNCONFIRMED), Status.UNKNOWN, "cannot_verify"),
        (
            Facts(OK, MX, provider_accepts_all=True),
            Status.ACCEPT_ALL,
            "catch_all_medium_confidence",
        ),
        (Facts(OK, MX, MailboxEvidence.ACCEPTED, disposable=True), Status.RISKY, "disposable"),
        (
            Facts(OK, MX, MailboxEvidence.ACCEPTED, suppressed=True),
            Status.DO_NOT_MAIL,
            "suppressed",
        ),
        (
            Facts(OK, MX, MailboxEvidence.ACCEPTED, untrusted_provider=True),
            Status.UNKNOWN,
            "cannot_verify",
        ),
        (
            Facts(OK, MX, MailboxEvidence.CATCH_ALL, catch_all=CatchAllEvidence(bounced=True)),
            Status.INVALID,
            "mailbox_not_found",
        ),
    ],
)
def test_verdict_table(facts, status, sub_status):
    verdict = decide_verdict(facts)
    assert (verdict.status, verdict.sub_status) == (status, sub_status)
    assert verdict.sub_status in SUB_STATUSES[verdict.status]


AMBIGUOUS_MAILBOX = (
    MailboxEvidence.GREYLISTED,
    MailboxEvidence.TEMPORARY_FAILURE,
    MailboxEvidence.RATE_LIMITED,
    MailboxEvidence.POLICY_BLOCKED,
    MailboxEvidence.TIMEOUT,
    MailboxEvidence.INFRA_ERROR,
    MailboxEvidence.CANNOT_VERIFY,
    MailboxEvidence.INCONCLUSIVE,
    MailboxEvidence.ACCEPTED_UNCONFIRMED,
)
AMBIGUOUS_ROUTING = (
    RoutingStatus.TIMEOUT,
    RoutingStatus.TEMPORARY_FAILURE,
    RoutingStatus.BUDGET_EXHAUSTED,
    RoutingStatus.DESTINATION_BLOCKED,
    None,
)


@pytest.mark.parametrize(
    ("routing", "mailbox", "role", "free", "consumer"),
    list(
        product(
            (MX, "IMPLICIT_MX", *AMBIGUOUS_ROUTING),
            AMBIGUOUS_MAILBOX,
            (False, True),
            (False, True),
            (False, True),
        )
    ),
)
def test_ambiguous_evidence_is_never_invalid_or_valid(routing, mailbox, role, free, consumer):
    """R2: a 4xx, timeout or policy block is never invalid (and never valid)."""
    facts = Facts(
        OK, routing, mailbox, role=role, free_provider=free, provider_accepts_all=consumer
    )
    assert decide_verdict(facts).status == Status.UNKNOWN


def test_every_mailbox_value_maps_to_a_known_sub_status():
    for mailbox in MailboxEvidence:
        verdict = decide_verdict(Facts(OK, MX, mailbox))
        assert verdict.sub_status in SUB_STATUSES[verdict.status]


@pytest.mark.parametrize(
    ("evidence", "score"),
    [
        (CatchAllEvidence(), 0),
        (CatchAllEvidence(pattern=1.0), 40),
        (CatchAllEvidence(pattern=1.0, evidence=1.0), 70),
        (CatchAllEvidence(pattern=1.0, evidence=2.0), 70),  # evidence is capped at 1
        (CatchAllEvidence(pattern=1.0, evidence=1.0, delivered=1.0), 90),
        (CatchAllEvidence(1.0, 1.0, 1.0, employment_fresh=True), 100),
        (CatchAllEvidence(1.0, 1.0, 1.0, True, bounced=True), 70),
        (CatchAllEvidence(bounced=True), 0),  # clamped
        (CatchAllEvidence(pattern=0.5, delivered=0.3), 26),  # silent delivery is weak
    ],
)
def test_catch_all_score_ca2(evidence, score):
    assert catch_all_score(evidence) == score


def test_catch_all_bands_ca3_with_valid_band_gated(monkeypatch):
    assert catch_all_band(59) == (Status.RISKY, "catch_all_low_confidence")
    assert catch_all_band(60) == (Status.ACCEPT_ALL, "catch_all_medium_confidence")
    # The 85+ band is off until scores are calibrated (CAL-6).
    assert catch_all_band(100) == (Status.ACCEPT_ALL, "catch_all_medium_confidence")
    config = settings.config()
    monkeypatch.setitem(config["catch_all"], "valid_band_enabled", True)
    assert catch_all_band(84)[0] == Status.ACCEPT_ALL
    assert catch_all_band(85) == (Status.VALID, "catch_all_resolved")


def test_catch_all_verdict_carries_score_and_reasons():
    strong = CatchAllEvidence(pattern=1.0, evidence=1.0)
    verdict = decide_verdict(Facts(OK, MX, MailboxEvidence.CATCH_ALL, catch_all=strong))
    assert verdict.status == Status.ACCEPT_ALL and verdict.confidence == 70
    assert "random_address_accepted" in verdict.reasons
    assert "catch_all_score:70" in verdict.reasons
