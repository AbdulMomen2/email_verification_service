"""Single release gate applied whenever a Target leaves the system.

A persisted TARGET is a historical decision. Release re-checks the facts that
can change after the decision: current suppression, required routing, mailbox
evidence freshness, and evidence provenance. The gate never rewrites the
recorded evidence; it returns a separate release status and reasons.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from oikko_email.campaigns.decision import ROUTABLE
from oikko_email.campaigns.suppression import Suppression
from oikko_email.verification.address import inspect_address

RELEASE_RULES_VERSION = "release-v2"
SYNTHETIC_ROUTE_PREFIX = "synthetic-"


@dataclass(frozen=True)
class ReleaseDecision:
    released: bool
    reasons: tuple[str, ...]

    @property
    def status(self) -> str:
        return "RELEASABLE" if self.released else "HELD"


def gate(
    record: Mapping,
    suppression: Suppression | None,
    *,
    now: datetime,
    evidence_route: str | None = None,
) -> ReleaseDecision:
    """Return whether a recorded row may be released as a campaign Target now.

    `suppression` must be the tenant's list loaded at release time. Callers that
    cannot load it must refuse the release instead of passing None.
    """
    reasons: list[str] = []
    if record.get("campaign_decision") != "TARGET":
        reasons.append("NOT_TARGET")
    if record.get("routing_status") not in ROUTABLE:
        reasons.append("ROUTING_REQUIRED_FOR_TARGET")
    if record.get("mailbox_status") != "MAILBOX_ACCEPTED":
        reasons.append("MAILBOX_EVIDENCE_REQUIRED")
    expires = record.get("mailbox_evidence_expires_at")
    if expires is not None and _parse_time(expires) <= now:
        reasons.append("MAILBOX_EVIDENCE_EXPIRED")
    if is_synthetic(evidence_route):
        reasons.append("SYNTHETIC_EVIDENCE")
    normalized = record.get("normalized_email")
    if normalized is None:
        reasons.append("ADDRESS_UNAVAILABLE")
    elif suppression is not None:
        match = suppression.match(inspect_address(normalized))
        if match:
            reasons.append(match)
    return ReleaseDecision(not reasons, tuple(reasons))


def eligibility(
    record: Mapping,
    *,
    contact: Mapping | None,
    evidence: Mapping | None,
    suppression: Suppression | None,
    now: datetime,
    evidence_route: str | None = None,
    run_policy_version: str | None = None,
    pinned_policy_version: str | None = None,
) -> ReleaseDecision:
    """The one check every exit path uses: preview, wave creation, approval and download.

    `record` is the recorded run row. `contact` is the contact as it is now, and
    `evidence` is the newest live mailbox evidence row for the recorded address.
    Release requires all three to still agree with the recorded decision.
    """
    reasons = list(gate(record, suppression, now=now, evidence_route=evidence_route).reasons)
    if contact is None:
        reasons.append("CONTACT_DELETED")
    elif contact.get("normalized_email") != record.get("normalized_email"):
        reasons.append("ADDRESS_CHANGED_SINCE_RUN")
    if evidence is None:
        reasons.append("MAILBOX_EVIDENCE_REVOKED")
    elif evidence.get("mailbox") != "MAILBOX_ACCEPTED":
        reasons.append("MAILBOX_EVIDENCE_CHANGED")
    elif _parse_time(evidence["expires_at"]) <= now and "MAILBOX_EVIDENCE_EXPIRED" not in reasons:
        reasons.append("MAILBOX_EVIDENCE_EXPIRED")
    if pinned_policy_version and run_policy_version != pinned_policy_version:
        reasons.append("POLICY_VERSION_MISMATCH")
    return ReleaseDecision(not reasons, tuple(dict.fromkeys(reasons)))


FIRST_WAVE_MAX = 50
GROWTH = 2
WAVE_MAX = 1000
OPEN_WAVES = frozenset({"READY", "APPROVED", "SENT"})


def max_wave(waves: Sequence[Mapping]) -> int:
    """Largest wave allowed next: 50 first, then twice the last reconciled wave."""
    reconciled = [wave for wave in waves if wave["status"] == "RECONCILED"]
    if not reconciled:
        return FIRST_WAVE_MAX
    last = max(reconciled, key=lambda wave: wave["wave"])
    return min(WAVE_MAX, max(FIRST_WAVE_MAX, GROWTH * last["row_count"]))


def release_blockers(
    campaign: Mapping,
    waves: Sequence[Mapping],
    stop_reasons: Sequence[str],
    checklist: Sequence[Mapping],
    limit: int | None = None,
    *,
    run_degraded: bool = False,
) -> list[str]:
    """Campaign-level conditions that refuse a new wave. Empty means a wave may be prepared."""
    blockers = []
    if campaign["status"] == "PAUSED":
        blockers.append("CAMPAIGN_PAUSED")
    if campaign["status"] == "COMPLETED":
        blockers.append("CAMPAIGN_COMPLETED")
    if not campaign.get("setup_approved_at") or any(item["state"] != "done" for item in checklist):
        blockers.append("SETUP_NOT_APPROVED")
    if any(wave["status"] in OPEN_WAVES for wave in waves):
        blockers.append("PRIOR_WAVE_UNRESOLVED")
    if run_degraded:
        blockers.append("RUN_DEGRADED")
    blockers.extend(f"STOP_RULE:{reason}" for reason in stop_reasons)
    if limit is not None and limit > max_wave(waves):
        blockers.append("WAVE_LIMIT_EXCEEDED")
    return blockers


DEGRADED_SHARE = 0.05


def is_degraded(transient: int, total: int) -> bool:
    """A run whose temporary DNS failures exceed 5% of rows is not a fair basis for release."""
    return bool(total) and transient / total > DEGRADED_SHARE


def is_synthetic(route: str | None) -> bool:
    return bool(route and route.startswith(SYNTHETIC_ROUTE_PREFIX))


def _parse_time(value: str | datetime) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)
