"""Process list jobs: verify, find, or find where the email is missing.

Rows are processed in chunks. Each chunk's results and the progress counter are
committed together, so a worker that stops mid-job resumes at the next chunk.
Greylisted and temporarily failed rows get up to two delayed retry rounds.
"""

import logging
import os
import socket
from uuid import uuid4

from oikko_email.finder.engine import PersonQuery
from oikko_email.finder.names import parse_name
from oikko_email.ingest import Mapping, read_table, records
from oikko_email.pipeline.store import ListStore

logger = logging.getLogger(__name__)
RETRYABLE = ("greylisted", "timeout")
RETRY_DELAYS = (300, 900)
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


def handle_chunk(job_type: str, chunk, verifier, finder, pairs) -> list[tuple[str, dict]]:
    """Return (status, result) per record, in order."""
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
        for index, result in zip(verify_at, verifier.verify_many(emails), strict=True):
            payload = result.to_dict()
            payload["mode"] = "verify"
            out[index] = (result.status.value, payload)
    for index in find_at:
        query = _query(chunk[index].values)
        if job_type == "find_missing":
            query = PersonQuery(**{**query.__dict__, "email": ""})
        found = finder.find(query, list_pairs=pairs).to_dict()
        found["mode"] = "find"
        out[index] = (found["status"], found)
    return out


def _pairs(recs) -> list:
    pairs = []
    for record in recs:
        values = record.values
        if values.get("email") and "@" in values["email"]:
            name = parse_name(
                values.get("full_name"), values.get("first_name"), values.get("last_name")
            )
            if name:
                pairs.append((name, values["email"].strip().lower()))
    return pairs


def process_job(job: dict, lists: ListStore, services) -> str:
    tenant = job["tenant"]
    table = read_table(job["content"])
    mapping = mapping_from_job(table.columns, job["mapping"])
    recs = list(records(table, mapping))
    verifier = services.verifier(tenant)
    finder = services.finder(tenant) if job["job_type"] != "verify" else None
    pairs = _pairs(recs) if finder else []
    meter = services.usage()

    if job["retry_round"] > 0:
        targets = set(lists.retryable_rows(job["id"], RETRYABLE))
        selected = [(no, rec) for no, rec in enumerate(recs) if no in targets]
        stage = f"retrying round {job['retry_round']}"
    else:
        selected = list(enumerate(recs))[job["processed"] :]
        stage = "processing"

    for start in range(0, len(selected), CHUNK):
        part = selected[start : start + CHUNK]
        results = handle_chunk(job["job_type"], [rec for _, rec in part], verifier, finder, pairs)
        rows = [
            (no, rec.source_row, status, {**result, "input": rec.cells})
            for (no, rec), (status, result) in zip(part, results, strict=True)
        ]
        processed = (
            job["processed"] + start + len(part) if job["retry_round"] == 0 else job["total"]
        )
        if not lists.checkpoint(job, stage, rows, processed):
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
            meter.add(tenant, "verifications", verifications)
            meter.add(tenant, "finds_attempted", len(results) - verifications)
            meter.add(tenant, "finds_valid", finds)
            meter.add(tenant, "billable", billable)

    round_no = job["retry_round"]
    if round_no < len(RETRY_DELAYS) and lists.retryable_rows(job["id"], RETRYABLE):
        lists.schedule_retry(job, RETRY_DELAYS[round_no])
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
