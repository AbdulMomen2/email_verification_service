"""What one workspace may use, so a single bad client cannot spoil it for the others.

Credits are no protection here: a list of dead addresses costs its owner nothing, but every
refused question costs our sending addresses reputation.
"""

from oikko_email import settings
from oikko_email.saas import webhook_store

MIGRATION = """
CREATE TABLE IF NOT EXISTS workspace_limits (
    tenant text PRIMARY KEY,
    daily_leads integer,
    active_lists integer
);
CREATE TABLE IF NOT EXISTS workspace_leads (
    tenant text NOT NULL,
    day date NOT NULL DEFAULT (now() AT TIME ZONE 'UTC')::date,
    leads integer NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant, day)
);
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS asked integer NOT NULL DEFAULT 0;
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS asked_bad integer NOT NULL DEFAULT 0;
ALTER TABLE list_jobs ADD COLUMN IF NOT EXISTS quality_ok boolean NOT NULL DEFAULT false;
"""
DEAD = frozenset({"mailbox_not_found", "mailbox_disabled"})
UNFINISHED = ("queued", "running", "retry_wait", "paused")


class LimitReached(ValueError):
    pass


def _abuse(key: str, default):
    return settings.get(f"abuse.{key}", default)


def sample_size() -> int:
    return _abuse("min_rows_before_check", 200)


class LimitStore:
    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def _limits(self, connection) -> dict:
        row = (
            connection.execute(
                "SELECT daily_leads, active_lists FROM workspace_limits WHERE tenant = %s",
                (self.tenant,),
            ).fetchone()
            or {}
        )
        return {
            "daily_leads": row.get("daily_leads") or _abuse("daily_rows_per_tenant", 50_000),
            "active_lists": row.get("active_lists") or _abuse("active_lists_per_tenant", 20),
        }

    def show(self) -> dict:
        with self.store.connect() as connection:
            used = connection.execute(
                "SELECT leads FROM workspace_leads WHERE tenant = %s"
                " AND day = (now() AT TIME ZONE 'UTC')::date",
                (self.tenant,),
            ).fetchone()
            return {**self._limits(connection), "leads_today": used["leads"] if used else 0}

    def set(self, **limits: int | None) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO workspace_limits (tenant, daily_leads, active_lists)"
                " VALUES (%s, %s, %s) ON CONFLICT (tenant) DO UPDATE SET"
                " daily_leads = coalesce(EXCLUDED.daily_leads, workspace_limits.daily_leads),"
                " active_lists = coalesce(EXCLUDED.active_lists, workspace_limits.active_lists)",
                (self.tenant, limits.get("daily_leads"), limits.get("active_lists")),
            )

    def take(self, leads: int, *, new_list: bool = False) -> None:
        """Count leads against today's limit. Raises `LimitReached`, counting nothing."""
        with self.store.connect() as connection:
            limits = self._limits(connection)
            used = connection.execute(
                "INSERT INTO workspace_leads (tenant, leads) VALUES (%s, %s)"
                " ON CONFLICT (tenant, day) DO UPDATE"
                " SET leads = workspace_leads.leads + EXCLUDED.leads RETURNING leads",
                (self.tenant, leads),
            ).fetchone()["leads"]
            most = limits["daily_leads"]
            if used > most:
                left = max(most - (used - leads), 0)
                raise LimitReached(
                    f"This workspace can check {most:,} leads a day and has {left:,} left today."
                    " The limit resets at midnight UTC."
                )
            if new_list:
                running = connection.execute(
                    "SELECT count(*) AS n FROM list_jobs WHERE tenant = %s AND status = ANY(%s)"
                    " AND NOT (status = 'paused' AND pause_reason IN ('invalid', 'opted_out'))",
                    (self.tenant, list(UNFINISHED)),
                ).fetchone()["n"]
                if running >= limits["active_lists"]:
                    raise LimitReached(
                        f"{running} lists are unfinished, which is the most at one time."
                        " Wait for one to finish, or stop one."
                    )

    def release(self) -> int:
        """Operator only: let lists that were stopped for quality go on."""
        with self.store.connect() as connection:
            return connection.execute(
                "UPDATE list_jobs SET status = 'running', stage = 'processing',"
                " pause_reason = NULL, quality_ok = true, ready_at = now(), updated_at = now()"
                " WHERE tenant = %s AND status = 'paused' AND pause_reason IN ('invalid',"
                " 'opted_out')",
                (self.tenant,),
            ).rowcount


def _dead(result: dict) -> bool | None:
    """Is the address in the file dead? None when no mail server has said anything about it.

    Saved answers count like fresh ones: leaving them out would count the dead addresses of a
    good list but not its living ones, which are the ones we tend to know already."""
    if "replaces" in result:
        return result["replaces"].get("sub_status") in DEAD or None
    if result.get("mode") != "verify":
        return None
    if result.get("is_catch_all"):
        return False
    return result.get("sub_status") in DEAD if result.get("smtp_code") else None


def judge(connection, job_id, results: list[dict]) -> None:
    """Once, after the first answers: stop a list whose addresses are mostly dead."""
    seen = [dead for dead in map(_dead, results) if dead is not None]
    if not seen:
        return
    job = connection.execute(
        "UPDATE list_jobs SET asked = asked + %s, asked_bad = asked_bad + %s WHERE id = %s"
        " RETURNING asked, asked_bad, quality_ok",
        (len(seen), sum(seen), job_id),
    ).fetchone()
    if job["quality_ok"] or job["asked"] < sample_size():
        return
    if job["asked_bad"] > job["asked"] * _abuse("max_invalid_rate_upload", 0.5):
        pause(connection, job_id, "invalid")
    else:
        connection.execute("UPDATE list_jobs SET quality_ok = true WHERE id = %s", (job_id,))


def too_many_opted_out(addresses: int, opted_out: int) -> bool:
    share = _abuse("max_suppressed_rate_upload", 0.05)
    return addresses >= sample_size() and opted_out > addresses * share


def pause(connection, job_id, reason: str) -> None:
    connection.execute(
        "UPDATE list_jobs SET status = 'paused', stage = 'paused', pause_reason = %s,"
        " ready_at = NULL, updated_at = now() WHERE id = %s"
        " AND status IN ('running', 'retry_wait')",
        (reason, job_id),
    )
    webhook_store.record(connection, job_id)
