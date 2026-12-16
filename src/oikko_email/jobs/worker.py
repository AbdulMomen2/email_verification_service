"""Run queued local verification using the same engine as the CLI."""

import argparse
import csv
import logging
import os
import signal
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict
from functools import lru_cache
from io import BytesIO, TextIOWrapper
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from psycopg import Error

from oikko_email.campaigns.profile import profile_for_job
from oikko_email.campaigns.suppression import tenant_suppression
from oikko_email.jobs.bulk import PAGE_ROWS, BulkStore
from oikko_email.jobs.database import DatabaseSettings
from oikko_email.jobs.mailbox_retries import FIXTURE_ROUTE, RetryStore
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.webhooks import WebhookDispatcher, configured_destinations
from oikko_email.lists.report import verify_file
from oikko_email.saas.store import EVIDENCE_ROUTE, AppStore
from oikko_email.verification.address import inspect_address
from oikko_email.verification.local_smtp import fixture_server, probe_fixture, supports_fixture
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.risk import configured_catalog
from oikko_email.verification.routing import make_lookup
from oikko_email.workflow import apply_routing, assess_local, evaluate_address

logger = logging.getLogger(__name__)
DEFAULT_DNS_WORKERS = 8
DNS_ROWS_PER_WORKER = 16


def input_pages(
    job: dict, bulk: BulkStore, size: int | None, offset: int
) -> Iterator[list[tuple[int, str]]]:
    if job["bulk_mode"]:
        while offset < job["submitted_rows"]:
            rows = bulk.read_input(job["id"], offset, size)
            if not rows:
                raise ValueError("Bulk input is missing before the committed boundary")
            yield [(row["row_index"] + 2, row["email"]) for row in rows]
            offset += len(rows)
        return

    rows = enumerate(islice(standard_rows(job["input_csv"]), offset, None), offset + 2)
    while page := list(islice(rows, size or PAGE_ROWS)):
        yield page
        offset += len(page)
    if offset != job["submitted_rows"]:
        raise ValueError("CSV input size differs from the submitted row count")


