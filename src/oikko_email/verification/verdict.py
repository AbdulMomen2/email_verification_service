"""Reduce verification facts to a public verdict (spec 5.12).

The verdict is pure: no network, storage or campaign policy. Statuses follow the
spec taxonomy: valid, invalid, accept_all, risky, unknown and do_not_mail (plus
not_found, used only by the finder). One rule sits above all others: a check that
could not reach a conclusion is UNKNOWN, never INVALID (R2).
"""

from dataclasses import dataclass, field
from enum import StrEnum

from oikko_email import settings
from oikko_email.verification.mailbox import MailboxEvidence

VERDICT_VERSION = "verdict-v2"


class Status(StrEnum):
    VALID = "valid"
    INVALID = "invalid"
    ACCEPT_ALL = "accept_all"
    RISKY = "risky"
    UNKNOWN = "unknown"
    DO_NOT_MAIL = "do_not_mail"
    NOT_FOUND = "not_found"  # finder only


# Spec 5.12 sub-statuses by status (finder extensions marked).
SUB_STATUSES = {
    Status.VALID: ("smtp_accepted", "catch_all_resolved"),
    Status.INVALID: ("mailbox_not_found", "mailbox_disabled", "no_mail_host", "bad_syntax"),
    Status.ACCEPT_ALL: ("catch_all_medium_confidence",),
    Status.RISKY: (
        "role_based",
        "disposable",
        "mailbox_full",
        "possible_typo",
        "catch_all_low_confidence",
        "possible_trap",
    ),
    Status.UNKNOWN: ("greylisted", "blocked", "timeout", "cannot_verify", "infra_error"),
    Status.DO_NOT_MAIL: ("suppressed",),
    Status.NOT_FOUND: (
        "no_mail_host",
        "all_candidates_rejected",
        "no_work_email_likely",
        "ambiguous_person",
        "personal_domain",
        "person_required",  # extension: no usable name
        "latin_name_required",  # extension: the script leaves vowels out
        "domain_unresolved",  # extension: no company domain could be established
    ),
}


class Outcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIP = "skip"
    INFO = "info"


@dataclass(frozen=True)
class Step:
    """One check in the evidence trail shown to users, the API and MCP clients."""

    name: str
    outcome: Outcome
    detail: str = ""
    ms: int = 0


@dataclass(frozen=True)
class CatchAllEvidence:
    """Inputs of the catch-all score (spec CA-2), each in 0..1.

    pattern: P(pattern | domain) of this address's local part.
    evidence: strength of sightings of this exact address (count and freshness).
    delivered: 1 for a recent human reply, `silent_delivery_weight` for silent delivery.
    employment_fresh: the person was seen at the company within 90 days.
    bounced: a recent hard bounce.
    """

    pattern: float = 0.0
    evidence: float = 0.0
    delivered: float = 0.0
    employment_fresh: bool = False
    bounced: bool = False


@dataclass(frozen=True)
class Facts:
    syntax: str
    routing: str | None = None
    mailbox: MailboxEvidence = MailboxEvidence.UNCHECKED
    disposable: bool = False
    role: bool = False
    free_provider: bool = False
    did_you_mean: str | None = None
    provider_accepts_all: bool = False  # consumer anti-enumeration (Yahoo/AOL/Outlook.com)
    suppressed: bool = False
    untrusted_provider: bool = False  # canary drift: accepts from this provider mean nothing
    catch_all: CatchAllEvidence = field(default_factory=CatchAllEvidence)


@dataclass(frozen=True)
class Verdict:
    status: Status
    sub_status: str
    confidence: int | None
    reasons: tuple[str, ...] = ()


NO_MAIL_HOST = {"DOMAIN_NOT_FOUND", "NULL_MX", "NO_MAIL_SERVER", "MX_NO_ADDRESS", "MALFORMED_MX"}
TIMEOUT_ROUTING = {"DNS_TIMEOUT", "DNS_TEMPORARY_FAILURE", "DNS_BUDGET_EXHAUSTED"}
ROUTABLE = frozenset({"MX_PRESENT", "IMPLICIT_MX"})
UNKNOWN_MAILBOX = {
    MailboxEvidence.GREYLISTED: "greylisted",
    MailboxEvidence.RATE_LIMITED: "greylisted",
    MailboxEvidence.TEMPORARY_FAILURE: "greylisted",
    MailboxEvidence.POLICY_BLOCKED: "blocked",
    MailboxEvidence.TIMEOUT: "timeout",
    MailboxEvidence.INFRA_ERROR: "infra_error",
    MailboxEvidence.CANNOT_VERIFY: "cannot_verify",
    MailboxEvidence.INCONCLUSIVE: "cannot_verify",
    MailboxEvidence.ACCEPTED_UNCONFIRMED: "cannot_verify",
    MailboxEvidence.SMTPUTF8_UNSUPPORTED: "cannot_verify",
    MailboxEvidence.UNCHECKED: "cannot_verify",
}


