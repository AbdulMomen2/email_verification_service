"""`verification.pacing.Pacer` for many workers: the state is in PostgreSQL.

Every session is granted in one short transaction under the lock of its sending address. A
company belongs to one address, so limits per company, per provider and per address hold
across all threads, processes and machines.

Sending addresses (`egress`) have a daily cap that grows after clean days and halves when
receivers refuse us. A company stays with the address that first contacted it, and a refusal
is never retried from another one: that would be evasion (spec INFRA-6).
"""

import logging
import random
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from uuid import uuid4

from oikko_email import settings
from oikko_email.verification.pacing import CircuitOpen, Deferred, PacingSettings
from oikko_email.verification.smtp_probe import ProbeIdentity

logger = logging.getLogger(__name__)
MIGRATION = """
CREATE TABLE IF NOT EXISTS egress (
    id text PRIMARY KEY,
    daily_cap integer NOT NULL,
    day date NOT NULL DEFAULT (now() AT TIME ZONE 'UTC')::date,
    used integer NOT NULL DEFAULT 0,
    sessions integer NOT NULL DEFAULT 0,
    refused integer NOT NULL DEFAULT 0,
    cut_on date,
    paused_until timestamptz,
    pause_reason text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS egress_domains (
    domain text PRIMARY KEY,
    egress text NOT NULL,
    refused_at timestamptz
);
CREATE TABLE IF NOT EXISTS pacing_state (
    key text PRIMARY KEY,
    next_start timestamptz,
    open_until timestamptz,
    failures integer NOT NULL DEFAULT 0,
    timeouts integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pacing_state_open ON pacing_state (open_until)
    WHERE open_until IS NOT NULL;
CREATE TABLE IF NOT EXISTS pacing_sessions (
    id text PRIMARY KEY,
    domain text NOT NULL,
    provider text NOT NULL,
    egress text NOT NULL,
    expires_at timestamptz NOT NULL
);
"""
LOCK = 7_240_611  # advisory lock class; the second key is the sending address
# Renewed while the worker lives; the places of a killed one are free again after this.
SESSION_LEASE = timedelta(seconds=settings.get("pacing.session_lease_s", 40))
RENEW_S = SESSION_LEASE.total_seconds() / 4
PATIENCE_S = 60  # the longest a caller without `max_wait` is kept waiting
REFUSAL_MEMORY = timedelta(days=30)


class Full(Exception):
    """Every place at this address, provider or company is taken right now."""


def _egress(key: str, default):
    return settings.get(f"egress.{key}", default)


@dataclass(frozen=True)
class Address:
    """One of our sending addresses. `source_ip` is None for the host's default route."""

    identity: ProbeIdentity
    source_ip: str | None = None

    @property
    def id(self) -> str:
        return self.identity.helo.lower()


def addresses_from_settings(default: ProbeIdentity | None) -> list[Address]:
    """`[[egress.address]]` entries, or the one identity from the environment."""
    listed = [
        Address(ProbeIdentity(item["helo"], item["mail_from"]), item.get("source_ip"))
        for item in _egress("address", [])
    ]
    return listed or ([Address(default)] if default else [])


