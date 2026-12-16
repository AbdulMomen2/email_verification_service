import csv
import json
from unittest.mock import Mock

import pytest

from oikko_email.lists.report import verify_file
from oikko_email.verification.address import inspect_address
from oikko_email.verification.domain_signals import assess_domain
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.workflow import evaluate_address


@pytest.mark.parametrize(
    ("email", "category", "reason", "decision"),
    [
        ("a@mailinator.com", "DISPOSABLE", "DISPOSABLE_DOMAIN", "REJECT"),
        ("a@guerrillamail.com", "DISPOSABLE", "DISPOSABLE_DOMAIN", "REJECT"),
        ("a@team.mozmail.com", "PRIVACY_RELAY", "PRIVACY_RELAY_DOMAIN", "REVIEW"),
        ("a@private.icloud.com", "PRIVACY_RELAY", "PRIVACY_RELAY_DOMAIN", "REVIEW"),
        ("Abuse+tag@example.org", "UNLISTED", "SYSTEM_ROLE_ADDRESS", "REJECT"),
    ],
)
def test_local_decisions_skip_dns_and_mailbox(email, category, reason, decision):
    routing = Mock()
    mailbox = Mock()
    result = evaluate_address(inspect_address(email), routing, None, mailbox)
    assert result.domain_category == category
    assert result.campaign_decision == decision
    assert result.verification_status == "UNKNOWN"
    assert reason in result.reason_codes
    routing.assert_not_called()
    mailbox.assert_not_called()


def test_operator_override_and_suffix_boundary(tmp_path):
    path = tmp_path / "override.json"
    path.write_text(json.dumps({"version": "review-1", "domains": {"MAILINATOR.COM": "UNLISTED"}}))
    overridden = assess_domain(inspect_address("a@mailinator.com"), str(path))
    assert overridden.category == "UNLISTED"
    assert overridden.dataset_version == "override:review-1"
    assert assess_domain(inspect_address("a@mailinator.com.example.org")).category == "UNLISTED"
    assert assess_domain(inspect_address("a@icloud.com")).category == "FREE_PROVIDER"


def test_report_preserves_the_original_and_escapes_the_advisory_suggestion(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("email\n+Alice+tag@gamil.com\nAlice@custom.example.org\n")
    lookup = Mock(return_value="MX_PRESENT")
    mailbox = Mock(return_value=MailboxEvidence.ACCEPTED)
    output = tmp_path / "results"
    verify_file(source, "email", output, lookup, mailbox_lookup=mailbox)
    with (output / "full.csv").open(newline="") as report:
        typo, custom = csv.DictReader(report)
    assert typo["did_you_mean"] == "'+Alice+tag@gmail.com"
    assert typo["original_email"] == "'+Alice+tag@gamil.com"
    assert typo["campaign_decision"] == "REVIEW"
    assert custom["did_you_mean"] == ""
    assert custom["campaign_decision"] == "TARGET"
    lookup.assert_called_once_with("custom.example.org")
    mailbox.assert_called_once_with("Alice@custom.example.org")
