"""PostgreSQL storage for tenant-scoped verification jobs."""

import json
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

import psycopg

from oikko_email.jobs.database import DatabasePoolSettings, DatabaseSettings, JobDatabase
from oikko_email.jobs.mailbox_retries import MIGRATION as RETRY_MIGRATION
from oikko_email.jobs.mailbox_retries import enqueue_from_report
from oikko_email.jobs.webhooks import MIGRATION as WEBHOOK_MIGRATION
from oikko_email.jobs.webhooks import record_terminal_event
from oikko_email.security.deployment import REGION_BINDING, DeploymentPolicy

MAX_ATTEMPTS = 3
LEASE_SECONDS = 120
MAX_QUEUED_PER_TENANT = 10
METADATA = (
    "id, CASE WHEN NOT upload_sealed THEN 'UPLOADING' ELSE state END AS state, "
    "profile, attempts, counts, error_code, created_at, updated_at, expires_at, "
    "dns_requested, mailbox_route, bulk_mode, submitted_rows, processed_rows, "
    "campaign_rules_version"
)
LIVE = "(expires_at IS NULL OR expires_at > now())"
FIRST_TARGET_ROWS = """source_row IN (
    SELECT min(candidate.source_row) FROM verification_job_rows AS candidate
    WHERE candidate.job_id = %s AND candidate.decision = 'TARGET'
    GROUP BY candidate.payload->>'normalized_email'
)"""

MIGRATION = """
CREATE TABLE IF NOT EXISTS verification_local_workspace (
    singleton boolean PRIMARY KEY CHECK (singleton),
    tenant text NOT NULL UNIQUE,
    token_digest text NOT NULL CHECK (token_digest ~ '^[0-9a-f]{64}$')
);
CREATE TABLE IF NOT EXISTS verification_jobs (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    request_key text NOT NULL,
    fingerprint text NOT NULL,
    profile text NOT NULL,
    dns_requested boolean NOT NULL DEFAULT false,
    mailbox_route text,
    input_csv bytea NOT NULL,
    state text NOT NULL DEFAULT 'QUEUED'
        CHECK (state IN ('QUEUED', 'PROCESSING', 'COMPLETED', 'FAILED')),
    attempts integer NOT NULL DEFAULT 0,
    lease_token uuid,
    lease_until timestamptz,
    run_after timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    counts jsonb,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant, request_key)
);
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS run_after timestamptz NOT NULL DEFAULT now();
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS expires_at timestamptz;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS dns_requested boolean NOT NULL DEFAULT false;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS mailbox_route text;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS campaign_rules_version text;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS bulk_mode boolean NOT NULL DEFAULT false;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS upload_sealed boolean NOT NULL DEFAULT true;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS submitted_rows integer;
ALTER TABLE verification_jobs ADD COLUMN IF NOT EXISTS processed_rows integer NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS verification_jobs_expiry
    ON verification_jobs (expires_at, id) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS verification_jobs_claim
    ON verification_jobs (created_at) WHERE state IN ('QUEUED', 'PROCESSING');
CREATE INDEX IF NOT EXISTS verification_jobs_tenant
    ON verification_jobs (tenant, created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS verification_job_rows (
    job_id uuid NOT NULL REFERENCES verification_jobs(id) ON DELETE CASCADE,
    source_row integer NOT NULL,
    decision text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (job_id, source_row)
);
CREATE INDEX IF NOT EXISTS verification_job_rows_decision
    ON verification_job_rows (job_id, decision, source_row);
"""


class IdempotencyConflict(Exception):
    """A request key was reused for a different upload."""


class JobExpired(Exception):
    """The request key belongs to an expired job awaiting purge."""


class QueueFull(Exception):
    """The tenant reached its active job budget."""


