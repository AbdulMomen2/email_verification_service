"""PostgreSQL storage for the verifier and finder: result cache, domain facts,
bounce feedback, learned domain patterns and usage metering.

Address results and bounces are tenant-scoped; a server's own yes or no is also reused
between tenants without saying so to anyone (`shared_answers`). Domain facts (catch-all state) and
learned domain patterns describe companies' mail servers, not people, and are
shared so every tenant benefits from fewer probes.
"""

import json
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

from oikko_email import settings
from oikko_email.finder.learn import Observation
from oikko_email.saas import shared_answers
from oikko_email.saas.suppression_store import SuppressionStore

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
        self.share = settings.get("cache.share_answers", True)

    def get(self, address: str) -> dict | None:
        return self.preloaded([address]).get(address)

    def preloaded(self, addresses: list[str]) -> "PreloadedCache":
        """The same cache with these addresses already read."""
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT normalized_email, result FROM verifier_results WHERE tenant = %s"
                " AND normalized_email = ANY(%s) AND expires_at > now()",
                (self.tenant, addresses),
            ).fetchall()
            bounced = connection.execute(
                "SELECT normalized_email FROM verifier_bounces WHERE tenant = %s"
                " AND normalized_email = ANY(%s)",
                (self.tenant, addresses),
            ).fetchall()
            shared = (
                shared_answers.read(connection, SuppressionStore.salt(connection), addresses)
                if self.share
                else {}
            )
        own = {row["normalized_email"]: row["result"] for row in rows}
        bounces = {row["normalized_email"] for row in bounced}
        for address, answer in shared.items():
            # What this workspace knows itself goes first, unless the server spoke since.
            mine = own.get(address)
            if address not in bounces and (
                mine is None or (mine.get("verified_at") or "") < answer["verified_at"]
            ):
                own[address] = answer
        return PreloadedCache(self, own, bounces)

    def put(self, address: str, value: dict, ttl_s: int) -> None:
        with self.store.connect() as connection:
            if self.share and shared_answers.shareable(value):
                salt = SuppressionStore.salt(connection)
                # An opt-out may have arrived while the server was being asked.
                if not SuppressionStore.holds(connection, salt, address):
                    shared_answers.write(
                        connection, salt, address, value, _now() + timedelta(seconds=ttl_s)
                    )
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
            shared_answers.erase(connection, SuppressionStore.salt(connection), addresses)
        return added

    def purge_expired(self) -> int:
        with self.store.connect() as connection:
            cursor = connection.execute("DELETE FROM verifier_results WHERE expires_at <= now()")
            connection.execute("DELETE FROM verifier_domains WHERE expires_at <= now()")
            connection.execute("DELETE FROM shared_answers WHERE expires_at <= now()")
            return cursor.rowcount


class PreloadedCache:
    """`PostgresVerifierCache` with results and bounces read ahead, for screening in bulk."""

    def __init__(self, cache: PostgresVerifierCache, results: dict, bounces: set[str]) -> None:
        self._cache = cache
        self._results = results
        self._bounces = bounces

    def get(self, address: str) -> dict | None:
        return self._results.get(address)

    def bounced(self, address: str) -> bool:
        return address in self._bounces

    def __getattr__(self, name: str):
        return getattr(self._cache, name)


class PostgresPatternStore:
    """How each domain builds addresses, one row per known person (a hash, not the address).
    Shared by every workspace; holds verified finds only, never uploaded rows."""

    def __init__(self, store) -> None:
        self.store = store

    def observations(self, domain: str) -> list[Observation]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT person, pattern, source, seen_at FROM finder_observations"
                " WHERE domain = %s",
                (domain,),
            ).fetchall()
            # Kept before people were told apart.
            older = connection.execute(
                "SELECT pattern, verified, last_seen FROM finder_domain_patterns"
                " WHERE domain = %s AND verified > 0",
                (domain,),
            ).fetchall()
        found = [
            Observation(row["pattern"], bytes(row["person"]).hex(), row["source"], row["seen_at"])
            for row in rows
        ]
        # Those may be one person found many times, so each pattern counts as one.
        return found + [
            Observation(row["pattern"], row["pattern"], "verified_find", row["last_seen"])
            for row in older
        ]

    def record(self, domain: str, email: str, pattern: str, source: str) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO finder_observations (domain, person, pattern, source)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (domain, person) DO UPDATE SET"
                " pattern = EXCLUDED.pattern, source = EXCLUDED.source, seen_at = now()",
                (domain, sha256(email.lower().encode()).digest(), pattern, source),
            )


class PostgresSegmentStore:
    """Pattern totals per segment, shared by every workspace (finder/segments.py)."""

    def __init__(self, store) -> None:
        self.store = store

    def counts(self, segment: str) -> dict[str, float]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT pattern, weight FROM finder_segments WHERE segment = %s", (segment,)
            ).fetchall()
        return {row["pattern"]: row["weight"] for row in rows}

    def add(self, segment: str, pattern: str, weight: float = 1.0) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO finder_segments (segment, pattern, weight) VALUES (%s, %s, %s)"
                " ON CONFLICT (segment, pattern) DO UPDATE SET"
                " weight = finder_segments.weight + EXCLUDED.weight, updated_at = now()",
                (segment, pattern, weight),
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
