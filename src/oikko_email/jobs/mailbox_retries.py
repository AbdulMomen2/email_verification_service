"""Durable, leased, tenant-scoped recovery for explicit mailbox greylisting."""

import json
from uuid import UUID, uuid4

DELAY_SECONDS = (300, 900, 3600)
MAX_ATTEMPTS = len(DELAY_SECONDS)
LEASE_SECONDS = 45
FIXTURE_ROUTE = "synthetic-loopback-v1"

MIGRATION = """
CREATE TABLE IF NOT EXISTS mailbox_retries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id uuid NOT NULL REFERENCES verification_jobs(id) ON DELETE CASCADE,
    recipient text NOT NULL,
    route text NOT NULL,
    state text NOT NULL DEFAULT 'PENDING'
        CHECK (state IN ('PENDING','PROCESSING','RESOLVED','EXHAUSTED','CANCELLED')),
    attempt integer NOT NULL DEFAULT 0,
    due_at timestamptz NOT NULL,
    lease_token uuid,
    lease_until timestamptz,
    last_code text NOT NULL DEFAULT 'MAILBOX_GREYLISTED',
    UNIQUE (job_id, recipient, route)
);
CREATE INDEX IF NOT EXISTS mailbox_retries_due ON mailbox_retries (route, due_at, id)
    WHERE state IN ('PENDING','PROCESSING');
CREATE INDEX IF NOT EXISTS mailbox_retries_job ON mailbox_retries (job_id, id);
CREATE INDEX IF NOT EXISTS verification_job_rows_mailbox
    ON verification_job_rows (job_id, (payload->>'normalized_email'));
CREATE TABLE IF NOT EXISTS mailbox_retry_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retry_id uuid NOT NULL REFERENCES mailbox_retries(id) ON DELETE CASCADE,
    kind text NOT NULL,
    attempt integer NOT NULL,
    code text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS mailbox_retry_events_order ON mailbox_retry_events (retry_id, event_id);
"""


def _event(connection, retry: dict, kind: str, code: str) -> None:
    connection.execute(
        "INSERT INTO mailbox_retry_events (retry_id, kind, attempt, code) VALUES (%s,%s,%s,%s)",
        (retry["id"], kind, retry["attempt"], code),
    )


def enqueue_from_report(connection, job_id: UUID, route: str) -> None:
    connection.execute(
        """WITH queued AS (
               INSERT INTO mailbox_retries (job_id, recipient, route, due_at)
               SELECT DISTINCT job_id, payload->>'normalized_email', %s,
                    now() + make_interval(secs => %s)
               FROM verification_job_rows
               WHERE job_id = %s AND payload->>'mailbox_status' = 'MAILBOX_GREYLISTED'
                   AND payload->>'normalized_email' IS NOT NULL
               ON CONFLICT (job_id, recipient, route) DO NOTHING
               RETURNING id, attempt, last_code
           )
           INSERT INTO mailbox_retry_events (retry_id, kind, attempt, code)
           SELECT id, 'SCHEDULED', attempt, last_code FROM queued""",
        (route, DELAY_SECONDS[0], job_id),
    )


def _mark_no_more_retries(connection, row: dict) -> None:
    connection.execute(
        """UPDATE verification_job_rows
           SET payload = jsonb_set(payload, '{recommended_action}', '"REVIEW"')
           WHERE job_id = %s AND payload->>'normalized_email' = %s
             AND payload->>'recommended_action' = 'RETRY_LATER'""",
        (row["job_id"], row["recipient"]),
    )


