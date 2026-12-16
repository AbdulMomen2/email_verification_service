"""Periodic work, run by whichever list worker gets there first: canaries and cleanup."""

import logging

from oikko_email import settings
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


def run_maintenance(services) -> None:
    if services.store is None:
        return
    if claim_task(services.store, "purge", 3600):
        purge(services.store, settings.get("retention.history_months", 18))
    if services.mode != "offline" and settings.get("canaries.set"):
        if claim_task(services.store, "canaries", settings.get("canaries.interval_min") * 60):
            run_canaries(services)