class PostgresPacer:
    def __init__(
        self,
        store,
        addresses: list[Address],
        pacing: PacingSettings | None = None,
        *,
        sleeper: Callable[[float], None] = sleep,
    ) -> None:
        self.store = store
        self.settings = pacing or PacingSettings()
        self.addresses = {address.id: address for address in addresses}
        self._sleep = sleeper
        self._mine: set[str] = set()
        self._lock = threading.Lock()
        self._renewing = False
        with store.connect() as connection, connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO egress (id, daily_cap) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(name, _egress("daily_cap", 300)) for name in self.addresses],
            )

    @contextmanager
    def _locked(self, name: str):
        with self.store.connect() as connection:
            # Lost in a crash of the database: at most the last moments of pacing, while
            # nothing is sent anyway. Waiting for the disk here would hold up every worker.
            connection.execute("SET LOCAL synchronous_commit = off")
            connection.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (LOCK, name))
            # Taken after the lock: decisions are ordered, and so are their times.
            yield (
                connection,
                connection.execute("SELECT clock_timestamp() AS now").fetchone()["now"],
            )

    # ----- sessions -----------------------------------------------------------

    @contextmanager
    def slot(
        self, domain: str, provider: str = "other", max_wait: float | None = None, checks: int = 1
    ) -> Iterator[Address]:
        """Hold a session slot and yield the address to connect from.

        `checks` is how many recipients will be asked. With `max_wait` (queued work) a longer
        wait raises `Deferred`, and a part of every limit is left to people waiting for a
        single lookup. Without it the caller waits, up to a minute."""
        session = uuid4().hex
        deadline = monotonic() + (PATIENCE_S if max_wait is None else max_wait)
        while True:
            try:
                name, wait = self._grant(session, domain, provider, max_wait, checks)
                break
            except Full:
                # Places free up all the time, so look again soon while there is time left.
                if monotonic() > deadline:
                    raise Deferred(1 + random.random()) from None
                self._sleep(0.1 + random.random() * 0.2)
            except Deferred as later:
                if monotonic() + later.seconds > deadline:
                    raise
                self._sleep(later.seconds)
        self._hold(session)
        try:
            if wait > 0:
                self._sleep(wait)
            yield self.addresses[name]
        finally:
            with self._lock:
                self._mine.discard(session)
            try:
                with self.store.connect() as connection:
                    connection.execute("SET LOCAL synchronous_commit = off")
                    connection.execute("DELETE FROM pacing_sessions WHERE id = %s", (session,))
            except Exception:  # the place runs out by itself; the result must not be lost
                logger.exception("pacing_release_failed")

    def _hold(self, session: str) -> None:
        with self._lock:
            self._mine.add(session)
            if self._renewing:
                return
            self._renewing = True
        threading.Thread(target=self._renew, name="pacing-renew", daemon=True).start()

    def _renew(self) -> None:
        """Keep the places of this process; those of a killed one run out within seconds."""
        while True:
            sleep(RENEW_S)
            with self._lock:
                if not self._mine:
                    self._renewing = False
                    return
                mine = list(self._mine)
            try:
                with self.store.connect() as connection:
                    connection.execute(
                        "UPDATE pacing_sessions SET expires_at = now() + %s WHERE id = ANY(%s)",
                        (SESSION_LEASE, mine),
                    )
            except Exception:
                logger.exception("pacing_renew_failed")

    def _grant(self, session, domain, provider, max_wait, checks) -> tuple[str, float]:
        queued = max_wait is not None
        name = self._address(domain)
        with self.store.connect() as connection:  # most of the time there is no need to queue
            self._room(connection, name, domain, provider, queued)
        with self._locked(name) as (connection, now):
            keys = {domain: None, _provider_key(provider, name): None}
            for row in connection.execute(
                "SELECT * FROM pacing_state WHERE key = ANY(%s)", (list(keys),)
            ).fetchall():
                keys[row["key"]] = row
            if any(row and row["open_until"] and row["open_until"] > now for row in keys.values()):
                raise CircuitOpen(domain)

            state = self._today(connection, name, now)
            cap = state["daily_cap"] - (_lookup_share(state["daily_cap"]) if queued else 0)
            if state["used"] + checks > cap:
                raise Deferred(_until_tomorrow(now))

            connection.execute(
                "DELETE FROM pacing_sessions WHERE egress = %s AND expires_at < %s", (name, now)
            )
            self._room(connection, name, domain, provider, queued)

            start = max(now, (keys[domain] or {}).get("next_start") or now)
            wait = (start - now).total_seconds()
            if wait > (PATIENCE_S if max_wait is None else max_wait):
                raise Deferred(wait)
            connection.execute(
                "INSERT INTO pacing_state (key, next_start) VALUES (%s, %s)"
                " ON CONFLICT (key) DO UPDATE SET next_start = EXCLUDED.next_start",
                (domain, start + timedelta(seconds=self.settings.interval_s(provider))),
            )
            connection.execute(
                "INSERT INTO pacing_sessions (id, domain, provider, egress, expires_at)"
                " VALUES (%s, %s, %s, %s, %s)",
                (session, domain, provider, name, now + SESSION_LEASE),
            )
            connection.execute("UPDATE egress SET used = used + %s WHERE id = %s", (checks, name))
        return name, wait

    def _room(self, connection, name, domain, provider, queued: bool) -> None:
        """Raises unless there is a free place at the address, the provider and the company."""
        running = connection.execute(
            "SELECT count(*) AS address, count(*) FILTER (WHERE provider = %s) AS provider,"
            " count(*) FILTER (WHERE domain = %s) AS domain FROM pacing_sessions"
            " WHERE egress = %s AND expires_at > now()",
            (provider, domain, name),
        ).fetchone()
        sessions = self.settings.global_sessions
        at_provider = self.settings.provider_sessions
        if queued:
            sessions, at_provider = max(1, sessions - 1), max(1, at_provider - 1)
        if queued and running["domain"]:
            raise Deferred(1 + random.random())  # other companies can go on meanwhile
        if (
            running["address"] >= sessions
            or running["provider"] >= at_provider
            or running["domain"] >= 1
        ):
            raise Full

    def _address(self, domain: str) -> str:
        """The address this company belongs to; a new company is given one for good."""
        with self.store.connect() as connection:
            now = connection.execute("SELECT now() AS now").fetchone()["now"]
            name = self._address_for(connection, domain, now)
            row = connection.execute(
                "SELECT egress FROM egress_domains WHERE domain = %s", (domain,)
            ).fetchone()
            if row is None or row["egress"] != name:
                # Two workers may get here at once: the first one decides.
                name = connection.execute(
                    "INSERT INTO egress_domains AS d (domain, egress) VALUES (%s, %s)"
                    " ON CONFLICT (domain) DO UPDATE SET egress = CASE WHEN d.egress = ANY(%s)"
                    " THEN d.egress ELSE EXCLUDED.egress END RETURNING egress",
                    (domain, name, list(self.addresses)),
                ).fetchone()["egress"]
        return name

    def _address_for(self, connection, domain: str, now: datetime) -> str:
        known = connection.execute(
            "SELECT d.egress, d.refused_at, e.paused_until FROM egress_domains d"
            " LEFT JOIN egress e ON e.id = d.egress WHERE d.domain = %s",
            (domain,),
        ).fetchone()
        if known and known["egress"] in self.addresses:
            if known["paused_until"] and known["paused_until"] > now:
                raise Deferred((known["paused_until"] - now).total_seconds())
            return known["egress"]
        if known and known["refused_at"] and known["refused_at"] > now - REFUSAL_MEMORY:
            raise CircuitOpen(domain)  # its address is gone; no other may try instead
        rows = connection.execute(
            "SELECT id, paused_until, CASE WHEN day = (%s AT TIME ZONE 'UTC')::date"
            " THEN daily_cap - used ELSE daily_cap END AS left FROM egress WHERE id = ANY(%s)",
            (now, list(self.addresses)),
        ).fetchall()
        awake = [r for r in rows if not (r["paused_until"] and r["paused_until"] > now)]
        if not awake:
            pauses = [r["paused_until"] for r in rows]
            raise Deferred((min(pauses) - now).total_seconds() if pauses else 3600)
        return max(awake, key=lambda row: row["left"])["id"]

    def _today(self, connection, name: str, now: datetime) -> dict:
        """The address's counters. On a new day they restart, and a clean day raises the cap."""
        row = connection.execute("SELECT * FROM egress WHERE id = %s", (name,)).fetchone()
        today = now.astimezone(UTC).date()
        if row["day"] == today:
            return row
        cap = row["daily_cap"]
        share = row["refused"] / row["sessions"] if row["sessions"] else 1.0
        clean = share < _egress("clean_refusals", 0.05) and row["cut_on"] != row["day"]
        # A quiet day proves nothing about more traffic.
        if clean and row["used"] >= cap * _egress("grow_above", 0.5):
            cap = min(int(cap * _egress("growth", 1.25)), _egress("max_daily_cap", 20_000))
            cap = max(cap, row["daily_cap"])
        return connection.execute(
            "UPDATE egress SET day = %s, daily_cap = %s, used = 0, sessions = 0, refused = 0"
            " WHERE id = %s RETURNING *",
            (today, cap, name),
        ).fetchone()

    # ----- what came back ---------------------------------------------------------

    def record(
        self,
        domain: str,
        provider: str = "other",
        refused: bool = False,
        *,
        rate_limited: bool = False,
        timed_out: bool = False,
        blocked: bool = False,
        listed: str | None = None,
    ) -> None:
        """Count consecutive refusals and trip the breakers (as `Pacer.record`), and judge the
        address: `blocked` is a refusal of us, `listed` a reply naming a blocklist."""
        rules = self.settings
        with self.store.connect() as connection:
            known = connection.execute(
                "SELECT egress FROM egress_domains WHERE domain = %s", (domain,)
            ).fetchone()
        name = known["egress"] if known else next(iter(self.addresses))
        with self._locked(name) as (connection, now):
            provider_key = _provider_key(provider, name)

            def bump(key: str, limit: int, cooldown: float, extra: float = 0) -> None:
                timeouts = timed_out and key == domain
                row = connection.execute(
                    "INSERT INTO pacing_state (key, failures, timeouts) VALUES (%s, %s, %s)"
                    " ON CONFLICT (key) DO UPDATE SET"
                    " failures = CASE WHEN %s THEN pacing_state.failures + 1 ELSE 0 END,"
                    " timeouts = CASE WHEN %s THEN pacing_state.timeouts + 1 ELSE 0 END"
                    " RETURNING failures, timeouts, open_until",
                    (key, int(refused), int(timeouts), refused, timeouts),
                ).fetchone()
                pause = extra
                refusing = row["failures"] >= limit
                silent = row["timeouts"] >= rules.timeout_limit
                if refusing:
                    pause = max(pause, cooldown)
                if silent:
                    pause = max(pause, rules.timeout_cooloff_s)
                if pause:
                    until = max(now + timedelta(seconds=pause), row["open_until"] or now)
                    connection.execute(
                        "UPDATE pacing_state SET open_until = %s,"
                        " failures = CASE WHEN %s THEN 0 ELSE failures END,"
                        " timeouts = CASE WHEN %s THEN 0 ELSE timeouts END WHERE key = %s",
                        (until, refusing, silent, key),
                    )

            backoff = rules.rate_limit_backoff_s if rate_limited else 0
            bump(domain, rules.breaker_threshold, rules.breaker_cooldown_s, backoff)
            # Refusals across many domains of one provider mean our address is the problem.
            bump(provider_key, 2 * rules.breaker_threshold, rules.breaker_cooldown_s)

            connection.execute(
                "UPDATE egress_domains SET refused_at = CASE WHEN %s THEN now() END"
                " WHERE domain = %s",
                (blocked, domain),
            )
            self._judge(connection, name, now, blocked, listed)

    def _judge(self, connection, name, now, blocked: bool, listed: str | None) -> None:
        row = connection.execute(
            "UPDATE egress SET sessions = sessions + 1, refused = refused + %s WHERE id = %s"
            " RETURNING *",
            (int(blocked), name),
        ).fetchone()
        if row is None:
            return
        enough = row["sessions"] >= _egress("refusal_sample", 20)
        too_many = row["refused"] > row["sessions"] * _egress("refusal_share", 0.2)
        if enough and too_many and row["cut_on"] != row["day"]:
            connection.execute(
                "UPDATE egress SET cut_on = day, daily_cap = greatest(daily_cap / 2, %s)"
                " WHERE id = %s",
                (min(_egress("min_daily_cap", 50), row["daily_cap"]), name),
            )
        if listed:
            connection.execute(
                "UPDATE egress SET paused_until = %s, pause_reason = %s WHERE id = %s",
                (now + timedelta(hours=_egress("listed_pause_h", 24)), listed[:300], name),
            )

    # ----- looking ----------------------------------------------------------------

    def is_open(self, key: str) -> bool:
        return key in self.open_circuits()

    def open_circuits(self) -> dict[str, float]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT key, extract(epoch FROM open_until - now())::float AS seconds"
                " FROM pacing_state WHERE open_until > now() ORDER BY open_until DESC LIMIT 200"
            ).fetchall()
        return {row["key"]: row["seconds"] for row in rows}


