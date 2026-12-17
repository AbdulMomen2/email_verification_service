"""Credits: one per verified email, and nothing for any other answer.

- The same email is free for the same workspace for `credits.repeat_free_days`.
- Work holds a credit while it runs, so a workspace can never spend more than it has.
  Holds are not a counter that could drift: they are the leased queue rows plus the rows of
  `credit_holds` (single lookups).
- A list row is charged in the transaction that saves its result: neither exists alone. A
  lookup is charged just before; if the process dies in between, the repeat is free.
"""

from collections.abc import Iterable
from datetime import timedelta
from hashlib import sha256

from oikko_email import settings

MIGRATION = """
CREATE TABLE IF NOT EXISTS credit_accounts (
    tenant text PRIMARY KEY,
    balance bigint NOT NULL CHECK (balance >= 0)
);
CREATE TABLE IF NOT EXISTS credit_ledger (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    amount bigint NOT NULL,
    kind text NOT NULL CHECK (kind IN ('signup', 'grant', 'list', 'lookup')),
    ref text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS credit_ledger_tenant ON credit_ledger (tenant, at DESC);
CREATE TABLE IF NOT EXISTS credit_emails (
    tenant text NOT NULL,
    email bytea NOT NULL,
    charged_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, email)
);
CREATE TABLE IF NOT EXISTS credit_holds (
    ref text PRIMARY KEY,
    tenant text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS credit_holds_tenant ON credit_holds (tenant);
CREATE INDEX IF NOT EXISTS row_tasks_held ON row_tasks (tenant) WHERE leased_by IS NOT NULL;
"""
# Longer than a lookup is retried, so a hold only runs out when its process died.
HOLD = timedelta(hours=26)
UNLIMITED = 1_000_000_000


class NoCredits(ValueError):
    def __init__(self, needed: int, available: int) -> None:
        count = f"{available} credit{'' if available == 1 else 's'}"
        text = (
            "You have no credits left. Add credits to continue."
            if available <= 0
            else f"This can cost up to {needed} credits and you have {count} available."
        )
        super().__init__(text)


def paid(result: dict) -> bool:
    """The only answer that costs a credit: a verified email, once it is final."""
    return result.get("status") == "valid" and bool(result.get("final", True))


def address_of(result: dict) -> str | None:
    """The address a result is about; `find` results carry it in `email`."""
    address = result.get("normalized") or result.get("email")
    return address.lower() if address else None


def key_of(address: str) -> bytes:
    return sha256(address.lower().encode()).digest()


def _account(connection, tenant: str) -> int:
    """The balance, locked until the transaction ends. Opens the account if needed."""
    row = connection.execute(
        "SELECT balance FROM credit_accounts WHERE tenant = %s FOR UPDATE", (tenant,)
    ).fetchone()
    if row is None:
        free = settings.get("credits.signup", 100)
        opened = connection.execute(
            "INSERT INTO credit_accounts (tenant, balance) VALUES (%s, %s)"
            " ON CONFLICT DO NOTHING RETURNING balance",
            (tenant, free),
        ).fetchone()
        if opened and free:
            connection.execute(
                "INSERT INTO credit_ledger (tenant, amount, kind) VALUES (%s, %s, 'signup')",
                (tenant, free),
            )
        row = connection.execute(
            "SELECT balance FROM credit_accounts WHERE tenant = %s FOR UPDATE", (tenant,)
        ).fetchone()
    return row["balance"]


def _held(connection, tenant: str) -> int:
    return connection.execute(
        # An expired lease holds nothing: its worker died, and `complete` refuses it.
        "SELECT (SELECT count(*) FROM row_tasks WHERE tenant = %s AND leased_by IS NOT NULL"
        " AND due_at > now())"
        " + (SELECT count(*) FROM credit_holds WHERE tenant = %s AND expires_at > now()) AS n",
        (tenant, tenant),
    ).fetchone()["n"]


def available(connection, tenant: str) -> tuple[int, int]:
    """(credits free to use, credits held by running work); locks the account."""
    if not settings.get("credits.enforce", True):
        return UNLIMITED, 0
    balance = _account(connection, tenant)
    held = _held(connection, tenant)
    return balance - held, held


