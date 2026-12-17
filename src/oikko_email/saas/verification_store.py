"""PostgreSQL storage for probe attempts, provider canaries, lookups that finish later,
and the clock of periodic tasks."""

import json
import logging
from datetime import UTC, datetime, timedelta

import psycopg

from oikko_email import settings
from oikko_email.saas.result_filter import NO_FILTER, ResultFilter, order_by, status_now

logger = logging.getLogger(__name__)

MIGRATION = """
CREATE TABLE IF NOT EXISTS verification_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY,
    tenant text NOT NULL,
    email text NOT NULL,
    status text NOT NULL,
    sub_status text NOT NULL,
    smtp_code integer,
    enhanced_code text,
    reply_text text NOT NULL DEFAULT '',
    mx_used text,
    probe_ip inet,
    provider_class text,
    latency_ms integer,
    attempt integer NOT NULL,
    confidence real,
    reasons text[] NOT NULL DEFAULT '{}',
    verified_at timestamptz NOT NULL DEFAULT now()
) PARTITION BY RANGE (verified_at);
CREATE TABLE IF NOT EXISTS verification_attempts_default
    PARTITION OF verification_attempts DEFAULT;
CREATE INDEX IF NOT EXISTS verification_attempts_email
    ON verification_attempts (tenant, email, verified_at DESC);
CREATE TABLE IF NOT EXISTS provider_canaries (
    provider text NOT NULL,
    probe_identity text NOT NULL,
    status text NOT NULL,
    detail text NOT NULL DEFAULT '',
    trusted boolean NOT NULL DEFAULT true,
    checked_at timestamptz NOT NULL DEFAULT now(),
    last_ok_at timestamptz,
    drifted_since timestamptz,
    PRIMARY KEY (provider, probe_identity)
);
CREATE TABLE IF NOT EXISTS lookup_requests (
    id text PRIMARY KEY,
    tenant text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('verify', 'find')),
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    result jsonb NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    errors integer NOT NULL DEFAULT 0,
    retry_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS lookup_requests_due ON lookup_requests (retry_at)
    WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS lookup_requests_tenant
    ON lookup_requests (tenant, kind, created_at DESC);
CREATE TABLE IF NOT EXISTS service_tasks (
    name text PRIMARY KEY,
    last_run timestamptz NOT NULL
);
"""


def _now() -> datetime:
    return datetime.now(UTC)