class RetryStore:
    def __init__(self, jobs) -> None:
        self.jobs = jobs

    def claim(self, route: str) -> dict | None:
        tenants = self.jobs.processing_tenants()
        with self.jobs.connect() as connection:
            candidate = connection.execute(
                """SELECT q.id, job.tenant, job.profile, job.campaign_rules_version
                   FROM mailbox_retries q JOIN verification_jobs job ON job.id = q.job_id
                   WHERE q.route = %s AND job.state = 'COMPLETED'
                     AND (%s::text[] IS NULL OR job.tenant = ANY(%s))
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                     AND ((q.state = 'PENDING' AND q.due_at <= now())
                       OR (q.state = 'PROCESSING' AND q.lease_until <= now()))
                   ORDER BY q.due_at, q.id LIMIT 1 FOR NO KEY UPDATE OF job SKIP LOCKED""",
                (route, tenants, tenants),
            ).fetchone()
            if candidate is None:
                return None
            row = connection.execute(
                """SELECT * FROM mailbox_retries WHERE id = %s
                   AND ((state = 'PENDING' AND due_at <= now())
                     OR (state = 'PROCESSING' AND lease_until <= now())) FOR UPDATE""",
                (candidate["id"],),
            ).fetchone()
            if row is None:
                return None
            row.update(candidate)
            if row["attempt"] >= MAX_ATTEMPTS:
                connection.execute(
                    """UPDATE mailbox_retries SET state = 'EXHAUSTED',
                         last_code = 'LEASE_EXPIRED', lease_token = NULL, lease_until = NULL
                       WHERE id = %s""",
                    (row["id"],),
                )
                _mark_no_more_retries(connection, row)
                _event(connection, row, "EXHAUSTED", "LEASE_EXPIRED")
                return None
            if row["state"] == "PROCESSING":
                _event(connection, row, "LEASE_EXPIRED", "LEASE_EXPIRED")
            row["attempt"] += 1
            row["lease_token"] = uuid4()
            connection.execute(
                """UPDATE mailbox_retries SET state = 'PROCESSING', attempt = %s,
                    lease_token = %s, lease_until = now() + make_interval(secs => %s)
                    WHERE id = %s""",
                (row["attempt"], row["lease_token"], LEASE_SECONDS, row["id"]),
            )
            _event(connection, row, "CLAIMED", row["last_code"])
            return row

    def finish(self, claim: dict, decision: dict | None, code: str) -> bool:
        with self.jobs.connect() as connection:
            # Take the parent lock before the retry lock, as deletion does.
            live_job = connection.execute(
                """SELECT id FROM verification_jobs WHERE id = %s
                   AND (expires_at IS NULL OR expires_at > clock_timestamp()) FOR NO KEY UPDATE""",
                (claim["job_id"],),
            ).fetchone()
            if live_job is None:
                return False
            row = connection.execute(
                """SELECT * FROM mailbox_retries WHERE id = %s AND job_id = %s
                   AND lease_token = %s AND state = 'PROCESSING'
                   AND lease_until > clock_timestamp() FOR UPDATE""",
                (claim["id"], claim["job_id"], claim["lease_token"]),
            ).fetchone()
            if row is None:
                return False
            retryable = code in {
                "MAILBOX_GREYLISTED",
                "MAILBOX_TEMPORARY_FAILURE",
                "ADAPTER_UNAVAILABLE",
            }
            attempt = row["attempt"]
            state = (
                ("PENDING" if attempt < MAX_ATTEMPTS else "EXHAUSTED") if retryable else "RESOLVED"
            )
            delay = DELAY_SECONDS[attempt] if state == "PENDING" else 0
            connection.execute(
                """UPDATE mailbox_retries SET state = %s, last_code = %s, lease_token = NULL,
                    lease_until = NULL, due_at = now() + make_interval(secs => %s)
                    WHERE id = %s""",
                (state, code, delay, row["id"]),
            )
            _event(connection, row, "RESCHEDULED" if state == "PENDING" else state, code)
            if decision is not None:
                if state == "EXHAUSTED":
                    decision = {**decision, "recommended_action": "REVIEW"}
                connection.execute(
                    """UPDATE verification_job_rows SET payload = payload || %s::jsonb,
                       decision = %s WHERE job_id = %s
                         AND payload->>'normalized_email' = %s""",
                    (
                        json.dumps(decision),
                        decision["campaign_decision"],
                        row["job_id"],
                        row["recipient"],
                    ),
                )
                self._refresh_counts(connection, row["job_id"])
            elif state == "EXHAUSTED":
                _mark_no_more_retries(connection, row)
            return True

    @staticmethod
    def _refresh_counts(connection, job_id: UUID) -> None:
        connection.execute(
            """UPDATE verification_jobs SET counts = (
                 SELECT jsonb_build_object('full', count(*),
                    'targets', count(DISTINCT payload->>'normalized_email')
                        FILTER (WHERE decision = 'TARGET'),
                    'review', count(*) FILTER (WHERE decision = 'REVIEW'),
                    'rejected', count(*) FILTER (WHERE decision = 'REJECT'))
                 FROM verification_job_rows WHERE job_id = %s
               ), updated_at = now() WHERE id = %s""",
            (job_id, job_id),
        )

    def list_for_job(self, tenant: str, job_id: UUID, after: UUID | None, limit: int) -> list[dict]:
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT q.id, q.recipient, q.route, q.state, q.attempt, q.due_at, q.last_code
                   FROM mailbox_retries q JOIN verification_jobs job ON job.id = q.job_id
                   WHERE job.tenant = %s AND job.id = %s
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                     AND (%s::uuid IS NULL OR q.id > %s)
                   ORDER BY q.id LIMIT %s""",
                (tenant, job_id, after, after, limit),
            ).fetchall()

    def events(self, tenant: str, job_id: UUID, retry_id: UUID) -> list[dict]:
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT event.kind, event.attempt, event.code, event.occurred_at
                   FROM mailbox_retry_events event
                   JOIN mailbox_retries q ON q.id = event.retry_id
                   JOIN verification_jobs job ON job.id = q.job_id
                   WHERE job.tenant = %s AND job.id = %s AND q.id = %s
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                   ORDER BY event.event_id""",
                (tenant, job_id, retry_id),
            ).fetchall()

    def cancel(self, tenant: str, job_id: UUID, retry_id: UUID) -> bool:
        with self.jobs.connect() as connection:
            parent = connection.execute(
                """SELECT id FROM verification_jobs WHERE id = %s AND tenant = %s
                   AND (expires_at IS NULL OR expires_at > now()) FOR NO KEY UPDATE""",
                (job_id, tenant),
            ).fetchone()
            if parent is None:
                return False
            row = connection.execute(
                """UPDATE mailbox_retries AS q SET state = 'CANCELLED',
                     lease_token = NULL, lease_until = NULL, last_code = 'OPERATOR_CANCELLED'
                   FROM verification_jobs job WHERE q.id = %s AND q.job_id = job.id
                     AND job.id = %s AND job.tenant = %s AND q.state IN ('PENDING','PROCESSING')
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                   RETURNING q.id, q.attempt, q.recipient, q.job_id""",
                (retry_id, job_id, tenant),
            ).fetchone()
            if row is None:
                return False
            _mark_no_more_retries(connection, row)
            _event(connection, row, "CANCELLED", "OPERATOR_CANCELLED")
            return True
