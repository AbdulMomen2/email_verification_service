"""What clients' real sends and the mail servers' own behaviour teach us.

- `answers_given`: what we told a workspace about an address, and when.
- `send_outcomes`: what happened when that workspace wrote to it. Matched to the answer given
  before the message went out. Both hold keyed hashes, not addresses.
- `provider_days`: how each provider treated us. Random addresses and addresses published on
  company sites show whether its answers can still be believed; no mailbox of ours is needed.
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from oikko_email import settings
from oikko_email.ingest import detect_mapping, read_table
from oikko_email.saas.outcomes import Outcome, OutcomeFileError, parse_events, upper_bound
from oikko_email.saas.shared_answers import key_of
from oikko_email.saas.suppression_store import SuppressionStore
from oikko_email.verification.smtp_probe import DomainProbe, refusal

MIGRATION = """
CREATE TABLE IF NOT EXISTS answers_given (
    tenant text NOT NULL,
    key bytea NOT NULL,
    at timestamptz NOT NULL,
    status text NOT NULL,
    score smallint,
    provider text NOT NULL DEFAULT 'none',
    reused boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant, key, at)
);
CREATE INDEX IF NOT EXISTS answers_given_at ON answers_given (at);
CREATE TABLE IF NOT EXISTS send_outcomes (
    tenant text NOT NULL,
    key bytea NOT NULL,
    result text NOT NULL CHECK (result IN ('delivered', 'bounced')),
    complete boolean NOT NULL,
    occurred_at timestamptz NOT NULL,
    status text,
    score smallint,
    provider text,
    PRIMARY KEY (tenant, key)
);
CREATE TABLE IF NOT EXISTS provider_days (
    provider text NOT NULL,
    day date NOT NULL DEFAULT (now() AT TIME ZONE 'UTC')::date,
    sessions integer NOT NULL DEFAULT 0,
    refused integer NOT NULL DEFAULT 0,
    asked integer NOT NULL DEFAULT 0,
    random_asked integer NOT NULL DEFAULT 0,
    random_accepted integer NOT NULL DEFAULT 0,
    published_asked integer NOT NULL DEFAULT 0,
    published_rejected integer NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, day)
);
"""
SCORE = re.compile(r"catch_all_score:(\d+)")
DELIVERED = frozenset({"delivered", "engagement", "complaint", "unsubscribe"})
ACCEPT_ALL = ("accept_all", "risky")
BANDS = ((0, 59), (60, 84), (85, 100))
# Groups of many unrelated servers: a change there says nothing about any one of them.
MIXED = frozenset({"self_hosted", "other", "none", ""})
KEEP = timedelta(days=180)


def _learning(key: str, default):
    return settings.get(f"learning.{key}", default)


# ----- what we said -----------------------------------------------------------------------


def note_answers(connection, tenant: str, results: list[dict]) -> None:
    """Called with final results, in the transaction that saves them."""
    rows = {}
    for result in results:
        address = result.get("normalized") or result.get("email")
        if not address or "@" not in address or not result.get("verified_at"):
            continue
        score = next(filter(None, map(SCORE.fullmatch, result.get("reasons") or ())), None)
        checked = result.get("verification") or result
        rows[address.lower()] = (
            result["status"],
            int(score[1]) if score else None,
            result.get("provider_class") or checked.get("provider_class") or "none",
            bool(result.get("from_cache") or checked.get("from_cache")),
        )
    if not rows:
        return
    salt, now = SuppressionStore.salt(connection), datetime.now(UTC)
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO answers_given (tenant, key, at, status, score, provider, reused)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            [(tenant, key_of(salt, address), now, *values) for address, values in rows.items()],
        )


# ----- what happened ------------------------------------------------------------------------


def read_report(content: bytes, filename: str = "", all_bounced: bool = False) -> list[Outcome]:
    """Events of a sending tool, from any file a list can be uploaded as. `all_bounced` is for
    files that only list bounced addresses."""
    table = read_table(content, filename)
    if all_bounced:
        column = detect_mapping(table).fields["email"]
        if column is None:
            raise OutcomeFileError("No email column was found in this file")
        table_rows = ([row[column], "bounce", "5.1.1"] for row in table.rows if column < len(row))
        columns = ["email", "event", "enhanced_code"]
    else:
        table_rows, columns = table.rows, table.columns
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(columns)
    writer.writerows(table_rows)
    return list(parse_events(text.getvalue()))


class OutcomeStore:
    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def add(self, events: list[Outcome]) -> dict:
        """Save one result per address. A bounce outweighs a delivery; policy bounces say
        nothing about the mailbox and are only counted."""
        from oikko_email.saas.store import AppStore
        from oikko_email.saas.verifier_store import PostgresVerifierCache

        results: dict[str, tuple[str, datetime]] = {}
        stop: dict[str, str] = {}
        other = 0
        for event in events:
            address, kind = event.normalized_email.lower(), event.classification
            if kind in {"complaint", "unsubscribe"}:
                stop[address] = kind
            if kind == "hard_bounce_mailbox":
                results[address] = ("bounced", event.occurred_at)
            elif kind in DELIVERED:
                results.setdefault(address, ("delivered", event.occurred_at))
            else:
                other += 1
        # A file of bounces alone cannot give a bounce rate.
        complete = any(result == "delivered" for result, _ in results.values())
        matched = 0
        with self.store.connect() as connection:
            salt = SuppressionStore.salt(connection)
            for address, (result, at) in results.items():
                row = connection.execute(
                    "INSERT INTO send_outcomes AS o"
                    " (tenant, key, result, complete, occurred_at, status, score, provider)"
                    " SELECT %(tenant)s, %(key)s, %(result)s, %(complete)s, %(at)s,"
                    " a.status, a.score, a.provider FROM (SELECT 1) AS one LEFT JOIN LATERAL"
                    " (SELECT status, score, provider FROM answers_given WHERE tenant = %(tenant)s"
                    # Reports often carry only a date, so the whole day counts.
                    " AND key = %(key)s AND at < date_trunc('day', %(at)s) + interval '1 day'"
                    " ORDER BY at DESC LIMIT 1) AS a ON true"
                    " ON CONFLICT (tenant, key) DO UPDATE SET"
                    " result = CASE WHEN o.result = 'bounced' THEN 'bounced'"
                    " ELSE EXCLUDED.result END,"
                    " complete = o.complete OR EXCLUDED.complete,"
                    " occurred_at = EXCLUDED.occurred_at,"
                    " status = coalesce(EXCLUDED.status, o.status),"
                    " score = coalesce(EXCLUDED.score, o.score),"
                    " provider = coalesce(EXCLUDED.provider, o.provider) RETURNING status",
                    {"tenant": self.tenant, "key": key_of(salt, address), "result": result,
                     "complete": complete, "at": at},
                ).fetchone()  # fmt: skip
                matched += row["status"] is not None
        bounced = [address for address, (result, _) in results.items() if result == "bounced"]
        PostgresVerifierCache(self.store, self.tenant).add_bounces(bounced, "report")
        blocked = AppStore(self.store).add_suppressions(
            self.tenant, None, [("EMAIL", address, kind) for address, kind in stop.items()],
            "send report",
        )  # fmt: skip
        return {
            "addresses": len(results),
            "matched": matched,
            "bounced": len(bounced),
            "blocked": blocked["added"],
            "other_events": other,
        }

    def summary(self) -> list[dict]:
        """Bounces per kind of answer, for this workspace."""
        return bounce_rates(self.store, "status", self.tenant)


def bounce_rates(store, by: str, tenant: str | None = None, status: str = "") -> list[dict]:
    """`by` is 'status' or 'provider'. Only from reports that also name deliveries."""
    if by not in {"status", "provider"}:
        raise ValueError(by)
    with store.connect() as connection:
        rows = connection.execute(
            f"SELECT {by} AS name, count(*) AS sent,"
            " count(*) FILTER (WHERE result = 'bounced') AS bounced FROM send_outcomes"
            " WHERE complete AND status IS NOT NULL AND (%s::text IS NULL OR tenant = %s)"
            " AND (%s = '' OR status = %s) GROUP BY 1 ORDER BY sent DESC",
            (tenant, tenant, status, status),
        ).fetchall()
    return [
        {
            **row,
            "bounce_rate": row["bounced"] / row["sent"],
            "at_most": upper_bound(row["bounced"], row["sent"]),
        }
        for row in rows
    ]


# ----- scores ---------------------------------------------------------------------------------


def measured_scores(store) -> dict[tuple[int, int], tuple[int, int]]:
    """For accept-all companies: score band → (share delivered in percent, sends behind it).
    Bands with too few sends are left out, and their scores stay estimates."""
    least = _learning("min_outcomes", 1000)
    found = {}
    with store.connect() as connection:
        for low, high in BANDS:
            row = connection.execute(
                "SELECT count(*) AS sent, count(*) FILTER (WHERE result = 'delivered') AS good,"
                " count(DISTINCT tenant) AS workspaces"
                " FROM send_outcomes WHERE complete AND status = ANY(%s)"
                " AND score BETWEEN %s AND %s",
                (list(ACCEPT_ALL), low, high),
            ).fetchone()
            # One workspace alone, honest or not, may not set the scores of all others.
            if row["sent"] >= least and row["workspaces"] >= _learning("min_workspaces", 3):
                found[low, high] = (round(100 * row["good"] / row["sent"]), row["sent"])
    return found


# ----- are providers still honest? --------------------------------------------------------------


@dataclass(frozen=True)
class Drift:
    provider: str
    detail: str


class ProviderDays:
    def __init__(self, store) -> None:
        self.store = store

    def add(self, provider: str, probe: DomainProbe, asked: int) -> None:
        refused, _ = refusal(probe)
        control = probe.control.code if probe.control else None
        rejected = [a for a, reply in probe.replies.items() if reply.code and reply.code >= 550]
        answered = [a for a, reply in probe.replies.items() if reply.code]
        with self.store.connect() as connection:
            published = {
                row["address"]
                for row in connection.execute(
                    "SELECT DISTINCT address FROM email_evidence WHERE address = ANY(%s)"
                    " AND last_seen_at > now() - interval '90 days'",
                    (answered,),
                ).fetchall()
            }
            connection.execute(
                "INSERT INTO provider_days AS d (provider, sessions, refused, asked,"
                " random_asked, random_accepted, published_asked, published_rejected)"
                " VALUES (%s, 1, %s, %s, %s, %s, %s, %s) ON CONFLICT (provider, day) DO UPDATE SET"
                " sessions = d.sessions + 1, refused = d.refused + EXCLUDED.refused,"
                " asked = d.asked + EXCLUDED.asked,"
                " random_asked = d.random_asked + EXCLUDED.random_asked,"
                " random_accepted = d.random_accepted + EXCLUDED.random_accepted,"
                " published_asked = d.published_asked + EXCLUDED.published_asked,"
                " published_rejected = d.published_rejected + EXCLUDED.published_rejected",
                (
                    provider,
                    int(refused),
                    asked,
                    int(control is not None and probe.catch_all is not None),
                    int(control is not None and probe.catch_all is True),
                    len(published),
                    len(published.intersection(rejected)),
                ),
            )

    def drifted(self) -> list[Drift]:
        """Providers that suddenly accept random addresses, or reject published ones, far more
        often than in the weeks before. Their yes or no proves nothing meanwhile."""
        recent = (
            "sum({0}) FILTER (WHERE day >= today - 1) AS {0}_now,"
            " sum({0}) FILTER (WHERE day < today - 1) AS {0}_before"
        )
        names = ("random_asked", "random_accepted", "published_asked", "published_rejected")
        with self.store.connect() as connection:
            rows = connection.execute(
                f"SELECT provider, {', '.join(recent.format(name) for name in names)}"
                " FROM provider_days, (SELECT (now() AT TIME ZONE 'UTC')::date AS today) AS t"
                " WHERE day > today - 30 GROUP BY provider"
            ).fetchall()
        found = []
        for row in rows:
            if row["provider"] in MIXED:
                continue
            if jumped(row, "random_asked", "random_accepted"):
                found.append(Drift(row["provider"], "it suddenly accepts addresses we made up"))
            elif jumped(row, "published_asked", "published_rejected"):
                found.append(Drift(row["provider"], "it suddenly rejects published addresses"))
        return found


def jumped(row: dict, asked: str, hits: str) -> bool:
    now, before = row[f"{asked}_now"] or 0, row[f"{asked}_before"] or 0
    if now < _learning("drift_sample", 30) or before < _learning("drift_baseline", 100):
        return False
    share, usual = (row[f"{hits}_now"] or 0) / now, (row[f"{hits}_before"] or 0) / before
    return share - usual > _learning("drift_jump", 0.3)


# ----- for the operator ---------------------------------------------------------------------------


def report(store, days: int = 30) -> dict:
    with store.connect() as connection:
        answers = connection.execute(
            "SELECT count(*) AS answers, count(*) FILTER (WHERE status = 'unknown') AS unknown,"
            " count(*) FILTER (WHERE reused) AS reused FROM answers_given"
            " WHERE at > now() - make_interval(days => %s)",
            (days,),
        ).fetchone()
        providers = connection.execute(
            "SELECT provider, sum(sessions)::int AS sessions, sum(refused)::int AS refused,"
            " sum(asked)::int AS checks FROM provider_days"
            " WHERE day > (now() AT TIME ZONE 'UTC')::date - %s::int"
            " GROUP BY provider ORDER BY checks DESC",
            (days,),
        ).fetchall()
        earned = connection.execute(
            "SELECT coalesce(-sum(amount), 0)::int AS n FROM credit_ledger"
            " WHERE kind IN ('list', 'lookup') AND at > now() - make_interval(days => %s)",
            (days,),
        ).fetchone()["n"]
    checks = sum(row["checks"] for row in providers)
    total = answers["answers"]
    return {
        "days": days,
        "answers": total,
        "unknown_rate": answers["unknown"] / total if total else None,
        "reused_rate": answers["reused"] / total if total else None,
        "checks": checks,
        "credits_earned": earned,
        "checks_per_credit": round(checks / earned, 2) if earned else None,
        "providers": [dict(row) for row in providers],
        "bounces_of_safe_to_send": bounce_rates(store, "provider", status="valid"),
        "bounces_by_answer": bounce_rates(store, "status"),
        "measured_scores": [
            {"score": f"{low}-{high}", "delivered_percent": share, "sends": sends}
            for (low, high), (share, sends) in measured_scores(store).items()
        ],
        "not_trusted": [drift.__dict__ for drift in ProviderDays(store).drifted()],
    }


def purge(connection) -> None:
    connection.execute("DELETE FROM answers_given WHERE at < now() - %s::interval", (KEEP,))
    connection.execute("DELETE FROM provider_days WHERE day < current_date - 400")


def erase(connection, salt: str, addresses: list[str]) -> None:
    """Opt-outs and data requests."""
    keys = [key_of(salt, address) for address in addresses]
    for table in ("answers_given", "send_outcomes"):
        connection.execute(f"DELETE FROM {table} WHERE key = ANY(%s)", (keys,))