def charge(connection, tenant: str, results: Iterable[dict], kind: str, ref: str = "") -> None:
    """Take one credit for each newly verified email, and mark each result with whether it
    cost one (`billable`)."""
    results = list(results)
    for result in results:
        result["billable"] = False
    wanted: dict[bytes, dict] = {}
    for result in results:
        if paid(result) and (address := address_of(result)):
            wanted.setdefault(key_of(address), result)
    if not wanted or not settings.get("credits.enforce", True):
        return
    _account(connection, tenant)
    charged = connection.execute(
        "INSERT INTO credit_emails (tenant, email) SELECT %s, unnest(%s::bytea[])"
        " ON CONFLICT (tenant, email) DO UPDATE SET charged_at = now()"
        " WHERE credit_emails.charged_at < now() - make_interval(days => %s) RETURNING email",
        (tenant, list(wanted), settings.get("credits.repeat_free_days", 30)),
    ).fetchall()
    if not charged:
        return
    for row in charged:
        wanted[bytes(row["email"])]["billable"] = True
    connection.execute(
        "UPDATE credit_accounts SET balance = balance - %s WHERE tenant = %s",
        (len(charged), tenant),
    )
    connection.execute(
        "INSERT INTO credit_ledger (tenant, amount, kind, ref) VALUES (%s, %s, %s, %s)",
        (tenant, -len(charged), kind, ref),
    )


class CreditStore:
    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def balance(self) -> dict:
        with self.store.connect() as connection:
            balance = _account(connection, self.tenant)
            held = _held(connection, self.tenant)
        return {
            "balance": balance,
            "held": held,
            "available": max(balance - held, 0),
            "enforced": bool(settings.get("credits.enforce", True)),
            "contact": settings.get("credits.contact", ""),
        }

    def hold(self, refs: list[str]) -> None:
        """Set one credit aside per lookup. Raises `NoCredits`."""
        with self.store.connect() as connection:
            free, _ = available(connection, self.tenant)
            if free < len(refs):
                raise NoCredits(len(refs), free)
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO credit_holds (ref, tenant, expires_at)"
                    " VALUES (%s, %s, now() + %s)",
                    [(ref, self.tenant, HOLD) for ref in refs],
                )

    def settle(self, ref: str, result: dict) -> dict:
        """Charge a finished lookup and free its hold. Safe to call twice."""
        from oikko_email.saas.learning_store import note_answers

        with self.store.connect() as connection:
            charge(connection, self.tenant, [result], "lookup")
            note_answers(connection, self.tenant, [result])
            connection.execute("DELETE FROM credit_holds WHERE ref = %s", (ref,))
        return result

    def release(self, refs: list[str]) -> None:
        with self.store.connect() as connection:
            connection.execute("DELETE FROM credit_holds WHERE ref = ANY(%s)", (refs,))

    def grant(self, amount: int, note: str = "") -> int:
        """Add credits (or take them back with a negative amount) and wake paused lists."""
        with self.store.connect() as connection:
            balance = _account(connection, self.tenant)
            spare = balance - _held(connection, self.tenant)
            if amount < 0 and spare + amount < 0:
                raise ValueError(f"The workspace has only {max(spare, 0)} credits to take back")
            connection.execute(
                "UPDATE credit_accounts SET balance = balance + %s WHERE tenant = %s",
                (amount, self.tenant),
            )
            connection.execute(
                "INSERT INTO credit_ledger (tenant, amount, kind, ref)"
                " VALUES (%s, %s, 'grant', %s)",
                (self.tenant, amount, note[:200]),
            )
        # A second transaction: workers lock the list first and the account after it.
        if amount > 0:
            with self.store.connect() as connection:
                connection.execute(
                    "UPDATE list_jobs SET status = 'running', stage = 'processing',"
                    " pause_reason = NULL, ready_at = now(), updated_at = now()"
                    " WHERE tenant = %s AND status = 'paused' AND pause_reason = 'credits'",
                    (self.tenant,),
                )
        return balance + amount

    def history(self, offset: int = 0, limit: int = 50) -> dict:
        """One line per day for each list and for lookups; every grant on its own."""
        grouped = (
            "SELECT max(l.at) AS at, sum(l.amount) AS amount, l.kind, l.ref,"
            " CASE WHEN l.kind = 'list' THEN coalesce(max(j.name), 'Deleted list') ELSE l.ref END"
            " AS name FROM credit_ledger l LEFT JOIN list_jobs j"
            " ON l.kind = 'list' AND j.id::text = l.ref WHERE l.tenant = %s"
            " GROUP BY l.kind, l.ref, l.at::date,"
            " CASE WHEN l.kind IN ('grant', 'signup') THEN l.id END"
        )
        with self.store.connect() as connection:
            _account(connection, self.tenant)  # a new workspace sees its free credits
            total = connection.execute(
                f"SELECT count(*) AS n FROM ({grouped}) AS lines", (self.tenant,)
            ).fetchone()["n"]
            rows = connection.execute(
                f"{grouped} ORDER BY at DESC OFFSET %s LIMIT %s", (self.tenant, offset, limit)
            ).fetchall()
        return {
            "total": total,
            "entries": [
                {**row, "at": row["at"].isoformat(), "amount": int(row["amount"])} for row in rows
            ],
        }
