"""The shared queue of rows that still need work, fair between workspaces.

A list is *prepared* once (see `prepare.py`): rows that can be answered without a mail
server are settled in bulk, the others become `row_tasks`. Workers then *claim* small
batches. The next batch always belongs to the workspace that has been served least, so a
small list never waits behind a large one.

`due_at` does all the scheduling: a new task is due now, a retry is due later, and a
leased task is due again when its lease runs out. A worker that dies loses nothing, and a
result only counts when its worker still holds the lease, so no row is counted twice.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from psycopg.types.json import Jsonb

from oikko_email import settings
from oikko_email.pipeline.estimate import count_rows
from oikko_email.saas import webhook_store
from oikko_email.saas.credit_store import available, charge, paid
from oikko_email.saas.learning_store import note_answers
from oikko_email.saas.limits_store import judge, pause

# Renewed while the worker lives; another takes over when it runs out.
LEASE = timedelta(seconds=settings.get("queue.lease_s", 120))
PREPARE_LEASE = timedelta(minutes=2)
MAX_ERRORS = 3

MIGRATION = """
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS prepared integer NOT NULL DEFAULT 0;
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS ready_at timestamptz;
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS pause_reason text;
CREATE INDEX IF NOT EXISTS list_jobs_ready ON list_jobs (ready_at)
    WHERE status IN ('running', 'retry_wait');