def _month(moment: datetime, offset: int = 0) -> datetime:
    index = moment.year * 12 + moment.month - 1 + offset
    return datetime(index // 12, index % 12 + 1, 1, tzinfo=UTC)


def ensure_partitions(connection, now: datetime | None = None, *, ahead: int = 2) -> None:
    """Create this month's partition and the next ones. Rows still land in the default
    partition if this ever falls behind."""
    for offset in range(ahead + 1):
        start, end = _month(now or _now(), offset), _month(now or _now(), offset + 1)
        try:
            with connection.transaction():
                connection.execute(
                    f"CREATE TABLE IF NOT EXISTS verification_attempts_{start:%Y_%m}"
                    " PARTITION OF verification_attempts"
                    f" FOR VALUES FROM ('{start.isoformat()}') TO ('{end.isoformat()}')"
                )
        except psycopg.errors.CheckViolation:
            logger.warning("attempt_partition_skipped month=%s", f"{start:%Y-%m}")


def drop_old_partitions(connection, months: int, now: datetime | None = None) -> int:
    """Delete attempt history older than `months` whole months."""
    cutoff = _month(now or _now(), -months)
    rows = connection.execute(
        "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid"
        " WHERE i.inhparent = 'verification_attempts'::regclass"
        " AND c.relname ~ '^verification_attempts_[0-9]{4}_[0-9]{2}$'"
    ).fetchall()
    dropped = 0
    for row in rows:
        year, month = map(int, row["relname"].rsplit("_", 2)[1:])
        if datetime(year, month, 1, tzinfo=UTC) < cutoff:
            connection.execute(f'DROP TABLE "{row["relname"]}"')
            dropped += 1
    connection.execute(
        "DELETE FROM verification_attempts_default WHERE verified_at < %s", (cutoff,)
    )
    return dropped


class AttemptStore:
    """Append-only record of every mailbox probe (spec SMTP-6, RETRY-2)."""

    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def record(self, attempts: list[dict]) -> None:
        with self.store.connect() as connection:
            for item in attempts:
                connection.execute(
                    "INSERT INTO verification_attempts (tenant, email, status, sub_status,"
                    " smtp_code, enhanced_code, reply_text, mx_used, probe_ip, provider_class,"
                    " latency_ms, confidence, reasons, attempt)"
                    " SELECT %(tenant)s, %(email)s, %(status)s, %(sub_status)s, %(smtp_code)s,"
                    " %(enhanced_code)s, %(reply_text)s, %(mx_used)s, %(probe_ip)s,"
                    " %(provider_class)s, %(latency_ms)s, %(confidence)s, %(reasons)s,"
                    # Attempt number within one greylisting window.
                    " 1 + (SELECT count(*) FROM verification_attempts WHERE tenant = %(tenant)s"
                    " AND email = %(email)s AND verified_at > now() - interval '24 hours')",
                    {
                        **item,
                        "tenant": self.tenant,
                        "probe_ip": item["probe_ip"] or None,
                        "reply_text": (item["reply_text"] or "").replace("\x00", ""),
                    },
                )

    def for_email(self, email: str, limit: int = 50) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT status, sub_status, smtp_code, enhanced_code, reply_text, mx_used,"
                " host(probe_ip) AS probe_ip, provider_class, latency_ms, attempt, confidence,"
                " reasons, verified_at FROM verification_attempts"
                " WHERE tenant = %s AND email = %s ORDER BY verified_at DESC, id DESC LIMIT %s",
                (self.tenant, email, limit),
            ).fetchall()
        return [{**row, "verified_at": row["verified_at"].isoformat()} for row in rows]


class CanaryStore:
    """Canary state per provider and probe identity (spec PROV-2)."""

    def __init__(self, store, identity: str) -> None:
        self.store = store
        self.identity = identity

    def save(self, report) -> bool:
        """Store a run. True when this run is the one that found the drift."""
        with self.store.connect() as connection:
            before = connection.execute(
                "SELECT trusted, last_ok_at FROM provider_canaries"
                " WHERE provider = %s AND probe_identity = %s FOR UPDATE",
                (report.provider, self.identity),
            ).fetchone()
            was_trusted = before["trusted"] if before else True
            # Only a clean run restores trust; no answer proves nothing either way.
            trusted = {"ok": True, "drifted": False}.get(report.status, was_trusted)
            connection.execute(
                "INSERT INTO provider_canaries (provider, probe_identity, status, detail,"
                " trusted, last_ok_at, drifted_since) VALUES (%(provider)s, %(identity)s,"
                " %(status)s, %(detail)s, %(trusted)s,"
                " CASE WHEN %(status)s = 'ok' THEN now() END,"
                " CASE WHEN NOT %(trusted)s THEN now() END)"
                " ON CONFLICT (provider, probe_identity) DO UPDATE SET"
                " status = EXCLUDED.status, detail = EXCLUDED.detail,"
                " trusted = EXCLUDED.trusted, checked_at = now(),"
                " last_ok_at = coalesce(EXCLUDED.last_ok_at, provider_canaries.last_ok_at),"
                " drifted_since = CASE WHEN EXCLUDED.trusted THEN NULL ELSE"
                " coalesce(provider_canaries.drifted_since, now()) END",
                {
                    "provider": report.provider,
                    "identity": self.identity,
                    "status": report.status,
                    "detail": report.detail,
                    "trusted": trusted,
                },
            )
            newly_drifted = was_trusted and not trusted
            if newly_drifted:
                # Accepts cached since the last clean run may be false.
                connection.execute(
                    "DELETE FROM verifier_results WHERE status = 'valid'"
                    " AND result->>'provider_class' = %s"
                    " AND (%s::timestamptz IS NULL OR checked_at > %s)",
                    (
                        report.provider,
                        before["last_ok_at"] if before else None,
                        before["last_ok_at"] if before else None,
                    ),
                )
        return newly_drifted

    def keep_only(self, providers: list[str]) -> None:
        """Forget providers whose canaries were removed from the configuration."""
        with self.store.connect() as connection:
            connection.execute(
                "DELETE FROM provider_canaries WHERE probe_identity = %s"
                " AND NOT (provider = ANY(%s))",
                (self.identity, providers),
            )

    def all(self) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT provider, status, detail, trusted, checked_at, drifted_since"
                " FROM provider_canaries WHERE probe_identity = %s ORDER BY provider",
                (self.identity,),
            ).fetchall()
        return [
            {
                **row,
                "checked_at": row["checked_at"].isoformat(),
                "drifted_since": row["drifted_since"].isoformat() if row["drifted_since"] else None,
            }
            for row in rows
        ]


