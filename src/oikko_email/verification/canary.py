"""Provider canaries (spec PROV-2): is a provider still honest with our probe IP?

Operators list known-valid and known-invalid addresses per provider. When a
known-invalid address is accepted, accepts from that provider mean nothing, so the
verifier stops reporting them as valid until a later run is clean again.
"""

from dataclasses import dataclass

from oikko_email.verification.engine import Verifier
from oikko_email.verification.verdict import Status

ACCEPTED = frozenset({250, 251})


@dataclass(frozen=True)
class CanaryReport:
    """`status`: ok, drifted, no_answer or misconfigured. `detail` never names addresses."""

    provider: str
    status: str
    detail: str


def check_set(verifier: Verifier, canary: dict) -> CanaryReport:
    """`verifier` must have a fresh cache, so every run really asks the server."""
    provider = canary.get("provider", "")
    good = list(canary.get("known_valid", ()))
    bad = list(canary.get("known_invalid", ()))
    if not provider or not bad:
        return CanaryReport(provider, "misconfigured", "needs a provider and known_invalid")
    results = verifier.verify_many(good + bad)
    classes = {result.provider_class for result in results if result.provider_class}
    if classes - {provider}:
        return CanaryReport(
            provider, "misconfigured", f"addresses are hosted by {', '.join(sorted(classes))}"
        )
    valid, invalid = results[: len(good)], results[len(good) :]
    accepted = sum(1 for result in invalid if result.smtp_code in ACCEPTED)
    if accepted:
        return CanaryReport(
            provider, "drifted", f"{accepted} of {len(bad)} known-invalid addresses were accepted"
        )
    rejected = sum(1 for result in valid if result.status == Status.INVALID)
    answered = sum(1 for result in invalid if result.status == Status.INVALID)
    if answered < len(bad):
        return CanaryReport(provider, "no_answer", f"{answered} of {len(bad)} answers")
    if rejected:
        return CanaryReport(
            provider, "ok", f"honest about unknown users, but rejected {rejected} known-valid"
        )
    return CanaryReport(provider, "ok", "known-invalid addresses were rejected")
