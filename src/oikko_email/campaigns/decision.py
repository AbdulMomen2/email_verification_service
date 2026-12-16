"""Conservative decisions derived from address evidence."""

from dataclasses import dataclass

from oikko_email.campaigns.profile import (
    PROFILES,
    CampaignFit,
    Profile,
    campaign_fit,
    classify,
    targetability,
)
from oikko_email.verification.address import Address
from oikko_email.verification.domain_signals import DomainSignal, assess_domain
from oikko_email.verification.mailbox import RETRYABLE_MAILBOX, MailboxEvidence
from oikko_email.verification.risk import (
    MAILBOX_CONFIDENCE,
    MODEL_VERSION,
    Intelligence,
    Signal,
    sender_risk_score,
)
from oikko_email.verification.routing import RETRYABLE_ROUTING, RoutingEvidence

ROUTABLE = frozenset({"MX_PRESENT", "IMPLICIT_MX"})
HARD_DNS_REJECTIONS = frozenset({"DOMAIN_NOT_FOUND", "NULL_MX", "NO_MAIL_SERVER"})
NO_INTELLIGENCE = Intelligence("UNKNOWN", ())


@dataclass(frozen=True)
class Decision:
    verification_status: str
    campaign_decision: str
    recommended_action: str
    reason_codes: tuple[str, ...]
    campaign_rules_version: str
    email_type: str
    targetability_score: int
    domain_category: str
    did_you_mean: str | None
    domain_dataset_version: str | None
    requires_smtputf8: bool
    routing_status: str | None
    dns: RoutingEvidence | None
    verification_substatus: str
    mailbox_status: str
    mailbox_confidence_score: int | None
    sender_risk_score: int | None
    spam_trap_status: str
    score_model_version: str
    risk_signals: tuple[Signal, ...]
    score_inputs: tuple[str, ...]
    campaign_fit_breakdown: CampaignFit | None = None


def decide(
    address: Address,
    routing: RoutingEvidence | str | None,
    suppression_reason: str | None = None,
    mailbox: MailboxEvidence = MailboxEvidence.UNCHECKED,
    profile: Profile = PROFILES["conservative"],
    domain_signal: DomainSignal | None = None,
    intelligence: Intelligence = NO_INTELLIGENCE,
) -> Decision:
    dns = routing if isinstance(routing, RoutingEvidence) else None
    routing_status = dns.status if dns is not None else routing
    signal = domain_signal or assess_domain(address)
    email_type = classify(address, signal)
    fit = (
        campaign_fit(email_type, signal.category, profile)
        if profile.independent_fit and address.normalized
        else None
    )

    def result(status: str, decision: str, action: str, codes: tuple[str, ...]) -> Decision:
        if profile.independent_fit:
            score = fit.score if fit is not None else 0
        else:
            score = 0 if decision == "REJECT" else targetability(email_type, status)
        substatus = (
            mailbox.value
            if mailbox != MailboxEvidence.UNCHECKED
            else routing_status
            or next((code for code in reversed(codes) if code not in _POLICY_CODES), codes[-1])
        )
        score_inputs = tuple(dict.fromkeys((*codes, *(item.code for item in intelligence.signals))))
        return Decision(
            status,
            decision,
            action,
            codes,
            profile.version,
            email_type,
            score,
            signal.category,
            signal.did_you_mean,
            signal.dataset_version,
            address.requires_smtputf8,
            routing_status,
            dns,
            substatus,
            mailbox.value,
            MAILBOX_CONFIDENCE.get(mailbox),
            sender_risk_score(intelligence, codes),
            intelligence.trap,
            MODEL_VERSION,
            intelligence.signals,
            score_inputs,
            fit,
        )

    if suppression_reason:
        return result("UNKNOWN", "REJECT", "DO_NOT_SEND", (address.reason, suppression_reason))
    if address.reason == "DOMAIN_LITERAL_UNSUPPORTED":
        return result("UNKNOWN", "REVIEW", "REVIEW", (address.reason,))
    reasons = (address.reason,) if routing_status is None else (address.reason, routing_status)
    if address.normalized is None or routing_status in HARD_DNS_REJECTIONS:
        return result("INVALID", "REJECT", "DO_NOT_SEND", reasons)

    strong = tuple(item.code for item in intelligence.signals if item.points == 100)
    if strong:
        return result("UNKNOWN", "REJECT", "DO_NOT_SEND", (*reasons, *strong))
    if signal.category == "DISPOSABLE":
        return result("UNKNOWN", "REJECT", "DO_NOT_SEND", (*reasons, "DISPOSABLE_DOMAIN"))
    if email_type == "SYSTEM_ROLE":
        return result("UNKNOWN", "REJECT", "DO_NOT_SEND", (*reasons, "SYSTEM_ROLE_ADDRESS"))
    if signal.did_you_mean:
        return result("UNKNOWN", "REVIEW", "REVIEW", (*reasons, "DOMAIN_TYPO_SUGGESTION"))
    if signal.category == "PRIVACY_RELAY":
        return result("UNKNOWN", "REVIEW", "REVIEW", (*reasons, "PRIVACY_RELAY_DOMAIN"))

    if address.requires_smtputf8:
        reasons = (*reasons, "SMTPUTF8_REQUIRED")
    reasons = (*reasons, mailbox.value)
    if mailbox == MailboxEvidence.NOT_FOUND:
        return result("INVALID", "REJECT", "DO_NOT_SEND", reasons)
    if mailbox == MailboxEvidence.ACCEPTED:
        # Keep the observed acceptance, but never target without a usable current route.
        if routing_status not in ROUTABLE:
            return result("VALID", "REVIEW", "REVIEW", (*reasons, "ROUTING_REQUIRED_FOR_TARGET"))
        if any(item.points >= 15 for item in intelligence.signals):
            return result("VALID", "REVIEW", "REVIEW", (*reasons, "DOMAIN_RISK_REVIEW"))
        if signal.category == "FREE_PROVIDER" and not profile.allow_free_email:
            return result("VALID", "REVIEW", "REVIEW", (*reasons, "PROFILE_FREE_EMAIL"))
        if email_type.endswith("_ROLE") and not profile.allow_role_based:
            return result("VALID", "REVIEW", "REVIEW", (*reasons, "PROFILE_ROLE_ADDRESS"))
        fit_score = fit.score if fit is not None else targetability(email_type, "VALID")
        if fit_score < profile.minimum_score:
            return result("VALID", "REVIEW", "REVIEW", (*reasons, "BELOW_MINIMUM_SCORE"))
        return result("VALID", "TARGET", "SEND", reasons)
    if mailbox == MailboxEvidence.CATCH_ALL:
        return result("ACCEPT_ALL", "REVIEW", "REVIEW", reasons)
    if profile.independent_fit and mailbox == MailboxEvidence.UNCHECKED:
        reasons = (*reasons[:-1], "MAILBOX_EVIDENCE_REQUIRED", mailbox.value)
    action = (
        "RETRY_LATER"
        if routing_status in RETRYABLE_ROUTING or mailbox in RETRYABLE_MAILBOX
        else "REVIEW"
    )
    return result("UNKNOWN", "REVIEW", action, reasons)


_POLICY_CODES = frozenset({"MAILBOX_UNCHECKED", "MAILBOX_EVIDENCE_REQUIRED"})
