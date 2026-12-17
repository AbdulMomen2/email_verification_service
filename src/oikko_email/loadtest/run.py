"""`oikko-email load-test`: thousands of clients against simulated mail servers.

It proves the machinery (nothing lost, charged twice, or sent faster than promised). It says
nothing about how accurate answers from real mail servers are.
"""

import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from random import Random
from time import monotonic, sleep
from uuid import UUID

import psycopg

from oikko_email import settings
from oikko_email.ingest import detect_mapping, read_table
from oikko_email.jobs.store import JobStore
from oikko_email.loadtest import world
from oikko_email.pipeline.estimate import Estimator
from oikko_email.pipeline.store import ListStore
from oikko_email.saas.credit_store import CreditStore, key_of

# Minutes become seconds; every limit stays a limit, only its clock is faster.
CONFIG = """
[pacing]
default_domain_sessions_per_min = {per_minute}
breaker_cooldown_min = 0.2
session_lease_s = {place}
rate_limit_backoff_min = 0.05
[pacing.provider_overrides]
google = {per_minute}
microsoft365 = {per_minute}
[retry]
greylist_first_retry_min = [0.05, 0.08]
domain_cooloff_min = 0.2
[egress]
daily_cap = {cap}
max_daily_cap = {cap}
[abuse]
daily_rows_per_tenant = 1000000
[credits]
signup = 0
[canaries]
interval_min = 100000
[queue]
lease_s = {lease}
"""
OVER = {"completed", "failed", "cancelled"}