_PERSON = (
    "coalesce(nullif(payload->>'full_name', ''),"
    " concat_ws(' ', payload->>'first_name', payload->>'last_name'))"
)
_COMPANY = (
    "coalesce(nullif(payload->>'domain', ''), nullif(payload->>'website', ''),"
    " nullif(payload->>'company', ''))"
)
_LOOKUP = {
    "status": status_now(
        "result->>'status'",
        "lower(coalesce(result->>'normalized', result->>'email'))",
        "lookup_requests.tenant",
    ),
    "provider": "coalesce(result->>'provider_class', 'none')",
    "gateway": "coalesce(result->>'gateway_type', result->'verification'->>'gateway_type', 'none')",
    "checked": "created_at",
    "text": f"concat_ws(' ', payload->>'email', {_PERSON}, payload->>'domain',"
    " payload->>'website', payload->>'company', result->>'email')",
}
_LOOKUP_ORDER = {
    **{key: _LOOKUP[key] for key in ("status", "provider", "checked")},
    "confidence": "(result->>'confidence')::numeric",
    "email": "lower(nullif(coalesce(result->>'email', payload->>'email'), ''))",
    "person": f"lower({_PERSON})",
    "company": f"lower({_COMPANY})",
}


class LookupStore:
    """Single lookups: the workspace's recent results, and the ones still being checked
    after the response (spec API-2)."""

    LEASE = timedelta(minutes=10)

    def __init__(self, store) -> None:
        self.store = store
        self.retention = timedelta(days=settings.get("retention.lookup_days", 30))

    def create(
        self,
        request_id: str,
        tenant: str,
        kind: str,
        payload: dict,
        result: dict,
        *,
        attempts: int,
        retry_at: datetime | None,
    ) -> None:
        """Keep a lookup. Without `retry_at` the answer is final."""
        done = retry_at is None
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO lookup_requests (id, tenant, kind, payload, result, attempts,"
                " retry_at, expires_at, status, finished_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    request_id,
                    tenant,
                    kind,
                    json.dumps(payload),
                    json.dumps(result),
                    attempts,
                    retry_at,
                    _now() + self.retention,
                    "done" if done else "pending",
                    _now() if done else None,
                ),
            )

    def search(
        self,
        tenant: str,
        kind: str,
        *,
        filters: ResultFilter = NO_FILTER,
        ids: list[str] | None = None,
        sort: str = "-checked",
        offset: int = 0,
        limit: int = 50,
    ) -> dict:
        """One page of the kept lookups, and how many match."""
        source, params = self._source(tenant, kind, filters, ids)
        order, values = order_by(sort, _LOOKUP_ORDER)
        with self.store.connect() as connection:
            total = connection.execute(f"SELECT count(*) AS n {source}", params).fetchone()["n"]
            rows = connection.execute(
                "SELECT id, kind, status, payload, result, retry_at, created_at, finished_at"
                f" {source} ORDER BY {order}, created_at DESC, id OFFSET %s LIMIT %s",
                [*params, *values, offset, limit],
            ).fetchall()
        return {"total": total, "rows": [dict(row) for row in rows]}

    def facets(self, tenant: str, kind: str, filters: ResultFilter) -> dict:
        source, params = self._source(tenant, kind, NO_FILTER, None)
        with self.store.connect() as connection:
            return filters.facets(connection, source, params, _LOOKUP)

    def delete(
        self, tenant: str, kind: str | None, filters: ResultFilter, ids: list[str] | None
    ) -> int:
        source, params = self._source(tenant, kind, filters, ids)
        with self.store.connect() as connection:
            return connection.execute(f"DELETE {source}", params).rowcount

    @staticmethod
    def _source(tenant, kind, filters, ids) -> tuple[str, list]:
        source = "FROM lookup_requests WHERE tenant = %s AND expires_at > now()"
        params: list = [tenant]
        if kind:
            source += " AND kind = %s"
            params.append(kind)
        if ids is not None:
            source += " AND id = ANY(%s)"
            params.append(ids)
        where, values = filters.where(_LOOKUP)
        return source + where, [*params, *values]

    def get(self, tenant: str, request_id: str) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT id, kind, status, payload, result, retry_at, created_at, finished_at"
                " FROM lookup_requests WHERE tenant = %s AND id = %s AND expires_at > now()",
                (tenant, request_id),
            ).fetchone()
        return dict(row) if row else None

    def claim(self) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "UPDATE lookup_requests SET retry_at = %s WHERE id = ("
                " SELECT id FROM lookup_requests WHERE status = 'pending' AND retry_at <= now()"
                " ORDER BY retry_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *",
                (_now() + self.LEASE,),
            ).fetchone()
        return dict(row) if row else None

    def pending(self, request_id: str) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT * FROM lookup_requests WHERE id = %s AND status = 'pending'", (request_id,)
            ).fetchone()
        return dict(row) if row else None

    def save(
        self, request_id: str, result: dict, *, attempts: int, retry_at: datetime | None
    ) -> bool:
        """Store a new answer. True only for the call that finished the request, so a
        lookup answered twice is billed once."""
        with self.store.connect() as connection:
            changed = connection.execute(
                "UPDATE lookup_requests SET result = %s, attempts = greatest(attempts, %s),"
                " retry_at = %s, status = CASE WHEN %s THEN 'done' ELSE 'pending' END,"
                " finished_at = CASE WHEN %s THEN now() END"
                " WHERE id = %s AND status = 'pending'",
                (
                    json.dumps(result),
                    attempts,
                    retry_at,
                    retry_at is None,
                    retry_at is None,
                    request_id,
                ),
            ).rowcount
        return bool(changed) and retry_at is None

    def error(self, request_id: str, *, limit: int = 5) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "UPDATE lookup_requests SET errors = errors + 1,"
                " retry_at = now() + interval '5 minutes',"
                " status = CASE WHEN errors + 1 >= %s THEN 'failed' ELSE status END,"
                " finished_at = CASE WHEN errors + 1 >= %s THEN now() END"
                " WHERE id = %s AND status = 'pending'",
                (limit, limit, request_id),
            )


