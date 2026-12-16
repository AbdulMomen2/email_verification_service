import csv
import json
from types import SimpleNamespace
from unittest.mock import Mock

from dns.resolver import NXDOMAIN, LifetimeTimeout, NoAnswer

from oikko_email.lists.report import verify_file
from oikko_email.verification.address import inspect_address
from oikko_email.verification.routing import lookup_routing


def test_normalization_preserves_local_case_and_normalizes_idna():
    parsed = inspect_address("Sender <Mixed@Bücher.de>")
    assert parsed.normalized == "Mixed@xn--bcher-kva.de"
    assert inspect_address("broken").reason == "INVALID_SYNTAX"


def test_dns_semantics():
    resolver = Mock()
    resolver.resolve.side_effect = NXDOMAIN
    assert lookup_routing("example.org", resolver).status == "DOMAIN_NOT_FOUND"
    resolver.resolve.side_effect = LifetimeTimeout
    assert lookup_routing("example.org", resolver).status == "DNS_TIMEOUT"
    resolver.resolve.side_effect = [NoAnswer(), [SimpleNamespace(address="8.8.8.8")], NoAnswer()]
    assert lookup_routing("example.org", resolver).status == "IMPLICIT_MX"


def test_email_only_reports(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text(
        "email,private\n+valid@example.org,omit\nwrong,omit\n+valid@example.org,omit\n",
        encoding="utf-8",
    )
    dns = Mock(return_value="MX_PRESENT")
    output = tmp_path / "reports"
    assert verify_file(source, "email", output, dns) == {
        "full": 3,
        "targets": 0,
        "review": 2,
        "rejected": 1,
    }
    assert dns.call_count == 2
    with (output / "full.csv").open(newline="") as handle:
        first, second, third = csv.DictReader(handle)
    assert first["original_email"] == "'+valid@example.org"
    assert "private" not in first
    assert second["campaign_decision"] == "REJECT"
    assert third["source_row"] == "4"
    record = json.loads((output / "full.jsonl").read_text().splitlines()[0])
    assert record["original_email"] == "+valid@example.org"


def test_suppression_precedes_dns_and_preserves_unknown_status(tmp_path):
    from oikko_email.campaigns.suppression import load_suppression
    from oikko_email.workflow import evaluate_address

    path = tmp_path / "suppression.csv"
    path.write_text(
        "scope,value\nDOMAIN,EXAMPLE.org\nEMAIL,Blocked@example.org\n", encoding="utf-8"
    )
    suppression = load_suppression(path)
    dns = Mock()
    exact = evaluate_address(inspect_address("Blocked@example.org"), dns, suppression)
    domain = evaluate_address(inspect_address("Other@example.org"), dns, suppression)
    assert exact.reason_codes[-1] == "SUPPRESSED_EMAIL"
    assert domain.reason_codes[-1] == "SUPPRESSED_DOMAIN"
    assert exact.verification_status == "UNKNOWN"
    assert exact.campaign_decision == "REJECT"
    dns.assert_not_called()


def test_mailbox_verified_targets_are_deduplicated(tmp_path):
    from oikko_email.verification.mailbox import MailboxEvidence

    source = tmp_path / "source.csv"
    source.write_text("email\nA@example.org\nA@EXAMPLE.ORG\nB@example.org\n", encoding="utf8")
    routing = Mock(return_value="MX_PRESENT")
    mailbox = Mock(side_effect=[MailboxEvidence.ACCEPTED, MailboxEvidence.CATCH_ALL])
    counts = verify_file(source, "email", tmp_path / "output", routing, mailbox_lookup=mailbox)
    assert counts == {"full": 3, "targets": 1, "review": 1, "rejected": 0}
    assert [call.args[0] for call in mailbox.call_args_list] == ["A@example.org", "B@example.org"]


def test_unconfirmed_acceptance_and_policy_refusal_stay_unknown():
    from oikko_email.campaigns.decision import decide
    from oikko_email.verification.mailbox import MailboxEvidence

    address = inspect_address("A@example.org")
    for evidence in (MailboxEvidence.ACCEPTED_UNCONFIRMED, MailboxEvidence.POLICY_BLOCKED):
        result = decide(address, "MX_PRESENT", mailbox=evidence)
        assert (result.verification_status, result.campaign_decision) == ("UNKNOWN", "REVIEW")


def test_campaign_profile_gates_verified_role_addresses():
    from oikko_email.campaigns.decision import decide
    from oikko_email.campaigns.profile import PROFILES
    from oikko_email.verification.mailbox import MailboxEvidence

    address = inspect_address("sales@example.org")
    strict = decide(address, "MX_PRESENT", mailbox=MailboxEvidence.ACCEPTED)
    business = decide(
        address, "MX_PRESENT", mailbox=MailboxEvidence.ACCEPTED, profile=PROFILES["business-roles"]
    )
    assert strict.campaign_decision == "REVIEW"
    assert strict.reason_codes[-1] == "PROFILE_ROLE_ADDRESS"
    assert business.campaign_decision == "TARGET"
    assert business.email_type == "DEPARTMENT_ROLE"
    assert business.targetability_score == 65


def test_campaign_fit_is_independent_and_the_business_profile_accepts_verified_shared_inboxes():
    from oikko_email.campaigns.decision import decide
    from oikko_email.campaigns.profile import PROFILES, profile_for_job
    from oikko_email.verification.mailbox import MailboxEvidence

    address = inspect_address("info@example.org")
    profile = PROFILES["business-roles"]
    unchecked = decide(address, "MX_PRESENT", profile=profile)
    accepted = decide(address, "MX_PRESENT", mailbox=MailboxEvidence.ACCEPTED, profile=profile)
    assert unchecked.targetability_score == accepted.targetability_score == 65
    assert unchecked.mailbox_confidence_score is None
    assert unchecked.sender_risk_score is None
    assert unchecked.campaign_decision == "REVIEW"
    assert "MAILBOX_EVIDENCE_REQUIRED" in unchecked.reason_codes
    assert accepted.campaign_decision == "TARGET"
    assert accepted.campaign_fit_breakdown == unchecked.campaign_fit_breakdown
    assert accepted.mailbox_confidence_score == 85

    legacy = profile_for_job("business-roles", None)
    before = decide(address, "MX_PRESENT", mailbox=MailboxEvidence.ACCEPTED, profile=legacy)
    assert before.campaign_rules_version == "business-roles-v3"
    assert before.campaign_decision == "REVIEW" and before.targetability_score == 50
    assert before.campaign_fit_breakdown is None

    combined = decide(inspect_address("info@gmail.com"), "MX_PRESENT", profile=profile)
    assert combined.targetability_score == 25
    assert [item.code for item in combined.campaign_fit_breakdown.adjustments] == [
        "FREE_PROVIDER",
        "GENERIC_ROLE",
    ]