def standard_rows(content: bytes) -> Iterator[str]:
    with TextIOWrapper(BytesIO(content), encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        if next(reader, None) != ["email"]:
            raise ValueError("Stored verification input must contain one email column")
        for row in reader:
            yield row[0] if row else ""


def process_checkpoints(
    job, store, profile, suppression, lookup, mailbox, route, stopped, slots, evidence_meta=None
):
    bulk = BulkStore(store)
    offset = job["processed_rows"]
    parse = lru_cache(maxsize=16_384)(inspect_address)
    size = slots * DNS_ROWS_PER_WORKER if job["dns_requested"] else None
    pool = ThreadPoolExecutor(max_workers=slots) if job["dns_requested"] else nullcontext()
    with pool as executor:
        for page in input_pages(job, bulk, size, offset):
            if stopped is not None and stopped.is_set():
                store.release(job)
                return
            local = [assess_local(parse(raw), suppression, profile) for _, raw in page]
            evidence = {}
            if lookup:
                domains = dict.fromkeys(
                    item.address.domain for item in local if item.allows_routing
                )
                resolve = executor.map if executor else map
                evidence = dict(zip(domains, resolve(lookup, domains), strict=True))
            records = []
            for (number, raw), item in zip(page, local, strict=True):
                decision = apply_routing(item, evidence.get(item.address.domain), mailbox)
                records.append(
                    {
                        "source_row": number,
                        "original_email": raw,
                        "normalized_email": item.address.normalized,
                        **asdict(decision),
                        **_evidence_fields(evidence_meta, item.address.normalized, decision),
                    }
                )
            if not bulk.checkpoint(job, offset, records, route):
                return
            offset += len(records)
    logger.info("verification_checkpointed_job_finished job=%s rows=%d", job["id"], offset)


def _evidence_fields(meta: dict | None, address: str | None, decision) -> dict:
    """Record where consulted mailbox evidence came from and when it expires."""
    if not meta or address is None or decision.mailbox_status == "MAILBOX_UNCHECKED":
        return {}
    record = meta.get(address)
    if record is None:
        return {}
    return {
        "mailbox_evidence_source": record["source"],
        "mailbox_evidence_vendor_status": record["vendor_status"],
        "mailbox_evidence_observed_at": record["observed_at"].isoformat(),
        "mailbox_evidence_expires_at": record["expires_at"].isoformat(),
    }


def load_evidence(store: JobStore, tenant: str) -> dict[str, dict]:
    """Latest unexpired imported mailbox evidence per address for one workspace."""
    with store.connect() as connection:
        rows = connection.execute(
            """SELECT DISTINCT ON (e.normalized_email) e.normalized_email, e.mailbox,
                   e.vendor_status, e.observed_at, e.expires_at, i.source
               FROM app_evidence e JOIN app_evidence_imports i ON i.id = e.import_id
               WHERE e.tenant = %s AND e.expires_at > now()
               ORDER BY e.normalized_email, e.observed_at DESC""",
            (tenant,),
        ).fetchall()
    return {row["normalized_email"]: row for row in rows}


def run_once(
    store: JobStore,
    fixture_port: int | None = None,
    stopped: Event | None = None,
    dns_workers: int = DEFAULT_DNS_WORKERS,
) -> bool:
    job = store.claim()
    if job is None:
        return False
    try:
        # Workspace entries and any operator file, read when the job starts.
        suppression = AppStore(store).suppression(job["tenant"])
        evidence = {} if fixture_port else load_evidence(store, job["tenant"])
    except (ValueError, OSError, csv.Error) as error:
        store.fail(job, "SUPPRESSION_UNAVAILABLE", retryable=isinstance(error, OSError))
        logger.error("verification_suppression_unavailable job=%s", job["id"])
        return True
    try:
        # Resolver configuration stays fixed. Dnspython shares the TTL cache across DNS threads.
        dns_lookup = make_lookup() if job["dns_requested"] else None

        def lookup(domain: str):
            if fixture_port and domain in {"fixture.example.org", "catchall.example.org"}:
                return "MX_PRESENT"
            return dns_lookup(domain) if dns_lookup else None

        @lru_cache(maxsize=16_384)
        def mailbox(address: str) -> MailboxEvidence:
            if fixture_port and supports_fixture(address):
                return probe_fixture(address, fixture_port)
            if address in evidence:
                return MailboxEvidence(evidence[address]["mailbox"])
            return MailboxEvidence.UNCHECKED

        profile = profile_for_job(job["profile"], job["campaign_rules_version"])
        route = FIXTURE_ROUTE if fixture_port else (EVIDENCE_ROUTE if evidence else None)
        routing = lookup if fixture_port or dns_lookup else None
        mailbox_check = mailbox if fixture_port or evidence else None
        if job["dns_requested"] and job["submitted_rows"] is None:
            total = sum(1 for _ in standard_rows(job["input_csv"]))
            if not store.record_submitted_rows(job, total):
                return True
            job["submitted_rows"] = total
        if job["bulk_mode"] or (job["dns_requested"] and job["submitted_rows"]):
            process_checkpoints(
                job,
                store,
                profile,
                suppression,
                routing,
                mailbox_check,
                route,
                stopped,
                dns_workers,
                evidence,
            )
            return True

        with TemporaryDirectory(prefix="oikko-job-") as directory:
            source = Path(directory) / "input.csv"
            source.write_bytes(job["input_csv"])
            output = Path(directory) / "report"
            counts = verify_file(
                source,
                "email",
                output,
                lookup=routing,
                mailbox_lookup=mailbox_check,
                suppression=suppression,
                profile=profile,
            )
            committed = store.commit_report(job, output / "full.jsonl", counts, route)
            logger.info("verification_job_finished job=%s committed=%s", job["id"], committed)
    except (ValueError, csv.Error):
        store.fail(job, "INVALID_INPUT", retryable=False)
        logger.warning("verification_job_invalid_input job=%s", job["id"])
    except (KeyError, Error, OSError, RuntimeError) as error:
        store.fail(job, "PROCESSING_FAILED", retryable=True)
        logger.error("verification_job_failed job=%s type=%s", job["id"], type(error).__name__)
    return True


def run_fixture_retry(store: JobStore, port: int) -> bool:
    retries = RetryStore(store)
    claim = retries.claim(FIXTURE_ROUTE)
    if claim is None:
        return False
    try:
        suppression = tenant_suppression(claim["tenant"])
        recipient = claim["recipient"]
        if not supports_fixture(recipient):
            retries.finish(claim, None, "ROUTE_SCOPE_MISMATCH")
            return True
        decision = evaluate_address(
            inspect_address(recipient),
            lambda _: "MX_PRESENT",
            suppression,
            lambda address: probe_fixture(address, port),
            profile_for_job(claim["profile"], claim["campaign_rules_version"]),
        )
        code = decision.mailbox_status
        if code == "MAILBOX_UNCHECKED":
            code = decision.verification_substatus
        retries.finish(claim, asdict(decision), code)
    except (ValueError, OSError, csv.Error):
        retries.finish(claim, None, "ADAPTER_UNAVAILABLE")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--migrate", action="store_true")
    modes.add_argument("--once", action="store_true")
    modes.add_argument("--purge-expired", action="store_true")
    modes.add_argument("--deliver-webhooks", action="store_true")
    parser.add_argument(
        "--local-smtp-fixture",
        action="store_true",
        help="Enable only the built-in synthetic SMTP mailbox route on loopback",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        settings = DatabaseSettings.from_environment()
        if settings is None:
            parser.error("Set OIKKO_JOBS_DSN or configure the hosted database")
        store = JobStore.from_settings(settings)
    except ValueError:
        parser.error("Invalid job database, retention, or region configuration")
    try:
        dns_workers = int(os.getenv("OIKKO_JOB_DNS_WORKERS", str(DEFAULT_DNS_WORKERS)))
        if not 1 <= dns_workers <= 32:
            raise ValueError
    except ValueError:
        parser.error("OIKKO_JOB_DNS_WORKERS must be an integer between 1 and 32")
    dispatcher = None
    if args.deliver_webhooks:
        try:
            destinations = configured_destinations()
        except ValueError:
            parser.error("Invalid OIKKO_WEBHOOK_DESTINATIONS configuration")
        if not destinations:
            parser.error("Configure at least one webhook destination")
        if any(not store.deployment.allows_tenant(tenant) for tenant in destinations):
            parser.error("Webhook tenant is outside this deployment region")
        dispatcher = WebhookDispatcher(store, destinations)
    if not args.migrate and not args.purge_expired:
        try:
            configured_catalog()
        except ValueError as error:
            parser.error(str(error))
    try:
        if args.migrate:
            store.migrate()
            return
        if args.purge_expired:
            logger.info("verification_retention_purged jobs=%d", store.purge_expired())
            return
        if args.once:
            store.purge_expired()
            with _fixture(args.local_smtp_fixture) as port:
                if port:
                    run_fixture_retry(store, port)
                run_once(store, port, dns_workers=dns_workers)
            return
    except Error as error:
        parser.exit(1, f"Job database unavailable ({type(error).__name__}).\n")
    stopped = Event()

    def stop(*_):
        stopped.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with _fixture(args.local_smtp_fixture) as port:
        next_purge = 0.0
        while not stopped.is_set():
            try:
                if dispatcher is not None:
                    if not dispatcher.run_once():
                        stopped.wait(1)
                    continue
                if monotonic() >= next_purge:
                    count = store.purge_expired()
                    if count:
                        logger.info("verification_retention_purged jobs=%d", count)
                    next_purge = monotonic() + (0 if count == 100 else 30)
                retried = run_fixture_retry(store, port) if port else False
                if not run_once(store, port, stopped, dns_workers) and not retried:
                    stopped.wait(1)
            except Error as error:
                logger.error("job_database_unavailable type=%s", type(error).__name__)
                stopped.wait(3)


def _fixture(enabled: bool):
    return (
        fixture_server(advertise_smtputf8=True, accept_after_greylist=True)
        if enabled
        else nullcontext(None)
    )


if __name__ == "__main__":
    main()
