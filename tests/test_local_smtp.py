import json

from oikko_email.cli import main
from oikko_email.verification.local_smtp import classify_reply
from oikko_email.verification.mailbox import MailboxEvidence


def test_smtp_reply_needs_an_enhanced_recipient_status():
    assert classify_reply(550, b"Recipient rejected") == MailboxEvidence.INCONCLUSIVE
    assert classify_reply(550, b"5.7.1 Policy refusal") == MailboxEvidence.POLICY_BLOCKED
    assert classify_reply(550, b"5.1.1 Recipient not found") == MailboxEvidence.NOT_FOUND


def test_local_smtp_lab_emits_reusable_scorecard(tmp_path, capsys):
    observations = tmp_path / "observations.csv"
    assert main(["verify-lab", "--observations", str(observations)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "synthetic_loopback"
    cases = {row["case_id"]: row for row in result["cases"]}
    assert cases["accepted"]["decision"] == "TARGET"
    assert cases["missing"]["decision"] == "REJECT"
    assert cases["catch-all"]["decision"] == "REVIEW"
    assert cases["catch-all-missing"]["decision"] == "REVIEW"
    assert cases["ambiguous"]["evidence"] == "MAILBOX_INCONCLUSIVE"
    assert cases["policy"]["evidence"] == "MAILBOX_POLICY_BLOCKED"
    assert cases["greylisted"]["action"] == "RETRY_LATER"
    assert cases["mailbox-full"]["action"] == "RETRY_LATER"
    assert main(["feasibility-scorecard", str(observations)]) == 0
    assert json.loads(capsys.readouterr().out) == result["scorecard"]
