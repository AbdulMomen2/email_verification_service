"""Resumable input and fenced result checkpoints for bulk verification."""

import hashlib
import json
from uuid import UUID

from psycopg.types.json import Jsonb

from oikko_email.jobs.mailbox_retries import enqueue_from_report
from oikko_email.jobs.store import LEASE_SECONDS, LIVE, METADATA, IdempotencyConflict, JobStore
from oikko_email.jobs.webhooks import record_terminal_event

MAX_BULK_ROWS = 1_000_000
MAX_CHUNK_ROWS = 10_000
MAX_CHUNK_BYTES = 2 * 1024 * 1024
PAGE_ROWS = 2_000

MIGRATION = """
CREATE TABLE IF NOT EXISTS verification_bulk_input (
    job_id uuid NOT NULL REFERENCES verification_jobs(id) ON DELETE CASCADE,
    row_index integer NOT NULL CHECK (row_index >= 0),
    email text NOT NULL,
    PRIMARY KEY (job_id, row_index)
);
CREATE TABLE IF NOT EXISTS verification_bulk_chunks (
    job_id uuid NOT NULL REFERENCES verification_jobs(id) ON DELETE CASCADE,
    first_row integer NOT NULL CHECK (first_row >= 0),
    row_count integer NOT NULL CHECK (row_count > 0),
    digest text NOT NULL,
    PRIMARY KEY (job_id, first_row)
);
CREATE TABLE IF NOT EXISTS verification_bulk_targets (
    job_id uuid NOT NULL REFERENCES verification_jobs(id) ON DELETE CASCADE,
    address text NOT NULL,
    PRIMARY KEY (job_id, address)
);
"""


class BulkNotFound(Exception):
    pass


class BulkConflict(Exception):
    """An upload cannot advance from its current state."""

    def __init__(self, message: str, next_offset: int) -> None:
        super().__init__(message)
        self.next_offset = next_offset