class EgressStore:
    """The operator's view of the sending addresses."""

    def __init__(self, store) -> None:
        self.store = store

    def all(self) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT id, daily_cap, pause_reason, paused_until,"
                " CASE WHEN today THEN used ELSE 0 END AS used,"
                " CASE WHEN today THEN sessions ELSE 0 END AS sessions,"
                " CASE WHEN today THEN refused ELSE 0 END AS refused"
                " FROM (SELECT *, day = (now() AT TIME ZONE 'UTC')::date AS today FROM egress) e"
                " ORDER BY id"
            ).fetchall()
        now = datetime.now(UTC)
        return [
            {
                **row,
                "paused": bool(row["paused_until"] and row["paused_until"] > now),
                "paused_until": row["paused_until"] and row["paused_until"].isoformat(),
            }
            for row in rows
        ]

    def change(self, name: str, *, cap: int | None = None, resume: bool = False) -> None:
        with self.store.connect() as connection:
            row = connection.execute(
                "UPDATE egress SET daily_cap = coalesce(%s, daily_cap),"
                " paused_until = CASE WHEN %s THEN NULL ELSE paused_until END,"
                " pause_reason = CASE WHEN %s THEN NULL ELSE pause_reason END"
                " WHERE id = %s RETURNING id",
                (cap, resume, resume, name),
            ).fetchone()
        if row is None:
            raise ValueError(f"No sending address is called {name}")


def _provider_key(provider: str, address: str) -> str:
    return f"provider:{provider}@{address}"


def _lookup_share(cap: int) -> int:
    return int(cap * _egress("lookup_share", 0.1))


def _until_tomorrow(now: datetime) -> float:
    """Seconds to midnight UTC, spread out so a day does not start with a burst."""
    midnight = datetime.combine(now.astimezone(UTC).date() + timedelta(days=1), datetime.min.time())
    left = (midnight.replace(tzinfo=UTC) - now).total_seconds()
    return left + random.random() * 600