ALTER TABLE list_job_rows ADD COLUMN IF NOT EXISTS provider text;
CREATE TABLE IF NOT EXISTS row_tasks (
    job_id uuid NOT NULL REFERENCES list_jobs(id) ON DELETE CASCADE,
    row_no integer NOT NULL,
    source_row integer NOT NULL,
    tenant text NOT NULL,
    domain text,
    fields jsonb NOT NULL,
    cells jsonb NOT NULL,
    namesake boolean NOT NULL DEFAULT false,
    checks integer NOT NULL DEFAULT 0,
    errors integer NOT NULL DEFAULT 0,
    first_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL,
    leased_by text,
    PRIMARY KEY (job_id, row_no)
);
CREATE INDEX IF NOT EXISTS row_tasks_due ON row_tasks (job_id, due_at, row_no);
CREATE INDEX IF NOT EXISTS row_tasks_new ON row_tasks (job_id) WHERE checks = 0;
CREATE INDEX IF NOT EXISTS row_tasks_leased ON row_tasks (job_id) WHERE leased_by IS NOT NULL;
CREATE TABLE IF NOT EXISTS list_job_duplicates (
    job_id uuid NOT NULL REFERENCES list_jobs(id) ON DELETE CASCADE,
    row_no integer NOT NULL,
    source_row integer NOT NULL,
    of_row integer NOT NULL,
    cells jsonb NOT NULL,
    PRIMARY KEY (job_id, row_no)
);
CREATE INDEX IF NOT EXISTS list_job_duplicates_of ON list_job_duplicates (job_id, of_row);
CREATE TABLE IF NOT EXISTS list_job_colleagues (
    job_id uuid NOT NULL REFERENCES list_jobs(id) ON DELETE CASCADE,
    domain text NOT NULL,
    fields jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS list_job_colleagues_domain ON list_job_colleagues (job_id, domain);
CREATE TABLE IF NOT EXISTS tenant_turns (
    tenant text PRIMARY KEY,
    served double precision NOT NULL DEFAULT 0,
    weight real NOT NULL DEFAULT 1 CHECK (weight > 0)
);
"""


@dataclass(frozen=True)
class Task:
    row_no: int
    source_row: int
    fields: dict[str, str]
    cells: list[str]
    domain: str | None = None
    namesake: bool = False
    checks: int = 0
    errors: int = 0
    first_at: datetime | None = None

    @property
    def values(self) -> dict[str, str]:
        """The shape of `ingest.Record`, so a task can stand in for one."""
        return self.fields


@dataclass(frozen=True)
class Batch:
    job: dict
    token: str
    tasks: list[Task]


@dataclass
class Outcome:
    """What happened to one task. Exactly one of these applies: a result (with `retry_at`
    when it is not the last word), `defer_until` (nobody was asked yet), or `failed`."""

    task: Task
    status: str = ""
    result: dict = field(default_factory=dict)
    retry_at: datetime | None = None
    defer_until: datetime | None = None
    failed: bool = False


def _now() -> datetime:
    return datetime.now(UTC)


class TaskQueue:
    def __init__(self, store) -> None:
        self.store = store

    # ----- preparing ------------------------------------------------------------

    def claim_list(self) -> dict | None:
        """Lease the next list that still has to be prepared, smallest first per workspace."""
        with self.store.connect() as connection:
            job = connection.execute(
                "SELECT j.id FROM list_jobs j LEFT JOIN tenant_turns t ON t.tenant = j.tenant"
                " WHERE j.status = 'queued' OR (j.status IN ('running', 'retry_wait')"
                " AND j.prepared < j.total AND coalesce(j.lease_until, '-infinity') < now())"
                " ORDER BY coalesce(t.served, 0), j.total, j.created_at"
                " LIMIT 1 FOR UPDATE OF j SKIP LOCKED"
            ).fetchone()
            if job is None:
                return None
            job = connection.execute(
                "UPDATE list_jobs SET status = 'running', stage = 'preparing', lease_until = %s,"
                " started_at = coalesce(started_at, now()), updated_at = now()"
                " WHERE id = %s RETURNING *",
                (_now() + PREPARE_LEASE, job["id"]),
            ).fetchone()
            content = connection.execute(
                "SELECT content FROM list_imports WHERE id = %s", (job["import_id"],)
            ).fetchone()
            rows = connection.execute(
                "SELECT row_no, retry_at, attempts, first_checked_at FROM list_job_rows"
                " WHERE job_id = %s",
                (job["id"],),
            ).fetchall()
            # A workspace that was idle joins the line now; it does not save up turns.
            connection.execute(
                "INSERT INTO tenant_turns (tenant, served) VALUES (%s, (SELECT"
                " coalesce(min(t.served), 0) FROM tenant_turns t JOIN list_jobs j"
                " ON j.tenant = t.tenant WHERE j.status = 'running' AND j.id <> %s))"
                " ON CONFLICT (tenant) DO UPDATE SET"
                " served = greatest(tenant_turns.served, EXCLUDED.served)",
                (job["tenant"], job["id"]),
            )
        known = {row["row_no"]: dict(row) for row in rows}
        return {**job, "content": bytes(content["content"]), "known": known}

    def add_list_facts(
        self,
        job: dict,
        duplicates: Iterable[tuple[int, int, int, list[str]]],
        colleagues: Iterable[tuple[str, dict]],
    ) -> None:
        with self.store.connect() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM list_job_colleagues WHERE job_id = %s", (job["id"],))
            cursor.executemany(
                "INSERT INTO list_job_duplicates (job_id, row_no, source_row, of_row, cells)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [(job["id"], no, source, of, Jsonb(cells)) for no, source, of, cells in duplicates],
            )
            cursor.executemany(
                "INSERT INTO list_job_colleagues (job_id, domain, fields) VALUES (%s, %s, %s)",
                [(job["id"], domain, Jsonb(fields)) for domain, fields in colleagues],
            )

    def prepared(
        self, job: dict, upto: int, settled: list[Outcome], tasks: list[Task], last: bool
    ) -> tuple[bool, set[int]]:
        """Save one slice. Returns whether to go on, and the rows counted for the first time."""
        with self.store.connect() as connection:
            current = connection.execute(
                "SELECT status FROM list_jobs WHERE id = %s FOR UPDATE", (job["id"],)
            ).fetchone()
            if current is None or current["status"] != "running":
                return False, set()
            # Saved answers can be verified emails too: no more of them than can be paid for.
            # The others join the queue and are answered when there are credits again.
            verified = [outcome for outcome in settled if paid(outcome.result)]
            if verified:
                free, _ = available(connection, job["tenant"])
                unpaid = {id(outcome) for outcome in verified[max(free, 0) :]}
                tasks = tasks + [o.task for o in settled if id(o) in unpaid]
                settled = [o for o in settled if id(o) not in unpaid]
            charge(connection, job["tenant"], [o.result for o in settled], "list", str(job["id"]))
            note_answers(connection, job["tenant"], [o.result for o in settled])
            new = _write_rows(connection, job["id"], settled)
            base = _now()
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO row_tasks (job_id, row_no, source_row, tenant, domain, fields,"
                    " cells, namesake, checks, first_at, due_at) VALUES"
                    " (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    [
                        (job["id"], task.row_no, task.source_row, job["tenant"], task.domain,
                         Jsonb(task.fields), Jsonb(task.cells), task.namesake, task.checks,
                         task.first_at or base,
                         # People at one company stay next to each other in the queue.
                         base + timedelta(microseconds=place))
                        for place, task in enumerate(sorted(tasks, key=lambda t: t.domain or ""))
                    ],
                )  # fmt: skip
            connection.execute(
                "UPDATE list_jobs SET prepared = %s, processed = processed + %s,"
                " lease_until = %s, updated_at = now() WHERE id = %s",
                (upto, len(new), None if last else _now() + PREPARE_LEASE, job["id"]),
            )
            if last:
                _refresh(connection, job["id"])
        return True, new

    def stop_for_quality(self, job: dict, reason: str) -> None:
        with self.store.connect() as connection:
            pause(connection, job["id"], reason)

    def fail_list(self, job: dict, error: str) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "UPDATE list_jobs SET status = 'failed', stage = 'failed', error = %s,"
                " finished_at = now(), lease_until = NULL, updated_at = now()"
                " WHERE id = %s AND status = 'running'",
                (error, job["id"]),
            )
            webhook_store.record(connection, job["id"])

    # ----- checking ---------------------------------------------------------------

    def claim(self, size: int = 10) -> Batch | None:
        token = uuid4().hex
        for _ in range(50):  # lists that cannot go on right now are looked past
            with self.store.connect() as connection:
                job = connection.execute(
                    "SELECT j.* FROM list_jobs j LEFT JOIN tenant_turns t ON t.tenant = j.tenant"
                    " WHERE j.status IN ('running', 'retry_wait') AND j.ready_at <= now()"
                    " ORDER BY coalesce(t.served, 0), j.total, j.created_at"
                    " LIMIT 1 FOR UPDATE OF j SKIP LOCKED"
                ).fetchone()
                if job is None:
                    return None
                free, held = available(connection, job["tenant"])
                if free <= 0:
                    _wait_for_credits(connection, job["tenant"], job["id"], held)
                    continue
                rows = connection.execute(
                    # MATERIALIZED: as a plain subquery the LIMIT may run more than once.
                    "WITH next AS MATERIALIZED (SELECT row_no FROM row_tasks WHERE job_id = %s"
                    " AND due_at <= now() ORDER BY due_at, row_no LIMIT %s FOR UPDATE SKIP LOCKED)"
                    " UPDATE row_tasks t SET leased_by = %s, due_at = %s FROM next"
                    " WHERE t.job_id = %s AND t.row_no = next.row_no RETURNING t.*",
                    (job["id"], min(size, free), token, _now() + LEASE, job["id"]),
                ).fetchall()
                connection.execute(
                    "UPDATE list_jobs SET status = CASE WHEN %s THEN 'running' ELSE status END,"
                    " ready_at = (SELECT min(due_at) FROM row_tasks WHERE job_id = %s)"
                    " WHERE id = %s",
                    (bool(rows), job["id"], job["id"]),
                )
                if not rows:
                    continue
                connection.execute(
                    "INSERT INTO tenant_turns (tenant, served) VALUES (%s, %s)"
                    " ON CONFLICT (tenant) DO UPDATE SET"
                    " served = tenant_turns.served + %s / tenant_turns.weight",
                    (job["tenant"], len(rows), float(len(rows))),
                )
            tasks = sorted((_task(row) for row in rows), key=lambda task: task.row_no)
            return Batch(dict(job), token, tasks)
        return None

    def heartbeat(self, batch: Batch) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "UPDATE row_tasks SET due_at = %s WHERE job_id = %s AND leased_by = %s",
                (_now() + LEASE, batch.job["id"], batch.token),
            )

    def colleagues(self, job_id, domains: list[str], limit: int = 50) -> list[dict]:
        """People in the list with a known address at these companies."""
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT fields FROM (SELECT fields, row_number() OVER (PARTITION BY domain) AS n"
                " FROM list_job_colleagues WHERE job_id = %s AND domain = ANY(%s)) AS known"
                " WHERE n <= %s",
                (job_id, domains, limit),
            ).fetchall()
        return [row["fields"] for row in rows]

    def complete(self, batch: Batch, outcomes: list[Outcome]) -> set[int]:
        """Save a batch atomically. Returns the rows that were counted for the first time."""
        job_id = batch.job["id"]
        with self.store.connect() as connection:
            job = connection.execute(
                "SELECT status FROM list_jobs WHERE id = %s FOR UPDATE", (job_id,)
            ).fetchone()
            if job is None:
                return set()
            held = {
                row["row_no"]
                for row in connection.execute(
                    "SELECT row_no FROM row_tasks WHERE job_id = %s AND leased_by = %s"
                    " AND due_at > now() FOR UPDATE",
                    (job_id, batch.token),
                ).fetchall()
            }
            mine = [outcome for outcome in outcomes if outcome.task.row_no in held]
            answered = [o for o in mine if o.defer_until is None and not o.failed]
            final = [o.result for o in answered if o.retry_at is None]
            charge(connection, batch.job["tenant"], final, "list", str(job_id))
            new = _write_rows(connection, job_id, answered)
            finished = [o.task.row_no for o in answered if o.retry_at is None]
            connection.execute(
                "DELETE FROM row_tasks WHERE job_id = %s AND row_no = ANY(%s)", (job_id, finished)
            )
            with connection.cursor() as cursor:
                cursor.executemany(
                    "UPDATE row_tasks SET leased_by = NULL, due_at = %s, checks = checks + %s,"
                    " errors = errors + %s WHERE job_id = %s AND row_no = %s",
                    [
                        (o.retry_at or o.defer_until or _now() + timedelta(minutes=1),
                         int(o.retry_at is not None), int(o.failed), job_id, o.task.row_no)
                        for o in mine
                        if o.task.row_no not in finished
                    ],
                )  # fmt: skip
            connection.execute(
                "UPDATE list_jobs SET processed = processed + %s, updated_at = now() WHERE id = %s",
                (len(new), job_id),
            )
            note_answers(connection, batch.job["tenant"], final)
            count_rows(connection, len(answered))
            judge(connection, job_id, final)
            _refresh(connection, job_id)
        return new


def _wait_for_credits(connection, tenant: str, job_id, held: int) -> None:
    if held:  # running work may give its credits back within moments
        connection.execute(
            "UPDATE list_jobs SET ready_at = now() + interval '3 seconds' WHERE id = %s", (job_id,)
        )
        return
    connection.execute(
        "UPDATE list_jobs SET status = 'paused', stage = 'paused', pause_reason = 'credits',"
        " ready_at = NULL, updated_at = now() WHERE id = %s",
        (job_id,),
    )
    webhook_store.record(connection, job_id)


def _task(row: dict) -> Task:
    names = ("row_no", "source_row", "fields", "cells", "domain", "namesake", "checks", "errors")
    return Task(**{name: row[name] for name in names}, first_at=row["first_at"])


def _write_rows(connection, job_id, outcomes: list[Outcome]) -> set[int]:
    """Upsert results, and copy each to the rows that repeat it. Returns the new rows."""
    if not outcomes:
        return set()
    copies: dict[int, list[dict]] = {}
    for row in connection.execute(
        "SELECT * FROM list_job_duplicates WHERE job_id = %s AND of_row = ANY(%s)",
        (job_id, [outcome.task.row_no for outcome in outcomes]),
    ).fetchall():
        copies.setdefault(row["of_row"], []).append(row)
    values = []
    for outcome in outcomes:
        task, result = outcome.task, outcome.result
        values.append((task.row_no, task.source_row, outcome, {**result, "input": task.cells}))
        for copy in copies.get(task.row_no, ()):
            repeated = {**result, "input": copy["cells"], "duplicate_of": task.source_row,
                        "billable": False}  # fmt: skip
            values.append((copy["row_no"], copy["source_row"], outcome, repeated))
    existing = {
        row["row_no"]
        for row in connection.execute(
            "SELECT row_no FROM list_job_rows WHERE job_id = %s AND row_no = ANY(%s)",
            (job_id, [value[0] for value in values]),
        ).fetchall()
    }
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO list_job_rows (job_id, row_no, source_row, status, result, provider,"
            " retry_at) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (job_id, row_no) DO UPDATE"
            " SET status = EXCLUDED.status, result = EXCLUDED.result,"
            " provider = EXCLUDED.provider, retry_at = EXCLUDED.retry_at,"
            " attempts = list_job_rows.attempts + 1, updated_at = now()",
            [
                (job_id, row_no, source_row, outcome.status, json.dumps(result),
                 _provider(result), outcome.retry_at)
                for row_no, source_row, outcome, result in values
            ],
        )  # fmt: skip
    return {value[0] for value in values} - existing


def _provider(result: dict) -> str:
    checked = result.get("verification") or {}
    return result.get("provider_class") or checked.get("provider_class") or "none"


def _refresh(connection, job_id) -> None:
    """Derive the list's status from its remaining tasks."""
    left = connection.execute(
        "SELECT (SELECT min(due_at) FROM row_tasks WHERE job_id = j.id) AS due,"
        " EXISTS (SELECT 1 FROM row_tasks WHERE job_id = j.id AND checks = 0) AS fresh,"
        " EXISTS (SELECT 1 FROM row_tasks WHERE job_id = j.id AND leased_by IS NOT NULL) AS busy,"
        " j.prepared < j.total AS preparing, j.status FROM list_jobs j WHERE j.id = %s",
        (job_id,),
    ).fetchone()
    paused = left["status"] == "paused" and left["due"] is not None
    if left["preparing"] or paused or left["status"] not in {"running", "retry_wait", "paused"}:
        connection.execute("UPDATE list_jobs SET ready_at = %s WHERE id = %s", (None, job_id))
        return
    if left["due"] is None:
        status, stage = "completed", "completed"
    elif left["fresh"] or left["busy"]:
        status, stage = "running", "processing"
    else:
        status, stage = "retry_wait", "retrying"
    connection.execute(
        "UPDATE list_jobs SET status = %s, stage = %s, ready_at = %s, retry_at = %s,"
        " retry_round = retry_round + CASE WHEN %s AND status <> 'retry_wait' THEN 1 ELSE 0 END,"
        " pause_reason = NULL,"
        " finished_at = CASE WHEN %s THEN now() END, lease_until = NULL WHERE id = %s",
        (status, stage, left["due"], left["due"] if status == "retry_wait" else None,
         status == "retry_wait", status == "completed", job_id),
    )  # fmt: skip
    if status == "completed":
        webhook_store.record(connection, job_id)