def claim_task(store, name: str, every_s: float) -> bool:
    """True for one worker, at most once per `every_s`, across all processes."""
    with store.connect() as connection:
        row = connection.execute(
            "INSERT INTO service_tasks (name, last_run) VALUES (%s, now())"
            " ON CONFLICT (name) DO UPDATE SET last_run = now()"
            " WHERE service_tasks.last_run <= now() - make_interval(secs => %s)"
            " RETURNING name",
            (name, every_s),
        ).fetchone()
    return row is not None


def purge(store, history_months: int) -> None:
    """Hourly housekeeping: expired cache rows, finished lookups, old attempt history."""
    from oikko_email.saas.audit_store import purge_audit
    from oikko_email.saas.idempotency import purge as purge_requests
    from oikko_email.saas.learning_store import purge as purge_learning
    from oikko_email.saas.verifier_store import PostgresVerifierCache

    PostgresVerifierCache(store, "").purge_expired()
    with store.connect() as connection:
        connection.execute("DELETE FROM lookup_requests WHERE expires_at <= now()")
        purge_audit(connection)
        purge_requests(connection)
        purge_learning(connection)
        connection.execute("DELETE FROM queue_rate WHERE minute < now() - interval '1 day'")
        ensure_partitions(connection)
        drop_old_partitions(connection, history_months)
