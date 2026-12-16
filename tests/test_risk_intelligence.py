import hashlib
import json
from datetime import UTC, datetime
from unittest.mock import Mock

from oikko_email.calibration import evaluate_file
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence, classify_reply
from oikko_email.verification.risk import assess_intelligence, load_catalog
from oikko_email.workflow import evaluate_address


def catalog_file(tmp_path):
    path = tmp_path / "risk.json"
    dates = {
        "source": "synthetic-feed",
        "observed_at": "2000-01-15T00:00:00Z",
        "expires_at": "2099-01-01T00:00:00Z",
    }
    path.write_text(
        json.dumps(
            {
                "version": "synthetic-v1",
                "protected_domains": ["example.org"],
                "domains": {
                    "parking.example.net": {
                        **dates,
                        "parked": True,
                        "registered_at": "2000-01-01T00:00:00Z",
                    },
                    "safe.example.net": {
                        **dates,
                        "parked": False,
                        "registered_at": "1999-01-01T00:00:00Z",
                    },
                    "toxic.example.net": {**dates, "toxic": True},
                },
                "trap_feed": {**dates, "sha256": [hashlib.sha256(b"trap@example.org").hexdigest()]},
            }
        )
    )
    return path


def test_risk_signals_keep_source_dates_and_false_positive_boundaries(tmp_path):
    catalog = load_catalog(str(catalog_file(tmp_path)))
    now = datetime(2000, 1, 20, tzinfo=UTC)

    def inspect(email):
        return assess_intelligence(inspect_address(email), now, catalog)

    for email in (
        "safe@example.org",
        "safe@hub.example.org",
        "safe@safe.example.net",
        "safe@example.net",
        "safe@example.org.example.net",
    ):
        assessment = inspect(email)
        assert all(signal.points == 0 for signal in assessment.signals)
        assert assessment.trap == "NO_FEED_MATCH"
    assert inspect("trap@example.org").trap == "MATCHED_FEED"
    assert inspect("Trap@example.org").trap == "NO_FEED_MATCH"
    parked = inspect("a@parking.example.net")
    assert [signal.points for signal in parked.signals] == [30, 15]
    assert parked.signals[0].observed_at.startswith("2000-01-15")
    assert parked.signals[1].detail == 19
    lookalike = inspect("a@ехample.org")
    assert lookalike.signals[0].code == "PROTECTED_DOMAIN_LOOKALIKE"
    assert lookalike.trap == "NO_FEED_MATCH"
    expired = assess_intelligence(
        inspect_address("trap@example.org"), datetime(2099, 1, 1, tzinfo=UTC), catalog
    )
    assert expired.trap == "UNKNOWN"


def test_trap_and_toxic_matches_skip_network_but_heuristics_remain_review(tmp_path, monkeypatch):
    monkeypatch.setenv("OIKKO_RISK_CATALOG", str(catalog_file(tmp_path)))
    dns = Mock(return_value="MX_PRESENT")
    mailbox = Mock(return_value=MailboxEvidence.ACCEPTED)
    for email in ("trap@example.org", "a@toxic.example.net"):
        result = evaluate_address(inspect_address(email), dns, None, mailbox)
        assert result.campaign_decision == "REJECT"
        assert result.verification_status == "UNKNOWN"
        assert result.sender_risk_score == 100
        assert result.mailbox_confidence_score is None
    dns.assert_not_called()
    mailbox.assert_not_called()
    parked = evaluate_address(inspect_address("a@parking.example.net"), dns, None, mailbox)
    assert parked.verification_status == "VALID"
    assert parked.campaign_decision == "REVIEW"
    assert parked.mailbox_confidence_score == 85
    assert parked.sender_risk_score == 30
    assert parked.verification_substatus == "MAILBOX_ACCEPTED"


def test_response_taxonomy_only_schedules_an_explicit_greylist():
    assert classify_reply(421, b"4.7.1 Greylisted") == MailboxEvidence.GREYLISTED
    assert classify_reply(451, b"4.7.1 Temporary refusal") == MailboxEvidence.TEMPORARY_FAILURE
    assert classify_reply(452, b"4.2.2 Mailbox full") == MailboxEvidence.QUOTA
    assert classify_reply(552, b"5.2.2 Mailbox full") == MailboxEvidence.QUOTA
    assert classify_reply(550, b"4.1.1 Contradictory codes") == MailboxEvidence.INCONCLUSIVE
    assert classify_reply(550, b"5.7.1 denied") == MailboxEvidence.POLICY_BLOCKED
    assert classify_reply(252, b"Cannot verify user") == MailboxEvidence.INCONCLUSIVE


def test_calibration_keeps_unknown_coverage_and_cohorts_separate(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text(
        "case_id,cohort,score_model_version,sender_risk_score,risk_label,"
        "mailbox_confidence_score,mailbox_label\n"
        "one,synthetic,risk-heuristic-v1,0,benign,85,present\n"
        "two,synthetic,risk-heuristic-v1,30,benign,,unknown\n"
        "three,synthetic,risk-heuristic-v1,,benign,0,missing\n"
        "one,pilot,risk-heuristic-v1,,unknown,,unknown\n"
    )
    result, synthetic = evaluate_file(path, 30)["groups"]
    assert result["false_positive_rate_among_scored"] is None
    assert synthetic["benign_labeled"] == 3
    assert synthetic["benign_scored"] == 2
    assert synthetic["false_positive_rate_among_scored"] == 0.5
    assert synthetic["mailbox_scored"] == 2


def test_negated_greylisting_is_an_ordinary_temporary_failure():
    assert classify_reply(451, b"4.7.1 Not greylisted") == MailboxEvidence.TEMPORARY_FAILURE
