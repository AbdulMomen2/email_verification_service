"""PostgreSQL persistence for imports, list jobs and per-row results."""

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from oikko_email.ingest import Mapping, Table
from oikko_email.saas.result_filter import NO_FILTER, ResultFilter, order_by, status_now
from oikko_email.saas.suppression_store import SuppressionStore, mask_suppressed

IMPORT_RETENTION = timedelta(days=7)
LEASE = timedelta(minutes=2)
_ROW = {
    "status": status_now(
        "r.status", "lower(coalesce(r.result->>'normalized', r.result->>'email'))", "j.tenant"
    ),
    "provider": "coalesce(r.result->>'provider_class',"
    " r.result->'verification'->>'provider_class', 'none')",
    "gateway": "coalesce(r.result->>'gateway_type',"
    " r.result->'verification'->>'gateway_type', 'none')",
    "checked": "r.updated_at",
    "text": "concat_ws(' ', r.result->>'input', r.result->>'email', r.result->>'normalized')",
}
_ROW_ORDER = {
    **{key: _ROW[key] for key in ("status", "provider", "checked")},
    "row": "r.row_no",
    "confidence": "(r.result->>'confidence')::numeric",
    "email": "lower(nullif(coalesce(r.result->>'normalized', r.result->>'email'), ''))",
}
STAGES = ("queued", "parsing", "processing", "retrying", "exporting", "completed")


