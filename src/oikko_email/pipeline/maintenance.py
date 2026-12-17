"""Periodic work, run by whichever list worker gets there first: canaries and cleanup."""

import logging
from dataclasses import asdict
from datetime import UTC, datetime

from oikko_email import settings
from oikko_email.saas.health_store import HealthStore
from oikko_email.saas.learning_store import ProviderDays
from oikko_email.saas.verification_store import claim_task, purge
from oikko_email.verification.canary import check_set

logger = logging.getLogger(__name__)


def run_canaries(services) -> list:
    sets = settings.get("canaries.set", [])
    store = services.canaries()
    if store is None:
        return []
    store.keep_only([item.get("provider", "") for item in sets])
    reports = []
    for item in sets:
        report = check_set(services.canary_verifier(), item)
        reports.append(report)
        if store.save(report):
            logger.error("provider_canary_drift provider=%s", report.provider)
        elif report.status != "ok":
            logger.warning("provider_canary provider=%s status=%s", report.provider, report.status)
    services.refresh_trust()
    return reports


CANARY_CHECK = {"ok": "pass", "drifted": "fail", "misconfigured": "warn"}


def run_health(services, trigger: str) -> None:
    """Every probe check and canary once, kept as one run."""
    started = datetime.now(UTC)
    reports = run_canaries(services) if services.mode != "offline" else []
    report = services.health(max_age_s=0)
    checks = [asdict(check) for check in report.checks] + [
        {
            "name": f"canary:{item.provider}",
            "status": CANARY_CHECK.get(item.status, "unknown"),
            "detail": item.detail,
        }
        for item in reports
    ]
    checks += [
        {"name": f"honesty:{drift.provider}", "status": "fail", "detail": drift.detail}
        for drift in ProviderDays(services.store).drifted()
    ]
    HealthStore(services.store).save(trigger, services.mode, report.ready, checks, started)


def run_maintenance(services) -> None:
    if services.store is None:
        return
    if claim_task(services.store, "purge", 3600):
        purge(services.store, settings.get("retention.history_months", 18))
    if services.mode != "offline":
        if claim_task(services.store, "health", settings.get("canaries.interval_min") * 60):
            run_health(services, "schedule")
