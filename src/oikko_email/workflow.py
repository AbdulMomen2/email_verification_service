"""Coordinate local rules and optional evidence providers."""

from dataclasses import dataclass
from datetime import UTC, datetime

from oikko_email.campaigns.decision import Decision, decide
from oikko_email.campaigns.profile import PROFILES, Profile
from oikko_email.campaigns.suppression import Suppression
from oikko_email.verification.address import Address
from oikko_email.verification.domain_signals import DomainSignal, assess_domain
from oikko_email.verification.mailbox import MailboxEvidence, MailboxLookup
from oikko_email.verification.risk import Intelligence, assess_intelligence, configured_catalog
from oikko_email.verification.routing import RoutingEvidence, RoutingLookup

ROUTABLE = frozenset({"MX_PRESENT", "IMPLICIT_MX"})


@dataclass(frozen=True)
class Assessment:
    address: Address
    suppression_match: str | None
    profile: Profile
    signal: DomainSignal
    intelligence: Intelligence
    local: Decision

    @property
    def allows_routing(self) -> bool:
        return bool(
            self.address.domain
            and self.local.campaign_decision != "REJECT"
            and not self.signal.did_you_mean
            and self.signal.category != "PRIVACY_RELAY"
        )

    def with_evidence(self, routing, mailbox=MailboxEvidence.UNCHECKED) -> Decision:
        if routing is None and mailbox == MailboxEvidence.UNCHECKED:
            return self.local
        return decide(
            self.address,
            routing,
            self.suppression_match,
            mailbox,
            self.profile,
            self.signal,
            self.intelligence,
        )


def assess_local(address: Address, suppression: Suppression | None, profile: Profile) -> Assessment:
    match = suppression.match(address) if suppression else None
    signal = assess_domain(address)
    intelligence = assess_intelligence(address, datetime.now(UTC), configured_catalog())
    local = decide(
        address, None, match, profile=profile, domain_signal=signal, intelligence=intelligence
    )
    return Assessment(address, match, profile, signal, intelligence, local)


def evaluate_address(
    address: Address,
    lookup: RoutingLookup | None,
    suppression: Suppression | None,
    mailbox_lookup: MailboxLookup | None = None,
    profile: Profile = PROFILES["conservative"],
) -> Decision:
    assessment = assess_local(address, suppression, profile)
    if not assessment.allows_routing:
        return assessment.local
    routing = lookup(address.domain) if lookup and address.domain else None
    return apply_routing(assessment, routing, mailbox_lookup)


def apply_routing(
    assessment: Assessment,
    routing: RoutingEvidence | str | None,
    mailbox_lookup: MailboxLookup | None,
) -> Decision:
    if not assessment.allows_routing:
        return assessment.local
    address = assessment.address
    mailbox = MailboxEvidence.UNCHECKED
    status = routing.status if isinstance(routing, RoutingEvidence) else routing
    if (
        mailbox_lookup
        and status in ROUTABLE
        and address.normalized
        and not assessment.suppression_match
    ):
        mailbox = mailbox_lookup(address.normalized)
    return assessment.with_evidence(routing, mailbox)