def catch_all_score(evidence: CatchAllEvidence) -> int:
    """Spec CA-2: score an address the server cannot confirm, 0..100 (raw, uncalibrated)."""
    weights = settings.get("catch_all")
    score = (
        weights["w_pattern"] * max(0.0, min(evidence.pattern, 1.0))
        + weights["w_evidence"] * max(0.0, min(evidence.evidence, 1.0))
        + weights["w_delivered"] * max(0.0, min(evidence.delivered, 1.0))
        + weights["w_employment"] * (1 if evidence.employment_fresh else 0)
        - weights["penalty_bounced"] * (1 if evidence.bounced else 0)
    )
    return int(round(max(0.0, min(score, 100.0))))


def catch_all_band(score: int) -> tuple[Status, str]:
    """Spec CA-3 bands. The valid band stays off until scores are calibrated (CAL-6)."""
    bands = settings.get("catch_all")
    if bands["valid_band_enabled"] and score >= bands["valid_threshold"]:
        return Status.VALID, "catch_all_resolved"
    if score >= bands["accept_all_threshold"]:
        return Status.ACCEPT_ALL, "catch_all_medium_confidence"
    return Status.RISKY, "catch_all_low_confidence"


def _catch_all_verdict(evidence: CatchAllEvidence, reason: str) -> Verdict:
    score = catch_all_score(evidence)
    reasons = [reason, f"catch_all_score:{score}"]
    if evidence.pattern:
        reasons.append(f"pattern_probability:{evidence.pattern:.2f}")
    if evidence.evidence:
        reasons.append(f"evidence_score:{evidence.evidence:.2f}")
    if evidence.delivered:
        reasons.append(f"delivered_recently:{evidence.delivered:.1f}")
    if evidence.employment_fresh:
        reasons.append("employment_fresh")
    if evidence.bounced:
        reasons.append("bounced_recently")
    status, sub_status = catch_all_band(score)
    return Verdict(status, sub_status, score, tuple(reasons))


def decide_verdict(facts: Facts) -> Verdict:
    if facts.syntax in {"EMAIL_MISSING", "INVALID_SYNTAX"}:
        return Verdict(Status.INVALID, "bad_syntax", 0, ("bad_syntax",))
    if facts.syntax != "SYNTAX_OK":
        return Verdict(Status.UNKNOWN, "cannot_verify", None, (facts.syntax.lower(),))
    if facts.suppressed:
        return Verdict(Status.DO_NOT_MAIL, "suppressed", None, ("suppressed",))
    if facts.did_you_mean:
        return Verdict(Status.RISKY, "possible_typo", 5, (f"possible_typo:{facts.did_you_mean}",))
    if facts.routing in NO_MAIL_HOST:
        return Verdict(Status.INVALID, "no_mail_host", 0, (facts.routing.lower(),))
    if facts.routing in TIMEOUT_ROUTING:
        return Verdict(Status.UNKNOWN, "timeout", None, (facts.routing.lower(),))
    if facts.routing not in ROUTABLE:
        reason = (facts.routing or "dns_unchecked").lower()
        return Verdict(Status.UNKNOWN, "cannot_verify", None, (reason,))

    mailbox = facts.mailbox
    if mailbox == MailboxEvidence.NOT_FOUND:
        return Verdict(Status.INVALID, "mailbox_not_found", 0, ("smtp_mailbox_not_found",))
    if mailbox == MailboxEvidence.DISABLED:
        return Verdict(Status.INVALID, "mailbox_disabled", 0, ("smtp_mailbox_disabled",))
    if facts.catch_all.bounced:
        # R9: a real bounce outweighs RCPT acceptance (some servers reject after DATA).
        return Verdict(Status.INVALID, "mailbox_not_found", 5, ("hard_bounce_history",))
    if facts.disposable:
        return Verdict(Status.RISKY, "disposable", 20, ("disposable_domain",))
    if mailbox == MailboxEvidence.ACCEPTED and facts.untrusted_provider:
        return Verdict(Status.UNKNOWN, "cannot_verify", None, ("provider_canary_drift",))
    if mailbox == MailboxEvidence.ACCEPTED:
        if facts.role:
            return Verdict(Status.RISKY, "role_based", 85, ("smtp_accepted", "role_address"))
        return Verdict(Status.VALID, "smtp_accepted", 95, ("smtp_accepted",))
    if mailbox == MailboxEvidence.CATCH_ALL:
        verdict = _catch_all_verdict(facts.catch_all, "random_address_accepted")
        if facts.role and verdict.status != Status.RISKY:
            return Verdict(Status.RISKY, "role_based", verdict.confidence, verdict.reasons)
        return verdict
    if mailbox == MailboxEvidence.QUOTA:
        return Verdict(Status.RISKY, "mailbox_full", 40, ("smtp_mailbox_full",))
    if facts.provider_accepts_all and mailbox == MailboxEvidence.UNCHECKED:
        # Spec 5.5: Yahoo/AOL accept every RCPT, so a probe proves nothing. Treat the
        # address as accept-all; the score comes only from non-SMTP evidence.
        verdict = _catch_all_verdict(facts.catch_all, "provider_anti_enumeration")
        return Verdict(
            Status.ACCEPT_ALL, "catch_all_medium_confidence", verdict.confidence, verdict.reasons
        )
    return Verdict(Status.UNKNOWN, UNKNOWN_MAILBOX.get(mailbox, "cannot_verify"), None, (
        mailbox.value.lower(),
    ))  # fmt: skip
