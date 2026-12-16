"""Domain-level recheck of temporary DNS failures in a completed run (PRD R2.2).

Only rows whose routing failed transiently are rechecked; stable negatives are never
queried again. Each domain is looked up once per attempt, with bounded concurrency and
exponential backoff with jitter. Recovered rows are re-decided through the same path the
worker uses, so a rechecked row is indistinguishable from a freshly verified one.
"""

import json
import logging
import random
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from uuid import UUID

from oikko_email.campaigns.profile import profile_for_job
from oikko_email.jobs.mailbox_retries import RetryStore
from oikko_email.jobs.store import JobStore
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.routing import RETRYABLE_ROUTING, RoutingEvidence
from oikko_email.workflow import apply_routing, assess_local

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
CONCURRENCY = 4
BASE_DELAY_SECONDS = 0.5
EXHAUSTED = "RETRY_EXHAUSTED"
TRANSIENT = frozenset(str(status) for status in RETRYABLE_ROUTING)


class RecheckUnavailable(Exception):
    """The run cannot be rechecked in its current state."""


def _status(result) -> str | None:
    return str(result.status) if isinstance(result, RoutingEvidence) else result


def resolve_with_retries(
    domains: Iterable[str],
    lookup: Callable[[str], RoutingEvidence | str | None],
    *,
    attempts: int = MAX_ATTEMPTS,
    concurrency: int = CONCURRENCY,
    base_delay: float = BASE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[], float] = random.random,
) -> dict[str, tuple[RoutingEvidence | str | None, int]]:
    """Return {domain: (last result, attempts used)}. Transient results are retried."""

    def resolve(domain: str):
        result = None
        for attempt in range(1, attempts + 1):
            result = lookup(domain)
            if _status(result) not in TRANSIENT:
                return result, attempt
            if attempt < attempts:
                sleep(base_delay * 2 ** (attempt - 1) * (1 + jitter()))
        return result, attempts

    domains = list(dict.fromkeys(domains))
    if not domains:
        return {}
    with ThreadPoolExecutor(max_workers=max(1, min(concurrency, len(domains)))) as pool:
        return dict(zip(domains, pool.map(resolve, domains), strict=True))


def recheck_run(
    store: JobStore,
    tenant: str,
    job_id: UUID,
    lookup: Callable[[str], RoutingEvidence | str | None],
    *,
    suppression,
    evidence: dict[str, dict],
    **retry_options,
) -> dict:
    """Recheck transient DNS rows of one completed run and re-decide recovered rows."""
    from oikko_email.jobs.worker import _evidence_fields  # the worker imports this module's peers

    with store.connect() as connection:
        job = connection.execute(
            """SELECT id, state, profile, campaign_rules_version FROM verification_jobs
               WHERE tenant = %s AND id = %s""",
            (tenant, job_id),
        ).fetchone()
        if job is None:
            raise LookupError(job_id)
        if job["state"] != "COMPLETED":
            raise RecheckUnavailable("Wait for the run to complete before rechecking DNS")
        rows = connection.execute(
            """SELECT source_row, payload FROM verification_job_rows
               WHERE job_id = %s AND payload->>'routing_status' = ANY(%s)""",
            (job_id, list(TRANSIENT)),
        ).fetchall()
    by_domain: dict[str, list[dict]] = {}
    for row in rows:
        address = inspect_address(
            row["payload"].get("original_email") or row["payload"].get("normalized_email") or ""
        )
        if address.domain:
            by_domain.setdefault(address.domain, []).append({**row, "address": address})
    results = resolve_with_retries(by_domain, lookup, **retry_options)
    profile = profile_for_job(job["profile"], job["campaign_rules_version"])

    def mailbox(normalized: str) -> MailboxEvidence:
        record = evidence.get(normalized)
        return MailboxEvidence(record["mailbox"]) if record else MailboxEvidence.UNCHECKED

    outcome = Counter()
    statuses = Counter()
    with store.connect() as connection:
        for domain, domain_rows in by_domain.items():
            result, attempts = results[domain]
            status = _status(result)
            if status in TRANSIENT:
                outcome["exhausted_domains"] += 1
                outcome["exhausted_rows"] += len(domain_rows)
                for row in domain_rows:
                    connection.execute(
                        """UPDATE verification_job_rows SET payload = payload || %s::jsonb
                           WHERE job_id = %s AND source_row = %s""",
                        (
                            json.dumps(
                                {"routing_retry_state": EXHAUSTED, "routing_attempts": attempts}
                            ),
                            job_id,
                            row["source_row"],
                        ),
                    )
                continue
            outcome["recovered_domains"] += 1
            statuses[status or "NONE"] += 1
            for row in domain_rows:
                item = assess_local(row["address"], suppression, profile)
                decision = apply_routing(item, result, mailbox if evidence else None)
                update = {
                    **asdict(decision),
                    **_evidence_fields(evidence, item.address.normalized, decision),
                    "routing_retry_state": "RECOVERED",
                    "routing_attempts": attempts,
                }
                connection.execute(
                    """UPDATE verification_job_rows SET payload = payload || %s::jsonb,
                       decision = %s WHERE job_id = %s AND source_row = %s""",
                    (
                        json.dumps(update, default=str),
                        decision.campaign_decision,
                        job_id,
                        row["source_row"],
                    ),
                )
                outcome["recovered_rows"] += 1
                outcome[f"now_{decision.campaign_decision.lower()}"] += 1
        if rows:
            RetryStore._refresh_counts(connection, job_id)
    logger.info(
        "dns_recheck job=%s domains=%d recovered=%d exhausted=%d",
        job_id,
        len(by_domain),
        outcome["recovered_domains"],
        outcome["exhausted_domains"],
    )
    return {
        "domains_checked": len(by_domain),
        "rows_checked": sum(len(items) for items in by_domain.values()),
        "recovered_domains": outcome["recovered_domains"],
        "recovered_rows": outcome["recovered_rows"],
        "exhausted_domains": outcome["exhausted_domains"],
        "exhausted_rows": outcome["exhausted_rows"],
        "new_routing": dict(statuses),
        "now_target": outcome["now_target"],
        "now_review": outcome["now_review"],
        "now_reject": outcome["now_reject"],
    }