class ListStore:
    def __init__(self, store) -> None:
        self.store = store

    # ----- imports -----------------------------------------------------------

    def create_import(
        self, tenant: str, filename: str, table: Table, mapping: Mapping, content: bytes
    ) -> dict:
        import_id = uuid4()
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO list_imports (id, tenant, filename, format, columns, has_header,"
                " row_count, mapping, content, expires_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    import_id,
                    tenant,
                    filename[:255],
                    table.format,
                    json.dumps(table.columns),
                    table.has_header,
                    len(table.rows),
                    json.dumps(mapping.to_dict(table.columns)),
                    content,
                    datetime.now(UTC) + IMPORT_RETENTION,
                ),
            )
        return {"id": str(import_id)}

    def get_import(self, tenant: str, import_id: UUID, *, content: bool = False) -> dict | None:
        columns = "id, filename, format, columns, has_header, row_count, mapping, created_at"
        if content:
            columns += ", content"
        with self.store.connect() as connection:
            row = connection.execute(
                f"SELECT {columns} FROM list_imports WHERE tenant = %s AND id = %s",
                (tenant, import_id),
            ).fetchone()
        return dict(row) if row else None

    # ----- jobs ----------------------------------------------------------------

    def create_job(
        self,
        tenant: str,
        import_id: UUID,
        job_type: str,
        mapping: dict,
        total: int,
        name: str,
        options: dict | None = None,
    ) -> dict:
        job_id = uuid4()
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO list_jobs (id, tenant, import_id, name, job_type, mapping, total,"
                " options) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    job_id,
                    tenant,
                    import_id,
                    name[:160],
                    job_type,
                    json.dumps(mapping),
                    total,
                    json.dumps(options or {}),
                ),
            )
        return self.get_job(tenant, job_id)

    def get_job(self, tenant: str, job_id: UUID) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT j.*, i.filename, i.columns FROM list_jobs j"
                " JOIN list_imports i ON i.id = j.import_id WHERE j.tenant = %s AND j.id = %s",
                (tenant, job_id),
            ).fetchone()
            if row is None:
                return None
            job = dict(row)
            job["counts"] = self._counts(connection, job_id)
            job["providers"] = self._providers(connection, job_id)
            job["waiting"] = connection.execute(
                "SELECT count(*) AS n FROM list_job_rows WHERE job_id = %s"
                " AND retry_at IS NOT NULL",
                (job_id,),
            ).fetchone()["n"]
        return _public(job)

    def list_jobs(self, tenant: str, limit: int = 200) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT j.*, i.filename, i.columns FROM list_jobs j"
                " JOIN list_imports i ON i.id = j.import_id WHERE j.tenant = %s"
                " ORDER BY j.created_at DESC LIMIT %s",
                (tenant, limit),
            ).fetchall()
            jobs = []
            for row in rows:
                job = dict(row)
                job["counts"] = self._counts(connection, row["id"])
                jobs.append(_public(job))
        return jobs

    @staticmethod
    def _counts(connection, job_id) -> dict:
        rows = connection.execute(
            "SELECT status, count(*) AS n FROM list_job_rows WHERE job_id = %s GROUP BY status",
            (job_id,),
        ).fetchall()
        return {row["status"]: row["n"] for row in rows}

    @staticmethod
    def _providers(connection, job_id) -> dict:
        rows = connection.execute(
            "SELECT coalesce(result->>'provider_class',"
            " result->'verification'->>'provider_class', 'none') AS provider,"
            " count(*) AS n FROM list_job_rows WHERE job_id = %s GROUP BY 1",
            (job_id,),
        ).fetchall()
        return {row["provider"]: row["n"] for row in rows}

    def cancel(self, tenant: str, job_id: UUID) -> bool:
        with self.store.connect() as connection:
            cursor = connection.execute(
                "UPDATE list_jobs SET status = 'cancelled', stage = 'cancelled',"
                " finished_at = now(), updated_at = now(), lease_until = NULL"
                " WHERE tenant = %s AND id = %s"
                " AND status IN ('queued', 'running', 'retry_wait')",
                (tenant, job_id),
            )
            return cursor.rowcount == 1

    def rename(self, tenant: str, job_id: UUID, name: str) -> bool:
        with self.store.connect() as connection:
            return (
                connection.execute(
                    "UPDATE list_jobs SET name = %s WHERE tenant = %s AND id = %s",
                    (name[:160], tenant, job_id),
                ).rowcount
                == 1
            )

    def resume(self, tenant: str, job_id: UUID) -> str | None:
        """Continue a stopped list, or check its unknown rows again.

        Returns the new status, or None when there is nothing left to check."""
        with self.store.connect() as connection:
            job = connection.execute(
                "SELECT status, processed, total, retry_round FROM list_jobs"
                " WHERE tenant = %s AND id = %s FOR UPDATE",
                (tenant, job_id),
            ).fetchone()
            if job is None or job["status"] not in {"completed", "failed", "cancelled"}:
                return None
            if job["processed"] < job["total"]:
                status = "queued"
            else:
                # A new round: these rows get their full retry schedule again.
                due = connection.execute(
                    "UPDATE list_job_rows SET retry_at = now(), attempts = 0,"
                    " first_checked_at = now()"
                    " WHERE job_id = %s AND (status = 'unknown' OR retry_at IS NOT NULL)",
                    (job_id,),
                ).rowcount
                if not due:
                    return None
                status = "retry_wait"
            connection.execute(
                "UPDATE list_jobs SET status = %s, stage = %s, error = NULL, finished_at = NULL,"
                " lease_until = NULL, retry_at = now(), updated_at = now(),"
                " retry_round = CASE WHEN %s THEN greatest(retry_round, 1) ELSE 0 END"
                " WHERE id = %s",
                (
                    status,
                    "retrying" if status == "retry_wait" else "queued",
                    status == "retry_wait",
                    job_id,
                ),
            )
        return status

    def delete(self, tenant: str, job_id: UUID) -> bool:
        with self.store.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM list_jobs WHERE tenant = %s AND id = %s", (tenant, job_id)
            )
            return cursor.rowcount == 1

    def rows(
        self,
        tenant: str,
        job_id: UUID,
        *,
        filters: ResultFilter = NO_FILTER,
        row_numbers: list[int] | None = None,
        sort: str = "row",
        offset: int = 0,
        limit: int = 100,
    ) -> list[dict]:
        where, params = self._where(tenant, job_id, filters, row_numbers)
        order, values = order_by(sort, _ROW_ORDER, "r.result->'input'")
        query = (
            f"SELECT r.row_no, r.source_row, r.status, r.result, r.retry_at {where}"
            f" ORDER BY {order}, r.row_no OFFSET %s LIMIT %s"
        )
        params += [*values, offset, limit]
        with self.store.connect() as connection:
            found = [dict(row) for row in connection.execute(query, params).fetchall()]
        for row in found:
            row["retry_at"] = row["retry_at"].isoformat() if row["retry_at"] else None
        # R9: an address suppressed after the check is never shown or exported.
        return mask_suppressed(SuppressionStore(self.store, tenant), found)

    def count_rows(self, tenant: str, job_id: UUID, filters: ResultFilter) -> int:
        where, params = self._where(tenant, job_id, filters, None)
        with self.store.connect() as connection:
            return connection.execute(f"SELECT count(*) AS n {where}", params).fetchone()["n"]

    def facets(self, tenant: str, job_id: UUID, filters: ResultFilter) -> dict:
        where, params = self._where(tenant, job_id, NO_FILTER, None)
        with self.store.connect() as connection:
            return filters.facets(connection, where, params, _ROW)

    @staticmethod
    def _where(tenant, job_id, filters, row_numbers) -> tuple[str, list]:
        where = (
            "FROM list_job_rows r JOIN list_jobs j ON j.id = r.job_id"
            " WHERE j.tenant = %s AND r.job_id = %s"
        )
        params: list = [tenant, job_id]
        if row_numbers is not None:
            where += " AND r.row_no = ANY(%s)"
            params.append(row_numbers)
        extra, values = filters.where(_ROW)
        return where + extra, [*params, *values]

    # ----- worker side -----------------------------------------------------------

    def claim(self, worker: str) -> dict | None:
        """Lease the next runnable job: queued, a lease that expired, or a due retry round."""
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT id FROM list_jobs WHERE (status = 'queued')"
                " OR (status = 'running' AND lease_until < now())"
                " OR (status = 'retry_wait' AND retry_at <= now())"
                " ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            job = connection.execute(
                "UPDATE list_jobs SET status = 'running', lease_until = %s,"
                " attempts = attempts + 1, started_at = coalesce(started_at, now()),"
                " updated_at = now() WHERE id = %s RETURNING *",
                (datetime.now(UTC) + LEASE, row["id"]),
            ).fetchone()
            content = connection.execute(
                "SELECT content, columns FROM list_imports WHERE id = %s", (job["import_id"],)
            ).fetchone()
        return {
            **dict(job),
            "content": bytes(content["content"]),
            "import_columns": content["columns"],
        }

    def checkpoint(
        self,
        job: dict,
        stage: str,
        results: list[tuple[int, int, str, dict]],
        processed: int,
        retries: dict[int, datetime] | None = None,
    ) -> bool:
        """Write row results and progress atomically. False if the job was cancelled.

        `retries` maps a row to its next check; rows without one are settled."""
        retries = retries or {}
        with self.store.connect() as connection:
            current = connection.execute(
                "SELECT status FROM list_jobs WHERE id = %s FOR UPDATE", (job["id"],)
            ).fetchone()
            if current is None or current["status"] != "running":
                return False
            for row_no, source_row, status, result in results:
                connection.execute(
                    "INSERT INTO list_job_rows (job_id, row_no, source_row, status, result,"
                    " retry_at) VALUES (%s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT (job_id, row_no) DO UPDATE SET"
                    " status = EXCLUDED.status, result = EXCLUDED.result,"
                    " retry_at = EXCLUDED.retry_at,"
                    " attempts = list_job_rows.attempts + 1, updated_at = now()",
                    (
                        job["id"],
                        row_no,
                        source_row,
                        status,
                        json.dumps(result),
                        retries.get(row_no),
                    ),
                )
            connection.execute(
                "UPDATE list_jobs SET stage = %s, processed = greatest(processed, %s),"
                " lease_until = %s, updated_at = now() WHERE id = %s",
                (stage, processed, datetime.now(UTC) + LEASE, job["id"]),
            )
        return True

    def heartbeat(self, job: dict) -> None:
        """Keep the lease while a paced chunk is still being checked."""
        with self.store.connect() as connection:
            connection.execute(
                "UPDATE list_jobs SET lease_until = %s WHERE id = %s AND status = 'running'",
                (datetime.now(UTC) + LEASE, job["id"]),
            )

    def due_rows(self, job_id, until: datetime) -> dict[int, tuple[int, datetime]]:
        """Rows whose next check is due: row number → (checks so far, first check)."""
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT row_no, attempts, first_checked_at FROM list_job_rows"
                " WHERE job_id = %s AND retry_at <= %s ORDER BY row_no",
                (job_id, until),
            ).fetchall()
        return {row["row_no"]: (row["attempts"], row["first_checked_at"]) for row in rows}

    def schedule_retry(self, job: dict) -> bool:
        """Park the job until its earliest pending row. False when no row is pending."""
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT min(retry_at) AS at FROM list_job_rows WHERE job_id = %s", (job["id"],)
            ).fetchone()
            if row["at"] is None:
                return False
            connection.execute(
                "UPDATE list_jobs SET status = 'retry_wait', stage = 'retrying',"
                " retry_round = retry_round + 1, retry_at = %s, lease_until = NULL,"
                " updated_at = now() WHERE id = %s AND status = 'running'",
                (row["at"], job["id"]),
            )
        return True

    def finish(self, job: dict, status: str = "completed", error: str | None = None) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "UPDATE list_jobs SET status = %s, stage = %s, error = %s, finished_at = now(),"
                " lease_until = NULL, updated_at = now() WHERE id = %s AND status = 'running'",
                (status, status, error, job["id"]),
            )


def _public(job: dict) -> dict:
    job.pop("content", None)
    for key in ("id", "import_id"):
        if key in job and job[key] is not None:
            job[key] = str(job[key])
    for key in ("created_at", "started_at", "finished_at", "updated_at", "retry_at", "lease_until"):
        if job.get(key) is not None:
            job[key] = job[key].isoformat()
    total = job.get("total") or 0
    job["percent"] = round(100 * job.get("processed", 0) / total, 1) if total else 100.0
    return job
