"""PostgreSQL storage for the verifier and finder: result cache, domain facts,
bounce feedback, learned domain patterns and usage metering.

Address results and bounces are tenant-scoped. Domain facts (catch-all state) and
learned domain patterns describe companies' mail servers, not people, and are
shared so every tenant benefits from fewer probes.
"""

import json
from datetime import UTC, date, datetime, timedelta

MIGRATION = """
CREATE TABLE IF NOT EXISTS verifier_results (
    tenant text NOT NULL,
    normalized_email text NOT NULL,
    status text NOT NULL,
    result jsonb NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant, normalized_email)
);
CREATE INDEX IF NOT EXISTS verifier_results_expiry ON verifier_results (expires_at);
CREATE TABLE IF NOT EXISTS verifier_domains (
    domain text PRIMARY KEY,
    facts jsonb NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS verifier_bounces (
    tenant text NOT NULL,
    normalized_email text NOT NULL,
    source text NOT NULL DEFAULT 'import',
    observed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, normalized_email)
);
CREATE TABLE IF NOT EXISTS finder_domain_patterns (
    domain text NOT NULL,
    pattern text NOT NULL,
    verified integer NOT NULL DEFAULT 0,
    observed integer NOT NULL DEFAULT 0,
    last_seen timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (domain, pattern)
);
CREATE TABLE IF NOT EXISTS service_usage (
    tenant text NOT NULL,
    day date NOT NULL,
    kind text NOT NULL,
    count bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant, day, kind)
);
"""


def _now() -> datetime:
    return datetime.now(UTC)


class PostgresVerifierCache:
    """Implements `verification.engine.VerificationCache` for one tenant."""

    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def get(self, address: str) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT result FROM verifier_results WHERE tenant = %s AND normalized_email = %s"
                " AND expires_at > now()",
                (self.tenant, address),
            ).fetchone()
        return row["result"] if row else None

    def put(self, address: str, value: dict, ttl_s: int) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO verifier_results"
                " (tenant, normalized_email, status, result, expires_at)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant, normalized_email) DO UPDATE SET"
                " status = EXCLUDED.status, result = EXCLUDED.result, checked_at = now(),"
                " expires_at = EXCLUDED.expires_at",
                (
                    self.tenant,
                    address,
                    value["status"],
                    json.dumps(value),
                    _now() + timedelta(seconds=ttl_s),
                ),
            )

    def get_domain(self, domain: str) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT facts FROM verifier_domains WHERE domain = %s AND expires_at > now()",
                (domain,),
            ).fetchone()
        return row["facts"] if row else None

    def put_domain(self, domain: str, value: dict, ttl_s: int) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO verifier_domains (domain, facts, expires_at) VALUES (%s, %s, %s)"
                " ON CONFLICT (domain) DO UPDATE SET facts = EXCLUDED.facts,"
                " expires_at = EXCLUDED.expires_at",
                (domain, json.dumps(value), _now() + timedelta(seconds=ttl_s)),
            )

    def bounced(self, address: str) -> bool:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM verifier_bounces WHERE tenant = %s AND normalized_email = %s",
                (self.tenant, address),
            ).fetchone()
        return row is not None

    def add_bounces(self, addresses: list[str], source: str = "import") -> int:
        """Record hard bounces; cached results for those addresses are dropped."""
        with self.store.connect() as connection:
            added = 0
            for address in addresses:
                cursor = connection.execute(
                    "INSERT INTO verifier_bounces (tenant, normalized_email, source)"
                    " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (self.tenant, address, source),
                )
                added += cursor.rowcount
            connection.execute(
                "DELETE FROM verifier_results WHERE tenant = %s AND normalized_email = ANY(%s)",
                (self.tenant, addresses),
            )
        return added

    def purge_expired(self) -> int:
        with self.store.connect() as connection:
            cursor = connection.execute("DELETE FROM verifier_results WHERE expires_at <= now()")
            connection.execute("DELETE FROM verifier_domains WHERE expires_at <= now()")
            return cursor.rowcount


