"""Versioned campaign policy and explainable fit scoring."""

from dataclasses import dataclass

from oikko_email.verification.address import Address
from oikko_email.verification.domain_signals import DomainSignal, assess_domain

DEPARTMENT_ROLES = frozenset({"sales", "support", "billing", "marketing", "dispatch", "careers"})
GENERIC_ROLES = frozenset({"info", "contact", "admin", "hello", "office", "enquiries"})
SYSTEM_ROLES = frozenset(
    {
        "abuse",
        "postmaster",
        "mailer-daemon",
        "hostmaster",
        "webmaster",
        "security",
        "noreply",
        "no-reply",
        "donotreply",
        "do-not-reply",
        "bounce",
        "bounces",
    }
)
EXECUTIVE_ROLES = frozenset({"ceo", "owner", "founder"})


@dataclass(frozen=True)
class Profile:
    name: str
    version: str
    minimum_score: int
    allow_free_email: bool = False
    allow_role_based: bool = False
    independent_fit: bool = True


PROFILES = {
    "conservative": Profile("conservative", "conservative-v7", 75),
    "business-roles": Profile("business-roles", "business-roles-v4", 60, allow_role_based=True),
    # Logistics prospecting: role inboxes and owner-operator free-provider addresses are normal.
    "logistics-outreach": Profile(
        "logistics-outreach",
        "logistics-outreach-v1",
        60,
        allow_free_email=True,
        allow_role_based=True,
    ),
}
LEGACY_PROFILES = {
    "conservative": Profile("conservative", "conservative-v6", 75, independent_fit=False),
    "business-roles": Profile(
        "business-roles", "business-roles-v3", 60, allow_role_based=True, independent_fit=False
    ),
}


def profile_for_job(name: str, version: str | None) -> Profile:
    legacy = LEGACY_PROFILES.get(name)
    current = PROFILES[name]
    if legacy is not None and version in (None, legacy.version):
        return legacy
    if version == current.version:
        return current
    raise KeyError("Unknown saved campaign rules version")


@dataclass(frozen=True)
class FitAdjustment:
    code: str
    points: int


@dataclass(frozen=True)
class CampaignFit:
    baseline: int
    minimum: int
    adjustments: tuple[FitAdjustment, ...]

    @property
    def score(self) -> int:
        return max(0, self.baseline + sum(item.points for item in self.adjustments))


def campaign_fit(email_type: str, category: str, profile: Profile) -> CampaignFit:
    adjustments = []
    if category == "FREE_PROVIDER":
        adjustments.append(FitAdjustment("FREE_PROVIDER", -40))
    if category == "PRIVACY_RELAY":
        adjustments.append(FitAdjustment("PRIVACY_RELAY", -25))
    if email_type == "GENERIC_ROLE":
        adjustments.append(FitAdjustment("GENERIC_ROLE", -35 if profile.allow_role_based else -50))
    if email_type == "DEPARTMENT_ROLE":
        adjustments.append(FitAdjustment("DEPARTMENT_ROLE", -35))
    return CampaignFit(100, profile.minimum_score, tuple(adjustments))


def classify(address: Address, signal: DomainSignal | None = None) -> str:
    if not address.normalized:
        return "UNKNOWN"
    local = address.normalized.rsplit("@", 1)[0].casefold().split("+", 1)[0]
    if local in SYSTEM_ROLES:
        return "SYSTEM_ROLE"
    if local in EXECUTIVE_ROLES:
        return "EXECUTIVE_ROLE"
    if local in DEPARTMENT_ROLES:
        return "DEPARTMENT_ROLE"
    if local in GENERIC_ROLES:
        return "GENERIC_ROLE"
    category = (signal or assess_domain(address)).category
    return category if category != "UNLISTED" else "UNKNOWN"


def targetability(email_type: str, status: str) -> int:
    penalties = {
        "FREE_PROVIDER": 40,
        "GENERIC_ROLE": 50,
        "DEPARTMENT_ROLE": 35,
        "PRIVACY_RELAY": 25,
    }
    evidence_penalty = {"UNKNOWN": 30, "ACCEPT_ALL": 25, "VALID": 0}
    if status == "INVALID":
        return 0
    return max(0, 100 - penalties.get(email_type, 0) - evidence_penalty[status])