class BulkStore:
    def __init__(self, store: JobStore) -> None:
        self.store = store

    def _lock_upload(self, connection, tenant: str, job_id: UUID) -> dict:
        job = connection.execute(
            f"SELECT {METADATA}, upload_sealed FROM verification_jobs "
            f"WHERE id = %s AND tenant = %s AND bulk_mode AND {LIVE} FOR UPDATE",
            (job_id, tenant),
        ).fetchone()
        if job is None:
            raise BulkNotFound
        return job

    def append(self, tenant: str, job_id: UUID, offset: int, emails: list[str]) -> dict:
        digest = hashlib.sha256(json.dumps(emails, ensure_ascii=False).encode()).hexdigest()
        with self.store.connect() as connection:
            job = self._lock_upload(connection, tenant, job_id)
            current = job["submitted_rows"]
            previous = connection.execute(
                "SELECT digest FROM verification_bulk_chunks WHERE job_id = %s AND first_row = %s",
                (job_id, offset),
            ).fetchone()
            if previous is not None:
                if previous["digest"] != digest:
                    raise IdempotencyConflict
                return {"next_offset": current, "replayed": True}
            if job["upload_sealed"] or offset != current:
                raise BulkConflict("Upload is sealed or chunk offset is out of order", current)
            end = offset + len(emails)
            if end > MAX_BULK_ROWS:
                raise ValueError("Upload exceeds the total row limit")
            with connection.cursor().copy(
                "COPY verification_bulk_input (job_id, row_index, email) FROM STDIN"
            ) as copy:
                for row_index, email in enumerate(emails, offset):
                    copy.write_row((job_id, row_index, email))
            connection.execute(
                "INSERT INTO verification_bulk_chunks VALUES (%s, %s, %s, %s)",
                (job_id, offset, len(emails), digest),
            )
            connection.execute(
                "UPDATE verification_jobs SET submitted_rows = %s, updated_at = now() "
                "WHERE id = %s",
                (end, job_id),
            )
            return {"next_offset": end, "replayed": False}

    def seal(self, tenant: str, job_id: UUID, expected_rows: int) -> dict:
        with self.store.connect() as connection:
            job = self._lock_upload(connection, tenant, job_id)
            if expected_rows != job["submitted_rows"]:
                raise BulkConflict(
                    "Expected row total differs from the upload", job["submitted_rows"]
                )
            if not job.pop("upload_sealed"):
                job = connection.execute(
                    f"UPDATE verification_jobs SET upload_sealed = true, updated_at = now() "
                    f"WHERE id = %s RETURNING {METADATA}",
                    (job_id,),
                ).fetchone()
            return job

    def read_input(self, job_id: UUID, offset: int, size: int | None = None) -> list[dict]:
        with self.store.connect() as connection:
            return connection.execute(
                "SELECT row_index, email FROM verification_bulk_input "
                "WHERE job_id = %s AND row_index >= %s ORDER BY row_index LIMIT %s",
                (job_id, offset, PAGE_ROWS if size is None else size),
            ).fetchall()

    def checkpoint(
        self, job: dict, offset: int, records: list[dict], retry_route: str | None
    ) -> bool:
        end = offset + len(records)
        with self.store.connect() as connection:
            state = connection.execute(
                f"""SELECT counts, submitted_rows FROM verification_jobs
                   WHERE id = %s AND {LIVE} AND (bulk_mode OR dns_requested)
                     AND state = 'PROCESSING'
                     AND lease_token = %s AND lease_until > now() AND processed_rows = %s
                   FOR UPDATE""",
                (job["id"], job["lease_token"], offset),
            ).fetchone()
            if state is None:
                return False
            if (
                not records
                or end > state["submitted_rows"]
                or any(row["source_row"] != index for index, row in enumerate(records, offset + 2))
            ):
                raise ValueError("Invalid result checkpoint")

            with connection.cursor().copy(
                "COPY verification_job_rows (job_id, source_row, decision, payload) FROM STDIN"
            ) as copy:
                for row in records:
                    copy.write_row(
                        (job["id"], row["source_row"], row["campaign_decision"], Jsonb(row))
                    )
            new_targets = connection.execute(
                """INSERT INTO verification_bulk_targets (job_id, address)
                   SELECT job_id, payload->>'normalized_email' FROM verification_job_rows
                   WHERE job_id = %s AND source_row BETWEEN %s AND %s AND decision = 'TARGET'
                   ON CONFLICT DO NOTHING""",
                (job["id"], offset + 2, end + 1),
            ).rowcount
            counts = state["counts"] or dict.fromkeys(("full", "targets", "review", "rejected"), 0)
            counts["full"] = end
            counts["targets"] += new_targets
            counts["review"] += sum(row["campaign_decision"] == "REVIEW" for row in records)
            counts["rejected"] += sum(row["campaign_decision"] == "REJECT" for row in records)
            finished = end == state["submitted_rows"]
            if finished and retry_route:
                enqueue_from_report(connection, job["id"], retry_route)
            connection.execute(
                """UPDATE verification_jobs SET counts = %s, processed_rows = %s,
                   state = %s, mailbox_route = %s, lease_token = %s,
                   lease_until = CASE WHEN %s THEN NULL
                       ELSE clock_timestamp() + make_interval(secs => %s) END,
                   error_code = NULL, updated_at = now() WHERE id = %s""",
                (
                    Jsonb(counts),
                    end,
                    "COMPLETED" if finished else "PROCESSING",
                    retry_route,
                    None if finished else job["lease_token"],
                    finished,
                    LEASE_SECONDS,
                    job["id"],
                ),
            )
            if job["bulk_mode"]:
                connection.execute(
                    "DELETE FROM verification_bulk_input "
                    "WHERE job_id = %s AND row_index >= %s AND row_index < %s",
                    (job["id"], offset, end),
                )
            if finished:
                record_terminal_event(connection, job["id"])
            return True

    def partial_results(self, tenant, job_id, decision, after, size) -> dict | None:
        with self.store.connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            job = connection.execute(
                f"SELECT {METADATA} FROM verification_jobs "
                f"WHERE tenant = %s AND id = %s AND {LIVE}",
                (tenant, job_id),
            ).fetchone()
            if job is None:
                return None
            rows = self.store.read_rows(connection, tenant, job_id, decision, after, size + 1)
        has_more = len(rows) > size
        processed = job["processed_rows"] or (job["counts"] or {}).get("full", 0)
        return {
            "rows": [
                {key: value for key, value in row["payload"].items() if key != "normalized_email"}
                for row in rows[:size]
            ],
            "resume_after": rows[size - 1]["source_row"] if has_more else max(after, processed + 1),
            "has_more": has_more,
            "processed_rows": processed,
            "state": job["state"],
            "terminal": job["state"] in {"COMPLETED", "FAILED"},
        }