class PostgresPatternStore:
    """Learned email patterns per domain, shared across tenants."""

    def __init__(self, store) -> None:
        self.store = store

    def patterns(self, domain: str) -> dict[str, tuple[int, int]]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT pattern, verified, observed FROM finder_domain_patterns WHERE domain = %s",
                (domain,),
            ).fetchall()
        return {row["pattern"]: (row["verified"], row["observed"]) for row in rows}

    def record(self, domain: str, pattern: str, *, verified: bool) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO finder_domain_patterns (domain, pattern, verified, observed)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (domain, pattern) DO UPDATE SET"
                " verified = finder_domain_patterns.verified + EXCLUDED.verified,"
                " observed = finder_domain_patterns.observed + EXCLUDED.observed,"
                " last_seen = now()",
                (domain, pattern, int(verified), int(not verified)),
            )


class UsageMeter:
    """Per-tenant daily counters: verifications, finds_valid, finds_attempted."""

    def __init__(self, store) -> None:
        self.store = store

    def add(self, tenant: str, kind: str, count: int = 1) -> None:
        if count <= 0:
            return
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO service_usage (tenant, day, kind, count) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (tenant, day, kind) DO UPDATE SET"
                " count = service_usage.count + EXCLUDED.count",
                (tenant, date.today(), kind, count),
            )

    def summary(self, tenant: str, days: int = 30) -> dict:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT day, kind, count FROM service_usage WHERE tenant = %s"
                " AND day > current_date - %s::int ORDER BY day",
                (tenant, days),
            ).fetchall()
        totals: dict[str, int] = {}
        daily: list[dict] = []
        for row in rows:
            totals[row["kind"]] = totals.get(row["kind"], 0) + row["count"]
            daily.append(
                {"day": row["day"].isoformat(), "kind": row["kind"], "count": row["count"]}
            )
        return {"days": days, "totals": totals, "daily": daily}


LIST_MIGRATION = """
CREATE TABLE IF NOT EXISTS list_imports (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    filename text NOT NULL DEFAULT '',
    format text NOT NULL,
    columns jsonb NOT NULL,
    has_header boolean NOT NULL,
    row_count integer NOT NULL,
    mapping jsonb NOT NULL,
    content bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS list_imports_tenant ON list_imports (tenant, created_at DESC);
CREATE TABLE IF NOT EXISTS list_jobs (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    import_id uuid NOT NULL REFERENCES list_imports(id) ON DELETE CASCADE,
    name text NOT NULL DEFAULT '',
    job_type text NOT NULL CHECK (job_type IN ('verify', 'find', 'find_missing')),
    mapping jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    stage text NOT NULL DEFAULT 'queued',
    total integer NOT NULL,
    processed integer NOT NULL DEFAULT 0,
    retry_round integer NOT NULL DEFAULT 0,
    retry_at timestamptz,
    error text,
    lease_until timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS list_jobs_tenant ON list_jobs (tenant, created_at DESC);
CREATE INDEX IF NOT EXISTS list_jobs_claim ON list_jobs (status, lease_until);
CREATE TABLE IF NOT EXISTS list_job_rows (
    job_id uuid NOT NULL REFERENCES list_jobs(id) ON DELETE CASCADE,
    row_no integer NOT NULL,
    source_row integer NOT NULL,
    status text NOT NULL,
    result jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, row_no)
);
CREATE INDEX IF NOT EXISTS list_job_rows_status ON list_job_rows (job_id, status);
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS options jsonb NOT NULL DEFAULT '{}';
ALTER TABLE list_job_rows ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 1;
ALTER TABLE list_job_rows ADD COLUMN IF NOT EXISTS first_checked_at timestamptz
    NOT NULL DEFAULT now();
ALTER TABLE list_job_rows ADD COLUMN IF NOT EXISTS retry_at timestamptz;
CREATE INDEX IF NOT EXISTS list_job_rows_retry ON list_job_rows (job_id, retry_at)
    WHERE retry_at IS NOT NULL;
"""
