"""Turn an uploaded list into settled rows and queued tasks (see `queue.py`).

The file is read once. Repeated rows, blocked addresses, saved answers, bad syntax and dead
domains are settled here in bulk, so most of a list is answered before any mail server is
asked."""

import logging
from datetime import UTC, datetime

from oikko_email.finder.domain import resolve_domain
from oikko_email.finder.engine import namesakes
from oikko_email.ingest import Mapping, Record, read_table, records
from oikko_email.pipeline.people import query_of
from oikko_email.pipeline.queue import Outcome, Task, TaskQueue
from oikko_email.verification.retry import next_retry, settled
from oikko_email.verification.verdict import Status

logger = logging.getLogger(__name__)
SLICE = 500
PERSON = ("full_name", "first_name", "last_name", "middle_name", "alias", "title", "linkedin_url")
COMPANY = ("domain", "website", "company")


def wants_verify(job_type: str, values: dict[str, str]) -> bool:
    return job_type == "verify" or (job_type == "find_missing" and bool(values.get("email")))


def replaceable(job_type: str, values: dict[str, str]) -> bool:
    """When the email of this row is invalid, can the finder look for the right one?"""
    return job_type == "find_missing" and bool(values.get("full_name") or values.get("first_name"))


def identity(job_type: str, values: dict[str, str]) -> tuple | None:
    """What makes two rows the same request. None for rows with nothing to compare."""

    def clean(names) -> tuple:
        return tuple(" ".join(values.get(name, "").lower().split()) for name in names)

    email = clean(("email",))
    if job_type == "verify":
        return email if email[0] else None
    person = clean(PERSON)
    return (email, person, clean(COMPANY)) if any(person) or email[0] else None


def company_of(values: dict[str, str]) -> str | None:
    return resolve_domain(
        domain=values.get("domain"), website=values.get("website"), email=values.get("email")
    ).domain


def prepare(job: dict, queue: TaskQueue, services, count=lambda new, outcomes: None) -> str:
    table = read_table(job["content"])
    mapping = Mapping.from_columns(table.columns, dict(job["mapping"]))
    recs = list(records(table, mapping))
    kind, known = job["job_type"], job["known"]

    first_seen: dict[tuple, int] = {}
    repeats: dict[int, int] = {}
    for row_no, record in enumerate(recs):
        key = identity(kind, record.values)
        if key is not None and first_seen.setdefault(key, row_no) != row_no:
            repeats[row_no] = first_seen[key]
    if job["prepared"] == 0:
        colleagues = []
        if kind != "verify":
            for record in recs:
                domain = record.values.get("email", "").rpartition("@")[2].lower()
                if domain and (record.values.get("full_name") or record.values.get("first_name")):
                    colleagues.append((domain, filled(record)))
        queue.add_list_facts(
            job,
            [(no, recs[no].source_row, of, recs[no].cells) for no, of in repeats.items()],
            colleagues,
        )
        if not job["quality_ok"] and _mostly_opted_out(recs, services):
            queue.stop_for_quality(job, "opted_out")
            return "stopped"
    shared = namesakes([query_of(r.values) for r in recs]) if kind != "verify" else set()

    max_age = (job.get("options") or {}).get("max_age_days")
    starts = range(job["prepared"], len(recs), SLICE)
    if not starts:
        queue.prepared(job, len(recs), [], [], last=True)
    for start in starts:
        part = [
            (no, recs[no])
            for no in range(start, min(start + SLICE, len(recs)))
            # Rows answered before an upgrade or a restart stay as they are.
            if no not in repeats and (no not in known or known[no]["retry_at"])
        ]
        answers = screen(kind, [record for _, record in part], services, job["tenant"], max_age)
        outcomes, tasks = [], []
        for (no, record), answer in zip(part, answers, strict=True):
            task = make_task(no, record, no in shared, known.get(no))
            if answer is None:
                tasks.append(task)
            else:
                outcomes.append(outcome_of(task, *answer))
        waiting = [outcome.task for outcome in outcomes if outcome.retry_at]
        outcomes = [outcome for outcome in outcomes if not outcome.retry_at]
        upto = min(start + SLICE, len(recs))
        going, new = queue.prepared(job, upto, outcomes, tasks + waiting, last=upto == len(recs))
        if not going:
            return "stopped"
        count(new, outcomes)
    return "prepared"


def _mostly_opted_out(recs: list[Record], services) -> bool:
    """People who opted out everywhere. A workspace's own blocked list does not count."""
    if services.store is None:
        return False
    from oikko_email.saas.limits_store import sample_size, too_many_opted_out
    from oikko_email.saas.suppression_store import SuppressionStore, normalize

    emails = {record.values.get("email", "") for record in recs}
    if len(emails) < sample_size():
        return False
    emails = {address for address in map(normalize, emails) if address}
    return too_many_opted_out(len(emails), len(SuppressionStore(services.store).match(emails)))


def filled(record: Record) -> dict[str, str]:
    return {name: value for name, value in record.values.items() if value}


def make_task(row_no: int, record: Record, namesake: bool, earlier: dict | None = None) -> Task:
    return Task(
        row_no,
        record.source_row,
        filled(record),
        record.cells,
        company_of(record.values),
        namesake,
        checks=earlier["attempts"] if earlier else 0,
        first_at=earlier["first_checked_at"] if earlier else None,
    )


def outcome_of(task: Task, status: str, result: dict) -> Outcome:
    now = datetime.now(UTC)
    due = next_retry(result, task.checks + 1, task.first_at or now, now)
    if due is None and not result["final"]:
        result = settled(result)
    return Outcome(task, status, result, retry_at=due)


def screen(kind, recs: list[Record], services, tenant, max_age) -> list[tuple[str, dict] | None]:
    """Answers that need no mail server; None where one has to be asked."""
    answers: list[tuple[str, dict] | None] = [None] * len(recs)
    places = [i for i, record in enumerate(recs) if wants_verify(kind, record.values)]
    if not places:
        return answers
    emails = [recs[i].values.get("email", "") for i in places]
    results = services.bulk_verifier(tenant, emails).screen(emails, max_age_days=max_age)
    for place, result in zip(places, results, strict=True):
        wrong = result is not None and result.status == Status.INVALID
        if wrong and replaceable(kind, recs[place].values):
            continue  # the finder looks for the right address
        if result is not None:
            answers[place] = (result.status.value, {**result.to_dict(), "mode": "verify"})
    return answers