class JobStore:
    def __init__(
        self,
        dsn: str,
        retention_seconds: int | None = None,
        *,
        deployment: DeploymentPolicy | None = None,
        pool: DatabasePoolSettings | None = None,
    ) -> None:
        self.dsn = dsn
        self.deployment = deployment or DeploymentPolicy.from_environment()
        transport = self.deployment.database_options(dsn)
        if retention_seconds is None:
            retention_seconds = int(os.getenv("OIKKO_JOB_RETENTION_SECONDS", "86400"))
        if not 1 <= retention_seconds <= 30 * 86400:
            raise ValueError("Job retention must be between 1 second and 30 days")
        self.retention_seconds = retention_seconds
        self._database = JobDatabase(dsn, transport, pool or DatabasePoolSettings())

    @classmethod
    def from_settings(
        cls, settings: DatabaseSettings, *, deployment: DeploymentPolicy | None = None
    ) -> "JobStore":
        return cls(settings.dsn.get_secret_value(), deployment=deployment, pool=settings.pool)

    def _check_region(self, connection) -> None:
        row = connection.execute("SELECT region FROM oikko_deployment_region").fetchone()
        if (row["region"] if row else None) != self.deployment.region:
            raise psycopg.OperationalError("Job database deployment region mismatch")

    @contextmanager
    def connect(self):
        """Borrow a connection for a transaction in this deployment region."""
        with self._database.connect() as connection:
            self._check_region(connection)
            connection.commit()
            yield connection

    def processing_tenants(self) -> list[str] | None:
        if not self.deployment.region:
            return None
        return [
            name for name in self.deployment.tenant_regions if self.deployment.allows_tenant(name)
        ]

    def migrate(self) -> None:
        from oikko_email.jobs.bulk import MIGRATION as BULK_MIGRATION
        from oikko_email.jobs.workspace_access import MIGRATION as ACCESS_MIGRATION
        from oikko_email.pipeline.estimate import MIGRATION as RATE_MIGRATION
        from oikko_email.pipeline.queue import MIGRATION as QUEUE_MIGRATION
        from oikko_email.saas.access_requests import MIGRATION as REQUEST_MIGRATION
        from oikko_email.saas.audit_store import MIGRATION as AUDIT_MIGRATION
        from oikko_email.saas.credit_store import MIGRATION as CREDIT_MIGRATION
        from oikko_email.saas.evidence_store import MIGRATION as EVIDENCE_MIGRATION
        from oikko_email.saas.health_store import MIGRATION as HEALTH_MIGRATION
        from oikko_email.saas.idempotency import MIGRATION as REQUESTS_MIGRATION
        from oikko_email.saas.learning_store import MIGRATION as LEARNING_MIGRATION
        from oikko_email.saas.limits_store import MIGRATION as LIMITS_MIGRATION
        from oikko_email.saas.oauth_store import MIGRATION as OAUTH_MIGRATION
        from oikko_email.saas.operator_store import MIGRATION as OPERATOR_MIGRATION
        from oikko_email.saas.pacing_store import MIGRATION as PACING_MIGRATION
        from oikko_email.saas.schema import MIGRATION as APP_MIGRATION
        from oikko_email.saas.shared_answers import MIGRATION as SHARED_MIGRATION
        from oikko_email.saas.suppression_store import MIGRATION as SUPPRESSION_MIGRATION
        from oikko_email.saas.verification_store import MIGRATION as VERIFICATION_MIGRATION
        from oikko_email.saas.verification_store import ensure_partitions
        from oikko_email.saas.verifier_store import LIST_MIGRATION
        from oikko_email.saas.verifier_store import MIGRATION as VERIFIER_MIGRATION
        from oikko_email.saas.webhook_store import MIGRATION as LIST_WEBHOOK_MIGRATION

        with self._database.connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(507694411)")
            connection.execute(REGION_BINDING)
            if self.deployment.region:
                connection.execute(
                    "INSERT INTO oikko_deployment_region VALUES (true, %s) ON CONFLICT DO NOTHING",
                    (self.deployment.region,),
                )
            self._check_region(connection)
            connection.execute(MIGRATION)
            connection.execute(ACCESS_MIGRATION)
            connection.execute(RETRY_MIGRATION)
            connection.execute(BULK_MIGRATION)
            connection.execute(WEBHOOK_MIGRATION)
            connection.execute(APP_MIGRATION)
            connection.execute(VERIFIER_MIGRATION)
            connection.execute(LIST_MIGRATION)
            connection.execute(QUEUE_MIGRATION)
            connection.execute(CREDIT_MIGRATION)
            connection.execute(PACING_MIGRATION)
            connection.execute(SHARED_MIGRATION)
            connection.execute(LIMITS_MIGRATION)
            connection.execute(OPERATOR_MIGRATION)
            connection.execute(OAUTH_MIGRATION)
            connection.execute(RATE_MIGRATION)
            connection.execute(REQUESTS_MIGRATION)
            connection.execute(LIST_WEBHOOK_MIGRATION)
            connection.execute(LEARNING_MIGRATION)
            connection.execute(SUPPRESSION_MIGRATION)
            connection.execute(VERIFICATION_MIGRATION)
            connection.execute(EVIDENCE_MIGRATION)
            connection.execute(HEALTH_MIGRATION)
            connection.execute(AUDIT_MIGRATION)
            connection.execute(REQUEST_MIGRATION)
            ensure_partitions(connection)

    def local_workspace_exists(self) -> bool:
        with self.connect() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM verification_local_workspace WHERE singleton"
                ).fetchone()
                is not None
            )

    def register_local_workspace(self, digest: str) -> bool:
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO verification_local_workspace (singleton, tenant, token_digest)
                   VALUES (true, %s, %s) ON CONFLICT (singleton) DO NOTHING""",
                (f"local-{uuid4()}", digest),
            )
            return (
                connection.execute(
                    "SELECT 1 FROM verification_local_workspace WHERE token_digest = %s",
                    (digest,),
                ).fetchone()
                is not None
            )

    def enqueue(
        self,
        tenant: str,
        key: str,
        digest: str,
        profile: str,
        content: bytes,
        dns_requested: bool = False,
        *,
        bulk_mode: bool = False,
        submitted_rows: int | None = None,
        campaign_rules_version: str | None = None,
        retain: bool = False,
    ) -> dict:
        """Queue a job. `retain` keeps workspace runs until the user deletes them."""
        with self.connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant,))
            existing = connection.execute(
                f"SELECT {METADATA}, fingerprint, expires_at <= now() AS expired "
                "FROM verification_jobs WHERE tenant = %s AND request_key = %s",
                (tenant, key),
            ).fetchone()
            if existing is not None:
                if existing.pop("expired"):
                    raise JobExpired
                if existing.pop("fingerprint") != digest or existing["bulk_mode"] != bulk_mode:
                    raise IdempotencyConflict
                return existing
            if self._active_jobs(connection, tenant) >= MAX_QUEUED_PER_TENANT:
                raise QueueFull
            return connection.execute(
                f"""INSERT INTO verification_jobs (id, tenant, request_key, fingerprint,
                        profile, input_csv, dns_requested, expires_at, bulk_mode,
                        upload_sealed, submitted_rows, campaign_rules_version)
                    VALUES (%s, %s, %s, %s, %s, %s, %s,
                            CASE WHEN %s THEN NULL ELSE now() + make_interval(secs => %s) END,
                            %s, %s, %s, %s)
                    RETURNING {METADATA}""",
                (
                    uuid4(),
                    tenant,
                    key,
                    digest,
                    profile,
                    content,
                    dns_requested,
                    retain,
                    self.retention_seconds,
                    bulk_mode,
                    not bulk_mode,
                    0 if bulk_mode else submitted_rows,
                    campaign_rules_version,
                ),
            ).fetchone()

    @staticmethod
    def _active_jobs(connection, tenant: str) -> int:
        return connection.execute(
            "SELECT count(*) AS active FROM verification_jobs WHERE tenant = %s "
            f"AND state IN ('QUEUED', 'PROCESSING') AND {LIVE}",
            (tenant,),
        ).fetchone()["active"]

    def active_jobs(self, tenant: str) -> int:
        with self.connect() as connection:
            return self._active_jobs(connection, tenant)

    def list_jobs(self, tenant: str, limit: int, page: int) -> list[dict]:
        with self.connect() as connection:
            return connection.execute(
                f"SELECT {METADATA} FROM verification_jobs WHERE tenant = %s AND {LIVE} "
                "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
                (tenant, limit, (page - 1) * limit),
            ).fetchall()

    def get_job(self, tenant: str, job_id: UUID) -> dict | None:
        with self.connect() as connection:
            return connection.execute(
                f"SELECT {METADATA} FROM verification_jobs "
                f"WHERE tenant = %s AND id = %s AND {LIVE}",
                (tenant, job_id),
            ).fetchone()

    def callback_status(self, tenant: str, job_id: UUID) -> dict | None:
        with self.connect() as connection:
            return connection.execute(
                f"""SELECT event.id, event.attempts, event.last_status, event.outcome,
                    event.occurred_at,
                    CASE WHEN event.outcome IS NULL THEN event.due_at END AS next_attempt_at
                    FROM verification_webhook_events AS event JOIN verification_jobs AS job
                      ON job.id = event.job_id
                    WHERE job.tenant = %s AND job.id = %s AND {LIVE}""",
                (tenant, job_id),
            ).fetchone()

    def delete_job(self, tenant: str, job_id: UUID) -> bool:
        with self.connect() as connection:
            return (
                connection.execute(
                    "DELETE FROM verification_jobs WHERE tenant = %s AND id = %s",
                    (tenant, job_id),
                ).rowcount
                == 1
            )

    def purge_expired(self, limit: int = 100) -> int:
        if not 1 <= limit <= 1000:
            raise ValueError("Purge batch must contain between 1 and 1000 jobs")
        with self.connect() as connection:
            return connection.execute(
                """WITH expired AS (
                    SELECT id FROM verification_jobs
                    WHERE expires_at <= now()
                    ORDER BY expires_at, id LIMIT %s FOR UPDATE SKIP LOCKED
                )
                DELETE FROM verification_jobs AS job USING expired WHERE job.id = expired.id""",
                (limit,),
            ).rowcount

    def claim(self) -> dict | None:
        tenants = self.processing_tenants()
        with self.connect() as connection:
            exhausted = connection.execute(
                f"""WITH stale AS (
                    SELECT id FROM verification_jobs
                    WHERE state = 'PROCESSING' AND lease_until <= now() AND attempts >= %s
                      AND {LIVE} AND (%s::text[] IS NULL OR tenant = ANY(%s))
                    ORDER BY lease_until, id LIMIT 100 FOR UPDATE SKIP LOCKED
                   )
                   UPDATE verification_jobs AS job SET state = 'FAILED',
                   error_code = 'RETRIES_EXHAUSTED', lease_token = NULL, lease_until = NULL,
                   updated_at = now() FROM stale WHERE job.id = stale.id RETURNING job.id""",
                (MAX_ATTEMPTS, tenants, tenants),
            ).fetchall()
            for job in exhausted:
                record_terminal_event(connection, job["id"])
            return connection.execute(
                f"""WITH eligible AS (
                    SELECT id FROM verification_jobs
                    WHERE attempts < %s AND {LIVE} AND upload_sealed
                    AND (%s::text[] IS NULL OR tenant = ANY(%s)) AND (
                        (state = 'QUEUED' AND run_after <= now())
                        OR (state = 'PROCESSING' AND lease_until <= now())
                    )
                    ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE verification_jobs AS job
                SET state = 'PROCESSING', attempts = attempts + 1, lease_token = %s,
                    lease_until = now() + make_interval(secs => %s), updated_at = now()
                FROM eligible WHERE job.id = eligible.id
                RETURNING job.id, job.tenant, job.lease_token, job.profile, job.input_csv,
                          job.attempts, job.dns_requested, job.bulk_mode,
                          job.submitted_rows, job.processed_rows, job.campaign_rules_version""",
                (MAX_ATTEMPTS, tenants, tenants, uuid4(), LEASE_SECONDS),
            ).fetchone()

    def commit_report(
        self, job: dict, output: Path, counts: dict, retry_route: str | None = None
    ) -> bool:
        with self.connect() as connection:
            owned = connection.execute(
                f"""SELECT id FROM verification_jobs
                   WHERE id = %s AND {LIVE} AND state = 'PROCESSING' AND lease_token = %s
                     AND lease_until > now() FOR UPDATE""",
                (job["id"], job["lease_token"]),
            ).fetchone()
            if not owned:
                return False
            with (
                output.open(encoding="utf-8") as source,
                connection.cursor().copy(
                    "COPY verification_job_rows (job_id, source_row, decision, payload) FROM STDIN"
                ) as copy,
            ):
                for line in source:
                    record = json.loads(line)
                    copy.write_row(
                        (job["id"], record["source_row"], record["campaign_decision"], line)
                    )
            if retry_route:
                enqueue_from_report(connection, job["id"], retry_route)
            connection.execute(
                """UPDATE verification_jobs SET state = 'COMPLETED', counts = %s::jsonb,
                   mailbox_route = %s,
                   processed_rows = %s, submitted_rows = coalesce(submitted_rows, %s),
                   lease_token = NULL, lease_until = NULL, error_code = NULL, updated_at = now()
                   WHERE id = %s""",
                (json.dumps(counts), retry_route, counts["full"], counts["full"], job["id"]),
            )
            record_terminal_event(connection, job["id"])
            return True

    def fail(self, job: dict, code: str, retryable: bool) -> None:
        requeue = retryable and job["attempts"] < MAX_ATTEMPTS
        with self.connect() as connection:
            updated = connection.execute(
                f"""UPDATE verification_jobs SET state = %s, error_code = %s, lease_token = NULL,
                   lease_until = NULL, run_after = now() + make_interval(secs => %s),
                   updated_at = now() WHERE id = %s AND lease_token = %s AND {LIVE}
                     AND lease_until > now()""",
                (
                    "QUEUED" if requeue else "FAILED",
                    code,
                    5 * 2 ** job["attempts"],
                    job["id"],
                    job["lease_token"],
                ),
            )
            if updated.rowcount and not requeue:
                record_terminal_event(connection, job["id"])

    def release(self, job: dict) -> None:
        with self.connect() as connection:
            connection.execute(
                """UPDATE verification_jobs SET state = 'QUEUED', lease_token = NULL,
                   lease_until = NULL, attempts = attempts - 1, updated_at = now()
                   WHERE id = %s AND lease_token = %s AND state = 'PROCESSING'""",
                (job["id"], job["lease_token"]),
            )

    def record_submitted_rows(self, job: dict, submitted_rows: int) -> bool:
        with self.connect() as connection:
            return (
                connection.execute(
                    f"""UPDATE verification_jobs SET submitted_rows = %s, updated_at = now()
                        WHERE id = %s AND lease_token = %s AND {LIVE} AND lease_until > now()
                          AND state = 'PROCESSING' AND submitted_rows IS NULL""",
                    (submitted_rows, job["id"], job["lease_token"]),
                ).rowcount
                == 1
            )

    @staticmethod
    def read_rows(connection, tenant, job_id, decision, after, limit) -> list[dict]:
        return connection.execute(
            """SELECT result.source_row, result.payload FROM verification_job_rows AS result
                   JOIN verification_jobs AS job ON job.id = result.job_id
                   WHERE job.tenant = %s AND job.id = %s AND result.source_row > %s
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                     AND (%s::text IS NULL OR result.decision = %s)
                   ORDER BY result.source_row LIMIT %s""",
            (tenant, job_id, after, decision, decision, limit),
        ).fetchall()

    def results(
        self, tenant: str, job_id: UUID, decision: str | None, after: int, limit: int
    ) -> list[dict]:
        with self.connect() as connection:
            return self.read_rows(connection, tenant, job_id, decision, after, limit)

    def result_at(self, tenant: str, job_id: UUID, source_row: int) -> dict | None:
        with self.connect() as connection:
            row = connection.execute(
                f"""SELECT result.payload FROM verification_job_rows AS result
                   JOIN verification_jobs AS job ON job.id = result.job_id
                   WHERE job.tenant = %s AND job.id = %s AND result.source_row = %s AND {LIVE}""",
                (tenant, job_id, source_row),
            ).fetchone()
        return row["payload"] if row else None

    def evidence_summary(self, tenant: str, job_id: UUID) -> dict | None:
        with self.connect() as connection:
            return connection.execute(
                f"""SELECT count(result.source_row) AS processed_rows,
                   count(*) FILTER (WHERE payload->'reason_codes' ? 'SYNTAX_OK') AS syntax_accepted,
                   count(*) FILTER (WHERE payload->>'routing_status' IN
                       ('MX_PRESENT', 'IMPLICIT_MX')) AS routed,
                   count(*) FILTER (WHERE payload->>'routing_status' IN
                       ('DNS_TIMEOUT', 'DNS_TEMPORARY_FAILURE', 'DNS_BUDGET_EXHAUSTED'))
                       AS dns_inconclusive,
                   count(*) FILTER (WHERE coalesce(payload->>'mailbox_status' = 'MAILBOX_ACCEPTED',
                       payload->'reason_codes' ? 'MAILBOX_ACCEPTED')) AS mailbox_confirmed,
                   count(*) FILTER (WHERE result.source_row IS NOT NULL AND
                       coalesce(payload->>'mailbox_status' = 'MAILBOX_UNCHECKED',
                       payload->'reason_codes' ? 'MAILBOX_UNCHECKED')) AS mailbox_unchecked
                   FROM verification_jobs AS job
                   LEFT JOIN verification_job_rows AS result ON result.job_id = job.id
                   WHERE job.tenant = %s AND job.id = %s AND {LIVE}
                   GROUP BY job.id""",
                (tenant, job_id),
            ).fetchone()

    def export(self, tenant: str, job_id: UUID, decision: str | None):
        with self.connect() as connection, connection.cursor(name="verification_export") as cursor:
            cursor.execute(
                f"""SELECT result.payload FROM verification_job_rows AS result
                   JOIN verification_jobs AS job ON job.id = result.job_id
                   WHERE job.tenant = %s AND job.id = %s
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                     AND (%s::text IS NULL OR result.decision = %s)
                     AND (%s::text IS DISTINCT FROM 'TARGET' OR {FIRST_TARGET_ROWS})
                   ORDER BY result.source_row""",
                (tenant, job_id, decision, decision, decision, job_id),
            )
            for record in cursor:
                yield record["payload"]
