"""Process list jobs: verify, find, or find where the email is missing.

Rows are processed in chunks. Each chunk's results and the progress counter are
committed together, so a worker that stops mid-job resumes at the next chunk.
Each unanswered row then follows the retry schedule of its failure type (spec 5.4);
the job completes when no row is waiting for another check.
"""

import logging
import os
import socket
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from oikko_email.finder.engine import PersonQuery, known_pairs, namesakes
from oikko_email.ingest import Mapping, read_table, records
from oikko_email.pipeline.store import LEASE, ListStore
from oikko_email.verification.retry import next_retry, settled

logger = logging.getLogger(__name__)
# Rows due within this window are checked together, so one session serves a domain.
RETRY_WINDOW = timedelta(minutes=2)
CHUNK = int(os.getenv("OIKKO_LIST_CHUNK", "25"))


def mapping_from_job(columns: list[str], stored: dict) -> Mapping:
    return Mapping.from_columns(columns, {name: value for name, value in stored.items()})


EXTRA_KEYS = ("title", "country", "company_size", "industry", "linkedin_url", "phone")


def _query(values: dict[str, str]) -> PersonQuery:
    return PersonQuery(
        full_name=values.get("full_name", ""),
        first_name=values.get("first_name", ""),
        last_name=values.get("last_name", ""),
        middle_name=values.get("middle_name", ""),
        alias=values.get("alias", ""),
        domain=values.get("domain", ""),
        website=values.get("website", ""),
        company=values.get("company", ""),
        email=values.get("email", ""),
        extra={key: values[key] for key in EXTRA_KEYS if values.get(key)},
    )


def handle_chunk(
    job_type: str,
    chunk,
    verifier,
    finder,
    pairs,
    max_age_days: float | None = None,
    shared: frozenset[int] | set[int] = frozenset(),
) -> list[tuple[str, dict]]:
    """Return (status, result) per record, in order. `shared` holds the positions of people
    who share their name with a colleague in the list."""
    out: list[tuple[str, dict] | None] = [None] * len(chunk)
    verify_at = []
    find_at = []
    for index, record in enumerate(chunk):
        email = record.values.get("email", "")
        if job_type == "verify" or (job_type == "find_missing" and email):
            verify_at.append(index)
        else:
            find_at.append(index)
    if verify_at:
        emails = [chunk[i].values.get("email", "") for i in verify_at]
        for index, result in zip(
            verify_at, verifier.verify_many(emails, max_age_days=max_age_days), strict=True
        ):
            payload = result.to_dict()
            payload["mode"] = "verify"
            out[index] = (result.status.value, payload)
    for index in find_at:
        query = _query(chunk[index].values)
        if job_type == "find_missing":
            query = PersonQuery(**{**query.__dict__, "email": ""})
        found = finder.find(query, list_pairs=pairs, namesake=index in shared).to_dict()
        found["mode"] = "find"
        out[index] = (found["status"], found)
    return out


def list_knowledge(recs) -> tuple[list, set[int]]:
    """What the whole list tells about its people: known addresses, and rows whose name a
    colleague shares."""
    queries = [_query(record.values) for record in recs]
    return known_pairs(queries), namesakes(queries)


@contextmanager
def _keep_lease(lists: ListStore, job: dict):
    """Politeness delays can make one chunk outlast the lease; renew it meanwhile."""
    stopped = threading.Event()

    def beat() -> None:
        while not stopped.wait(LEASE.total_seconds() / 3):
            try:
                lists.heartbeat(job)
            except Exception:
                logger.exception("list_job_heartbeat_failed job=%s", job["id"])

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()


def process_job(job: dict, lists: ListStore, services) -> str:
    with _keep_lease(lists, job):
        return _process(job, lists, services)


def _process(job: dict, lists: ListStore, services) -> str:
    tenant = job["tenant"]
    table = read_table(job["content"])
    mapping = mapping_from_job(table.columns, job["mapping"])
    recs = list(records(table, mapping))
    verifier = services.verifier(tenant)
    finder = services.finder(tenant) if job["job_type"] != "verify" else None
    pairs, shared = list_knowledge(recs) if finder else ([], set())
    meter = services.usage()
    max_age_days = (job.get("options") or {}).get("max_age_days")
    earlier: dict[int, tuple[int, datetime]] = {}

    if job["retry_round"] > 0:
        earlier = lists.due_rows(job["id"], datetime.now(UTC) + RETRY_WINDOW)
        selected = [(no, rec) for no, rec in enumerate(recs) if no in earlier]
        stage = f"retrying round {job['retry_round']}"
    else:
        selected = list(enumerate(recs))[job["processed"] :]
        stage = "processing"

    for start in range(0, len(selected), CHUNK):
        part = selected[start : start + CHUNK]
        results = handle_chunk(
            job["job_type"],
            [rec for _, rec in part],
            verifier,
            finder,
            pairs,
            max_age_days,
            {place for place, (no, _) in enumerate(part) if no in shared},
        )
        now = datetime.now(UTC)
        retries: dict[int, datetime] = {}
        for index, ((no, _), (status, result)) in enumerate(zip(part, results, strict=True)):
            checks, first_at = earlier.get(no, (0, now))
            due = next_retry(result, checks + 1, first_at, now)
            if due is not None:
                retries[no] = due
            elif not result["final"]:
                results[index] = (status, settled(result))
        rows = [
            (no, rec.source_row, status, {**result, "input": rec.cells})
            for (no, rec), (status, result) in zip(part, results, strict=True)
        ]
        processed = (
            job["processed"] + start + len(part) if job["retry_round"] == 0 else job["total"]
        )
        if not lists.checkpoint(job, stage, rows, processed, retries):
            logger.info("list_job_stopped job=%s", job["id"])
            return "cancelled"
        if meter:
            verifications = sum(1 for _, result in results if result.get("mode") == "verify")
            finds = sum(
                1
                for status, result in results
                if result.get("mode") == "find" and status == "valid"
            )
            billable = sum(1 for _, result in results if result.get("billable"))
            if job["retry_round"] == 0:  # a retry is the same request, not a new one
                meter.add(tenant, "verifications", verifications)
                meter.add(tenant, "finds_attempted", len(results) - verifications)
            meter.add(tenant, "finds_valid", finds)
            meter.add(tenant, "billable", billable)

    if lists.schedule_retry(job):
        return "retry_wait"
    lists.finish(job)
    return "completed"


def run_once(lists: ListStore, services, worker: str | None = None) -> bool:
    job = lists.claim(worker or f"{socket.gethostname()}-{uuid4().hex[:6]}")
    if job is None:
        return False
    try:
        process_job(job, lists, services)
    except Exception as error:  # a failed job must not stop the worker
        logger.exception("list_job_failed job=%s", job["id"])
        lists.finish(job, "failed", type(error).__name__)
    return True
