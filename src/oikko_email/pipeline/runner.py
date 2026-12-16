"""Work for list jobs: prepare a list, or check one batch of its rows.

Both leave everything in the database, so any number of workers can share the queue and a
worker that stops mid-way loses only the batch it was on."""

import logging
import os
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import count

from oikko_email.finder.engine import known_pairs, namesakes
from oikko_email.pipeline.people import query_of
from oikko_email.pipeline.prepare import (
    company_of,
    outcome_of,
    prepare,
    replaceable,
    wants_verify,
)
from oikko_email.pipeline.queue import LEASE, MAX_ERRORS, Batch, Outcome, TaskQueue
from oikko_email.verification.pacing import Deferred

logger = logging.getLogger(__name__)
BATCH = int(os.getenv("OIKKO_LIST_BATCH", "10"))
DEFERRED = "deferred"
_turn = count()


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
    who share their name with a colleague in the list. With a patient=False verifier a row
    may come back as `deferred`: nobody was asked, try again in `retry_in` seconds."""
    out: list[tuple[str, dict] | None] = [None] * len(chunk)
    verify_at = [i for i, record in enumerate(chunk) if wants_verify(job_type, record.values)]
    if verify_at:
        emails = [chunk[i].values.get("email", "") for i in verify_at]
        results = verifier.verify_many(emails, max_age_days=max_age_days)
        for index, result in zip(verify_at, results, strict=True):
            if result.deferred_s is not None:
                out[index] = (DEFERRED, {"retry_in": result.deferred_s})
            else:
                out[index] = (result.status.value, {**result.to_dict(), "mode": "verify"})
    for index, record in enumerate(chunk):
        wrong = None
        if out[index] is not None:
            if not (out[index][0] == "invalid" and replaceable(job_type, record.values)):
                continue
            wrong = out[index][1]
        values = record.values
        if job_type == "find_missing":
            values = {**values, "email": "", "domain": mail_domain_of(values)}
        try:
            found = finder.find(query_of(values), list_pairs=pairs, namesake=index in shared)
        except Deferred as wait:
            out[index] = (DEFERRED, {"retry_in": wait.seconds})
            continue
        if wrong and found.email is None:
            continue  # nobody better was found: the answer stays "this email is invalid"
        out[index] = (found.status, {**found.to_dict(), "mode": "find"})
        if wrong:
            out[index][1]["replaces"] = {key: wrong[key] for key in ("email", "sub_status")}
    return out


def mail_domain_of(values: dict[str, str]) -> str:
    """The company column, or the domain of the email in the row when there is none."""
    if values.get("domain") or values.get("website") or values.get("company"):
        return values.get("domain", "")
    return company_of(values) or ""


def list_knowledge(recs) -> tuple[list, set[int]]:
    """What the whole list tells about its people: known addresses, and rows whose name a
    colleague shares."""
    queries = [query_of(record.values) for record in recs]
    return known_pairs(queries), namesakes(queries)


@contextmanager
def _keep_lease(queue: TaskQueue, batch: Batch):
    """A slow mail server can outlast the lease; renew it meanwhile."""
    stopped = threading.Event()

    def beat() -> None:
        while not stopped.wait(LEASE.total_seconds() / 3):
            try:
                queue.heartbeat(batch)
            except Exception:
                logger.exception("list_batch_heartbeat_failed job=%s", batch.job["id"])

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()


def _meter(services, tenant: str):
    """Count a row once, when its first answer is saved; money follows the final answer."""
    meter = services.usage()

    def count_rows(new: set[int], outcomes: list[Outcome]) -> None:
        if meter is None:
            return
        fresh = [o for o in outcomes if o.task.row_no in new]
        verified = sum(o.result.get("mode") == "verify" for o in fresh)
        meter.add(tenant, "verifications", verified)
        meter.add(tenant, "finds_attempted", len(fresh) - verified)
        final = [o for o in outcomes if o.retry_at is None]
        meter.add(
            tenant,
            "finds_valid",
            sum(o.result.get("mode") == "find" and o.status == "valid" for o in final),
        )
        meter.add(tenant, "credits", sum(bool(o.result.get("billable")) for o in final))

    return count_rows


def check_batch(batch: Batch, queue: TaskQueue, services) -> list[Outcome]:
    job, tasks = batch.job, batch.tasks
    tenant, kind = job["tenant"], job["job_type"]
    verifier = services.verifier(tenant, patient=False)
    finder, pairs = None, []
    if kind != "verify":
        finder = services.finder(tenant, patient=False)
        domains = sorted({task.domain for task in tasks if task.domain})
        pairs = known_pairs([query_of(fields) for fields in queue.colleagues(job["id"], domains)])
    answers = handle_chunk(
        kind,
        tasks,
        verifier,
        finder,
        pairs,
        (job.get("options") or {}).get("max_age_days"),
        {place for place, task in enumerate(tasks) if task.namesake},
    )
    now = datetime.now(UTC)
    return [
        Outcome(task, defer_until=now + timedelta(seconds=result["retry_in"]))
        if status == DEFERRED
        else outcome_of(task, status, result)
        for task, (status, result) in zip(tasks, answers, strict=True)
    ]


def _unanswered(task) -> Outcome:
    """A row that keeps crashing must not block its list."""
    result = {"status": "unknown", "sub_status": "internal_error", "final": True,
              "billable": False, "confidence": None, "reasons": ["internal_error"],
              "steps": [], "mode": "verify", "email": task.fields.get("email")}  # fmt: skip
    return Outcome(task, "unknown", result)


def _prepare_next(queue: TaskQueue, services) -> bool:
    job = queue.claim_list()
    if job is None:
        return False
    try:
        prepare(job, queue, services, _meter(services, job["tenant"]))
    except Exception as error:  # a broken list must not stop the worker
        logger.exception("list_prepare_failed job=%s", job["id"])
        queue.fail_list(job, type(error).__name__)
    return True


def _check_next(queue: TaskQueue, services) -> bool:
    batch = queue.claim(BATCH)
    if batch is None:
        return False
    with _keep_lease(queue, batch):
        try:
            outcomes = check_batch(batch, queue, services)
        except Exception:
            logger.exception("list_batch_failed job=%s", batch.job["id"])
            if len(batch.tasks) > 1:  # find the row that fails, one at a time
                outcomes = []
                for task in batch.tasks:
                    try:
                        single = Batch(batch.job, batch.token, [task])
                        outcomes += check_batch(single, queue, services)
                    except Exception:
                        outcomes.append(_failed(task))
            else:
                outcomes = [_failed(batch.tasks[0])]
        new = queue.complete(batch, outcomes)
    answered = [o for o in outcomes if o.defer_until is None and not o.failed]
    _meter(services, batch.job["tenant"])(new, answered)
    return True


def _failed(task) -> Outcome:
    return _unanswered(task) if task.errors + 1 >= MAX_ERRORS else Outcome(task, failed=True)


def run_once(lists, services, worker: str | None = None) -> bool:
    """One piece of work. Preparing and checking take turns, so neither starves."""
    queue = TaskQueue(lists.store)
    steps = [_prepare_next, _check_next]
    if next(_turn) % 2:
        steps.reverse()
    return any(step(queue, services) for step in steps)
