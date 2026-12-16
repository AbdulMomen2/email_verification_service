"""PostgreSQL persistence for imports, list jobs and per-row results."""

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from oikko_email.ingest import Mapping, Table
from oikko_email.pipeline.advice import advice, grouped
from oikko_email.saas.limits_store import LimitStore
from oikko_email.saas.result_filter import NO_FILTER, ResultFilter, order_by, status_now
from oikko_email.saas.suppression_store import SuppressionStore, mask_suppressed

IMPORT_RETENTION = timedelta(days=7)
_ROW = {
    "status": status_now(
        "r.status", "lower(coalesce(r.result->>'normalized', r.result->>'email'))", "j.tenant"
    ),
    "provider": "coalesce(r.provider, r.result->>'provider_class',"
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


QUALITY = {
    "invalid": "Most of the first addresses in this list do not exist, so it was stopped."
    " Remove old or guessed addresses and upload the rest as a new list.",
    "opted_out": "Too many people in this list asked not to be contacted, so it was stopped."
    " Remove them and upload the rest as a new list.",
}


class ListRefused(ValueError):
    """This list may not go on."""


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
        """Raises `LimitReached` when the workspace may not start another list."""
        LimitStore(self.store, tenant).take(total, new_list=True)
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
            job["credits"] = connection.execute(
                "SELECT coalesce(-sum(amount), 0)::bigint AS n FROM credit_ledger"
                " WHERE tenant = %s AND kind = 'list' AND ref = %s",
                (tenant, str(job_id)),
            ).fetchone()["n"]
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
            "SELECT coalesce(provider, result->>'provider_class',"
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
                " AND status IN ('queued', 'running', 'retry_wait', 'paused')",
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
                "SELECT j.*, i.columns FROM list_jobs j JOIN list_imports i ON i.id = j.import_id"
                " WHERE j.tenant = %s AND j.id = %s FOR UPDATE OF j",
                (tenant, job_id),
            ).fetchone()
            if job is None or job["status"] not in {"completed", "failed", "cancelled", "paused"}:
                return None
            if job["pause_reason"] in {"invalid", "opted_out"}:
                raise ListRefused(QUALITY[job["pause_reason"]])
            status = "queued" if job["prepared"] < job["total"] else "running"
            again = status == "running" and job["status"] != "paused"
            if again and not self._requeue(connection, job):
                return None
            connection.execute(
                "UPDATE list_jobs SET status = %s, stage = %s, error = NULL, finished_at = NULL,"
                " lease_until = NULL, retry_at = NULL, pause_reason = NULL, ready_at = now(),"
                " updated_at = now()"
                " WHERE id = %s",
                (status, "queued" if status == "queued" else "processing", job_id),
            )
        return status

    @staticmethod
    def _requeue(connection, job: dict) -> bool:
        """Tasks for everything without a final answer, each with a full retry schedule."""
        mapping = Mapping.from_columns(job["columns"], dict(job["mapping"]))
        rows = connection.execute(
            "SELECT row_no, source_row, result FROM list_job_rows WHERE job_id = %s"
            " AND (status = 'unknown' OR retry_at IS NOT NULL)"
            " AND NOT result ? 'duplicate_of'",
            (job["id"],),
        ).fetchall()
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE row_tasks SET checks = 0, errors = 0, first_at = now(), due_at = now(),"
                " leased_by = NULL WHERE job_id = %s",
                (job["id"],),
            )
            left = cursor.rowcount
            cursor.executemany(
                "INSERT INTO row_tasks (job_id, row_no, source_row, tenant, domain, fields,"
                " cells, due_at) VALUES (%s, %s, %s, %s, %s, %s, %s, now()) ON CONFLICT DO NOTHING",
                [
                    (job["id"], task.row_no, task.source_row, job["tenant"], task.domain,
                     Jsonb(task.fields), Jsonb(task.cells))
                    for task in (_task_of(row, mapping) for row in rows)
                ],
            )  # fmt: skip
        return bool(left or rows)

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
        shown = mask_suppressed(SuppressionStore(self.store, tenant), found)
        return [{**row, "send": advice(row["status"])} for row in shown]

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


def _public(job: dict) -> dict:
    job.pop("content", None)
    for key in ("id", "import_id"):
        if key in job and job[key] is not None:
            job[key] = str(job[key])
    for key in ("created_at", "started_at", "finished_at", "updated_at", "retry_at", "lease_until"):
        if job.get(key) is not None:
            job[key] = job[key].isoformat()
    total = job.get("total") or 0
    job["groups"] = grouped(job.get("counts", {}))
    job["percent"] = round(100 * job.get("processed", 0) / total, 1) if total else 100.0
    return job


def _task_of(row: dict, mapping: Mapping):
    from oikko_email.ingest import record_of
    from oikko_email.pipeline.prepare import make_task

    record = record_of(row["source_row"], row["result"].get("input") or [], mapping)
    return make_task(row["row_no"], record, namesake=False)
