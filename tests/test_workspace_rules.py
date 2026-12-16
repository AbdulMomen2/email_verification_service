"""Pure mapping rules for vendor evidence and sending outcomes. Synthetic data only."""

import pytest

from oikko_email.saas.outcomes import (
    OutcomeFileError,
    classify,
    parse_events,
    summarize,
    upper_bound,
)
from oikko_email.saas.vendors import EvidenceFileError, parse_vendor_csv
from oikko_email.verification.mailbox import MailboxEvidence as M


@pytest.mark.parametrize(
    ("status", "reason", "accept_all", "expected"),
    [
        ("deliverable", "accepted_email", "false", M.ACCEPTED),
        ("deliverable", "accepted_email", "true", M.CATCH_ALL),
        ("risky", "low_deliverability", "true", M.CATCH_ALL),
        ("risky", "low_quality", "false", M.INCONCLUSIVE),
        ("undeliverable", "rejected_email", "false", M.NOT_FOUND),
        ("undeliverable", "invalid_domain", "false", M.NOT_FOUND),
        ("unknown", "timeout", "false", M.TEMPORARY_FAILURE),
    ],
)
def test_bouncer_mapping(status, reason, accept_all, expected):
    text = f"Email,Status,Reason,AcceptAll\nperson@example.org,{status},{reason},{accept_all}\n"
    (result,) = parse_vendor_csv("bouncer", text)
    assert result.mailbox == expected
    assert result.normalized_email == "person@example.org"


@pytest.mark.parametrize(
    ("status", "sub", "expected", "strong"),
    [
        ("valid", "", M.ACCEPTED, False),
        ("invalid", "mailbox_not_found", M.NOT_FOUND, False),
        ("catch-all", "", M.CATCH_ALL, False),
        ("unknown", "greylisted", M.TEMPORARY_FAILURE, False),
        ("spamtrap", "", M.INCONCLUSIVE, True),
        ("do_not_mail", "role_based", M.INCONCLUSIVE, True),
    ],
)
def test_zerobounce_mapping(status, sub, expected, strong):
    text = f"Email Address,ZB Status,ZB Sub Status\nperson@example.org,{status},{sub}\n"
    (result,) = parse_vendor_csv("zerobounce", text)
    assert (result.mailbox, result.strong_risk) == (expected, strong)


def test_unknown_vendor_status_rejects_whole_file_with_line():
    text = "email,status\na@example.org,deliverable\nb@example.org,maybe\n"
    with pytest.raises(EvidenceFileError, match="Line 3"):
        list(parse_vendor_csv("bouncer", text))


def test_missing_columns_are_rejected():
    with pytest.raises(EvidenceFileError):
        list(parse_vendor_csv("bouncer", "address_only\na@example.org\n"))


@pytest.mark.parametrize(
    ("event", "code", "enhanced", "expected"),
    [
        ("bounce", "550", "5.1.1", "hard_bounce_mailbox"),
        ("bounce", "550", "5.7.1", "hard_bounce_policy"),
        ("bounce", "550", "", "hard_bounce_other"),
        ("bounce", "452", "4.2.2", "soft_bounce"),
        ("spamreport", "", "", "complaint"),
        ("unsubscribe", "", "", "unsubscribe"),
        ("delivered", "250", "", "delivered"),
        ("processed", "", "", None),
    ],
)
def test_event_classification(event, code, enhanced, expected):
    assert classify(event, code, enhanced) == expected


def test_unknown_event_is_rejected():
    with pytest.raises(OutcomeFileError, match="Line 2"):
        list(parse_events("email,event\na@example.org,teleported\n"))


def test_exact_upper_bound_matches_known_values():
    assert upper_bound(0, 149) == pytest.approx(0.01991, abs=1e-4)
    assert upper_bound(0, 0) is None
    # Clopper-Pearson one-sided 95% for 1 failure in 100 trials is about 4.66%.
    assert upper_bound(1, 100) == pytest.approx(0.0466, abs=5e-4)


def test_stop_rules():
    assert summarize(100, {"hard_bounce_mailbox": 3})["stop_reasons"] == [
        "HARD_BOUNCE_ABOVE_2_PERCENT"
    ]
    clean = summarize(500, {"hard_bounce_mailbox": 1, "complaint": 1})
    assert clean["stop_reasons"] == [] and clean["bound_meaningful"]