@dataclass(frozen=True)
class Plan:
    clients: int = 2000
    leads: int = 500_000  # all lists together
    big: int = 100_000  # the largest list
    processes: int = 4
    threads: int = 16
    addresses: int = 8
    arrive_s: float = 300  # uploads are spread over this time
    lookups: float = 5  # single lookups a second
    kill_every_s: float = 60  # a worker process is killed and replaced
    kills: int = 1000  # at most this many
    lease_s: int = 120
    restart_database_s: float | None = 240  # after the uploads began
    limit_s: float = 3 * 3600

    @property
    def companies(self) -> int:
        return max(1500, self.leads // 6)

    @property
    def cap(self) -> int:
        return max(2000, self.leads * 3 // self.addresses)


@dataclass
class Check:
    name: str
    value: str
    target: str
    passed: bool


class LoadTest:
    """`restart_database()` must bring the server at `dsn` back after a crash."""

    def __init__(self, plan: Plan, dsn: str, folder: Path, restart_database=None, say=print):
        self.plan = plan
        self.dsn = dsn
        self.folder = folder
        self.restart_database = restart_database
        self.say = say
        self.processes: list[subprocess.Popen] = []
        self.kills = 0
        self.jobs: dict[str, tuple[str, int]] = {}  # list id → (client, rows)
        self.guesses: list[tuple[str, float, dict]] = []
        self.per_minute = 60
        folder.mkdir(parents=True, exist_ok=True)
        config = folder / "load.toml"
        values = {
            "per_minute": self.per_minute,
            "cap": plan.cap,
            "lease": plan.lease_s,
            "place": max(4, plan.lease_s // 3),
        }
        config.write_text(CONFIG.format(**values))
        self.env = {
            **os.environ,
            "OIKKO_CONFIG": str(config),
            "OIKKO_JOBS_DSN": dsn,
            "OIKKO_JOBS_POOL_SIZE": "12",
            "OIKKO_JOBS_POOL_OVERFLOW": "20",
            "OIKKO_JOBS_POOL_TIMEOUT": "20",
        }
        for name in ("OIKKO_JOBS_HOST", "OIKKO_PROBE_FIXTURE"):
            self.env.pop(name, None)

    # ----- processes --------------------------------------------------------------

    def _python(self, module: str, *args, log: str, **options) -> subprocess.Popen:
        with (self.folder / f"{log}.log").open("ab") as errors:
            return subprocess.Popen(
                [sys.executable, "-m", f"oikko_email.loadtest.{module}", *map(str, args)],
                env=self.env, stderr=errors, **options,
            )  # fmt: skip

    def _worker(self) -> subprocess.Popen:
        return self._python(
            "worker", self.port, "--addresses", self.plan.addresses,
            "--threads", self.plan.threads, log="workers",
        )  # fmt: skip

    @contextmanager
    def _running(self):
        servers = self._python(
            "server", self.folder / "servers.json", "--interval", 60 / self.per_minute,
            log="servers", stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        try:
            self.port = int(servers.stdout.readline())
            self.processes = [self._worker() for _ in range(self.plan.processes)]
            yield
        finally:
            for process in [*self.processes, servers]:
                process.terminate()
            for process in [*self.processes, servers]:
                try:
                    process.wait(60)
                except subprocess.TimeoutExpired:
                    process.kill()

    def _kill_one(self, chance: Random) -> None:
        place = chance.randrange(len(self.processes))
        self.processes[place].kill()
        self.processes[place].wait()
        self.processes[place] = self._worker()
        self.kills += 1

    # ----- lists --------------------------------------------------------------------

    def _upload(self, client: str, rows: int, **options) -> str:
        content = world.csv_of(client, rows, self.plan.companies, **options)
        table = read_table(content, "list.csv")
        mapping = detect_mapping(table)
        lists = ListStore(self.store)
        created = lists.create_import(client, "list.csv", table, mapping, content)
        job = lists.create_job(
            client, UUID(created["id"]), "find_missing", mapping.fields, len(table.rows), "list"
        )
        self.jobs[job["id"]] = (client, len(table.rows))
        return job["id"]

    def _status(self, job_id: str) -> tuple[str, float]:
        """(status, share done)"""
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT status, processed::float / greatest(total, 1) AS share FROM list_jobs"
                " WHERE id = %s",
                (job_id,),
            ).fetchone()
        return row["status"], row["share"]

    def _time(self, client: str, rows: int) -> float:
        """How long a client waits for a small list."""
        began = monotonic()
        job_id = self._upload(client, rows, only="honest")
        while self._status(job_id)[0] not in OVER:
            sleep(0.05)
        return monotonic() - began

    def _wait(self, condition, limit: float | None = None) -> bool:
        until = monotonic() + (limit or self.plan.limit_s)
        while monotonic() < until:
            try:
                if condition():
                    return True
            except psycopg.Error:
                pass  # the database is being restarted
            except Exception as error:
                if "OperationalError" not in type(error).__name__:
                    raise
            sleep(0.5)
        return False

    def _left(self) -> int:
        with self.store.connect() as connection:
            return connection.execute(
                "SELECT count(*) AS n FROM list_jobs WHERE NOT (status = ANY(%s))"
                " AND pause_reason IS DISTINCT FROM 'invalid'",
                (list(OVER),),
            ).fetchone()["n"]

    # ----- the run --------------------------------------------------------------------

    def run(self) -> dict:
        before = os.environ.get("OIKKO_CONFIG")
        os.environ["OIKKO_CONFIG"] = self.env["OIKKO_CONFIG"]
        settings.reload()
        try:
            self.store = JobStore(self.dsn)
            self.store.migrate()
            with self._running():
                self._measure()
            return self._report()
        finally:
            if before is None:
                del os.environ["OIKKO_CONFIG"]
            else:
                os.environ["OIKKO_CONFIG"] = before
            settings.reload()

    def _measure(self) -> None:
        plan, chance = self.plan, Random(7)
        small = min(100, plan.big)
        sizes = self._sizes(chance)
        budget = {f"client-{n}": size + 10 for n, size in enumerate(sizes)}
        # Some clients run out of credits in the middle and add more later.
        self.poor = {name: size // 3 for name, size in list(budget.items())[1::20]}
        for name, credits in {**budget, **self.poor, "client-big": plan.big * 2}.items():
            CreditStore(self.store, name).grant(max(credits, 1))
        for name in [f"solo-{n}" for n in range(8)] + [f"single-{n}" for n in range(50)]:
            CreditStore(self.store, name).grant(100_000)

        self._time("solo-0", small)  # warm up
        self.alone = sorted(self._time(f"solo-{n}", small) for n in (1, 2, 3))[1]
        self.say(f"{small} leads alone: {self.alone:.1f} s")
        began = monotonic()
        big = self._upload("client-big", plan.big)
        self._wait(lambda: self._status(big)[1] > 0.02, 900)
        self.beside = [self._time(f"solo-{n}", small) for n in (4, 5, 6, 7)]
        self.say(f"beside {plan.big} leads: " + ", ".join(f"{t:.1f}" for t in self.beside))

        singles = self._python(
            "worker", self.port, "--addresses", plan.addresses, "--lookups", plan.lookups,
            "--companies", plan.companies, "--out", self.folder / "singles.jsonl", log="singles",
        )  # fmt: skip
        trouble = threading.Event()
        maker = threading.Thread(target=self._make_trouble, args=(trouble, chance))
        maker.start()
        try:
            for n, size in enumerate(sizes):
                name = f"client-{n}"
                self._wait(lambda name=name, size=size: self._upload(name, size), 120)
                sleep(plan.arrive_s / len(sizes))
            self.say(f"{len(self.jobs)} lists uploaded after {monotonic() - began:.0f} s")
            self._wait(self._guess, 60)
            for name, credits in self.poor.items():
                amount = budget[name] - credits
                self._wait(lambda n=name, a=amount: CreditStore(self.store, n).grant(a) or True)
            self.finished = self._wait(lambda: self._progress() == 0)
            self.seconds = monotonic() - began
        finally:
            trouble.set()
            maker.join()
            singles.terminate()
            singles.wait(60)

    def _sizes(self, chance: Random) -> list[int]:
        """Many small lists and a few large ones, adding up to the plan."""
        rest = max(self.plan.leads - self.plan.big, 0)
        weights = [chance.paretovariate(1.1) for _ in range(self.plan.clients - 1)]
        most = max(rest // 12, 10)
        return [min(max(5, int(rest * w / sum(weights))), most) for w in weights]

    def _make_trouble(self, stop: threading.Event, chance: Random) -> None:
        began, restarted = monotonic(), False
        while not stop.wait(self.plan.kill_every_s):
            if self.kills < self.plan.kills:
                self._kill_one(chance)
            due = self.plan.restart_database_s
            if self.restart_database and due and not restarted and monotonic() - began > due:
                restarted = True
                self.say("the database is stopped without warning and started again")
                self.restart_database()

    def _guess(self) -> bool:
        """Finish estimates for the larger lists, once all uploads are in."""
        sleep(10)
        estimator = Estimator(self.store)
        now = monotonic()
        for job_id, (client, rows) in self.jobs.items():
            if rows >= min(1000, self.plan.big // 2):
                if estimate := estimator.for_list(client, job_id):
                    self.guesses.append((job_id, now, estimate))
        with self.store.connect() as connection:
            self.guessed_at = connection.execute("SELECT now() AS now").fetchone()["now"]
        return True

    def _progress(self) -> int:
        left = self._left()
        if monotonic() - getattr(self, "_said", 0) > 60:
            self._said = monotonic()
            self.say(f"{left} lists left")
        return left

    # ----- what must hold -----------------------------------------------------------------

    def _report(self) -> dict:
        plan = self.plan
        servers = json.loads((self.folder / "servers.json").read_text())
        wrong, unanswered, foreign, gaps = self._rows()
        credits = self._credits()
        with self.store.connect() as connection:
            stopped = connection.execute(
                "SELECT count(*) AS n FROM list_jobs WHERE pause_reason IN ('invalid', 'opted_out')"
            ).fetchone()["n"]
        singles = [json.loads(x) for x in (self.folder / "singles.jsonl").open()]
        quick = sum(1 for s in singles if s.get("final") and s["seconds"] < 8)
        share = quick / len(singles) if singles else 0
        ratio = max(self.beside) / self.alone
        errors = self._estimate_errors()
        close = sum(abs(e) <= 0.3 for e in errors)
        peak, caps = servers["peak"], max(servers["recipients"].values(), default=0)
        limits = [
            peak.get("company", 0) > 1,
            peak.get("address", 0) > settings.get("pacing.global_sessions", 8),
            peak.get("provider", 0) > 4,
            servers["too_fast"],
            servers["companies_asked_from_two_addresses"],
            caps > plan.cap,
        ]
        rows = sum(count for _, count in self.jobs.values())
        checks = [
            Check("All lists finished", str(self.finished), "yes", self.finished),
            Check("Ordinary lists stopped for quality", str(stopped), "0", stopped == 0),
            Check("Leads lost or counted twice", str(gaps), "0", gaps == 0),
            Check("Wrong answers", str(wrong), "0", wrong == 0),
            Check(
                "Leads left without an answer that had one",
                f"{unanswered / rows:.2%}",
                "up to 1%",
                unanswered <= rows * 0.01,
            ),
            Check("Credits that differ from verified emails", str(credits), "0", credits == 0),
            Check("Limits exceeded", str(sum(map(bool, limits))), "0", not any(limits)),
            Check("Rows seen by another client", str(foreign), "0", foreign == 0),
            Check(
                "Small list beside the largest one", f"{ratio:.1f}x", "up to 3x", ratio <= 3
            ),
            Check(
                "Single lookups answered within 8 s", f"{share:.1%}", "95%", share >= 0.95
            ),
            Check(
                "Finish estimates within 30%", f"{close} of {len(errors)}", "all",
                close == len(errors),
            ),
        ]  # fmt: skip
        asked = sum(servers["recipients"].values())
        return {
            "plan": asdict(plan),
            "passed": all(check.passed for check in checks),
            "checks": [asdict(check) for check in checks],
            "facts": {
                "lists": len(self.jobs),
                "leads": rows,
                "minutes": round(self.seconds / 60, 1),
                "leads_per_minute": round(rows / self.seconds * 60),
                "unanswered": unanswered,
                "recipients_asked": asked,
                "recipients_per_lead": round(asked / rows, 2),
                "sessions": servers["sessions"],
                "workers_killed": self.kills,
                "single_lookups": len(singles),
                "single_lookup_errors": sum("error" in s for s in singles),
                "small_list_alone_s": round(self.alone, 1),
                "small_list_beside_s": [round(t, 1) for t in self.beside],
                "estimate_errors": [round(e, 2) for e in errors],
                "peak_sessions": peak,
            },
        }

    def _rows(self) -> tuple[int, int, int, int]:
        """(wrong answers, unanswered, foreign rows, missing or doubled rows)"""
        wrong = unanswered = foreign = gaps = 0
        with self.store.connect() as connection:
            for job_id, (client, total) in self.jobs.items():
                job = connection.execute(
                    "SELECT processed FROM list_jobs WHERE id = %s", (job_id,)
                ).fetchone()
                rows = connection.execute(
                    "SELECT row_no, status, result->>'email' AS email,"
                    " result->>'normalized' AS normalized, result->>'mode' AS mode,"
                    " result->'input' AS input FROM list_job_rows WHERE job_id = %s",
                    (job_id,),
                ).fetchall()
                gaps += abs(total - len(rows)) + abs(total - job["processed"])
                for row in rows:
                    name, email, domain, ref = row["input"]
                    foreign += ref != f"{client}:{row['row_no']}"
                    right = _right(name, email, domain, row)
                    wrong += right is False
                    unanswered += right is None
        return wrong, unanswered, foreign, gaps

    def _credits(self) -> int:
        """Clients whose ledger, balance and verified emails do not agree to the last one."""
        bad = 0
        with self.store.connect() as connection:
            accounts = connection.execute(
                "SELECT a.tenant, a.balance, (SELECT coalesce(sum(amount), 0) FROM credit_ledger l"
                " WHERE l.tenant = a.tenant) AS ledger, (SELECT coalesce(-sum(amount), 0)"
                " FROM credit_ledger l WHERE l.tenant = a.tenant AND kind <> 'grant') AS spent,"
                " (SELECT count(*) FROM credit_emails e WHERE e.tenant = a.tenant) AS paid"
                " FROM credit_accounts a"
            ).fetchall()
            for row in accounts:
                found = connection.execute(
                    "SELECT DISTINCT lower(coalesce(r.result->>'normalized', r.result->>'email'))"
                    " AS email FROM list_job_rows r JOIN list_jobs j ON j.id = r.job_id"
                    " WHERE j.tenant = %s AND r.status = 'valid'"
                    " UNION SELECT DISTINCT lower(result->>'normalized') FROM lookup_requests"
                    " WHERE tenant = %s AND result->>'status' = 'valid' AND status = 'done'",
                    (row["tenant"], row["tenant"]),
                ).fetchall()
                due = len({key_of(item["email"]) for item in found})
                bad += not (
                    row["balance"] == row["ledger"] >= 0 and row["spent"] == row["paid"] == due
                )
        return bad

    def _estimate_errors(self) -> list[float]:
        """(guessed - real) / real, for lists that had at least half a minute to go."""
        errors = []
        with self.store.connect() as connection:
            for job_id, _, estimate in self.guesses:
                # Retries end later by design; the estimate is about the first answers.
                row = connection.execute(
                    "SELECT extract(epoch FROM max(first_checked_at) - %s)::float AS seconds"
                    " FROM list_job_rows WHERE job_id = %s",
                    (self.guessed_at, job_id),
                ).fetchone()
                real = row["seconds"] or 0
                guess = 30 * (estimate["minutes_from"] / 0.8 + estimate["minutes_to"] / 1.3)
                if real >= 30:
                    errors.append((guess - real) / real)
        return errors


def _right(name: str, email: str, domain: str, row: dict) -> bool | None:
    """False for a wrong answer, None for no answer where the truth could be known."""
    if not name and "@" not in email:
        return row["status"] == "invalid"
    target = email if not name else f"{name.replace(' ', '.')}@{domain}".lower()
    real, status = world.truth(target), row["status"]
    said = (row["normalized"] or row["email"] or "").lower()
    if status == "valid":
        return real == "valid" and said == target
    if real == "valid":
        return None if status == "unknown" else False
    if real == "invalid":
        return None if status == "unknown" else status in {"invalid", "not_found"}
    return True  # accept-all and refusing servers only must never lead to "valid"


# ----- a database of its own ------------------------------------------------------------------


@contextmanager
def own_database(folder: Path, port: int):
    """A throwaway PostgreSQL server that may be crashed. Yields (dsn, restart)."""
    found = sorted(Path("/usr/lib/postgresql").glob("*/bin"))
    tools = Path(os.environ.get("OIKKO_PG_BIN") or (found[-1] if found else "/usr/bin"))
    data = folder / "database"
    quiet = {"check": True, "stdout": subprocess.DEVNULL}
    if not data.exists():
        subprocess.run(
            [tools / "initdb", "-D", data, "-U", "oikko", "--auth=trust", "-E", "UTF8"], **quiet
        )
    options = (
        f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
        " -c max_connections=250 -c shared_buffers=256MB -c max_wal_size=512MB"
    )

    def start() -> None:
        subprocess.run(
            [tools / "pg_ctl", "-D", data, "-o", options, "-l", folder / "postgres.log",
             "-w", "start"], **quiet,
        )  # fmt: skip

    def restart() -> None:
        subprocess.run([tools / "pg_ctl", "-D", data, "-m", "immediate", "stop"], **quiet)
        sleep(5)
        start()

    start()
    try:
        yield f"postgresql://oikko@127.0.0.1:{port}/postgres", restart
    finally:
        subprocess.run([tools / "pg_ctl", "-D", data, "-m", "fast", "stop"], check=False)


def table(report: dict) -> str:
    lines = [f"{'ok ' if c['passed'] else 'NOT'} {c['name']}: {c['value']} (target {c['target']})"
             for c in report["checks"]]  # fmt: skip
    facts = [f"    {name}: {value}" for name, value in report["facts"].items()]
    return "\n".join([*lines, "", *facts])
