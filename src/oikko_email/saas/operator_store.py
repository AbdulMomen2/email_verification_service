"""What the platform's operator (super-admin) sees and changes from the app.

Replaces command-line-only work: invites, credits, limits, access requests, and pausing
mail-server checks. Who is an operator comes from `OIKKO_SUPERADMIN_EMAILS` on the server,
never from the database, so no workspace can make itself one.
"""

import os

MIGRATION = """
CREATE TABLE IF NOT EXISTS operator_settings (
    key text PRIMARY KEY,
    value text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS signup_invites (
    value text PRIMARY KEY,
    added_at timestamptz NOT NULL DEFAULT now(),
    added_by text NOT NULL DEFAULT ''
);
"""

PROBING_PAUSED = "probing_paused"


def is_superadmin(email: str | None) -> bool:
    allowed = {e.strip().lower() for e in os.getenv("OIKKO_SUPERADMIN_EMAILS", "").split(",")}
    allowed.discard("")
    return bool(email) and email.strip().lower() in allowed


class OperatorStore:
    def __init__(self, store) -> None:
        self.store = store

    # ----- settings -------------------------------------------------------------------------

    def setting(self, key: str) -> str | None:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT value FROM operator_settings WHERE key = %s", (key,)
            ).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str | None, by: str) -> None:
        with self.store.connect() as connection:
            if value is None:
                connection.execute("DELETE FROM operator_settings WHERE key = %s", (key,))
            else:
                connection.execute(
                    "INSERT INTO operator_settings (key, value, updated_by) VALUES (%s, %s, %s)"
                    " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,"
                    " updated_at = now(), updated_by = EXCLUDED.updated_by",
                    (key, value, by),
                )

    # ----- invites --------------------------------------------------------------------------

    def invites(self) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT value, added_at, added_by FROM signup_invites ORDER BY added_at DESC"
            ).fetchall()
        return [{**row, "added_at": row["added_at"].isoformat()} for row in rows]

    def invite(self, value: str, by: str) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO signup_invites (value, added_by) VALUES (%s, %s)"
                " ON CONFLICT DO NOTHING",
                (value.strip().lower(), by),
            )

    def uninvite(self, value: str) -> bool:
        with self.store.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM signup_invites WHERE value = %s", (value.strip().lower(),)
            )
        return cursor.rowcount > 0

    def invited(self, email: str) -> bool:
        email = email.strip().lower()
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM signup_invites WHERE value = ANY(%s)",
                ([email, email.rpartition("@")[2]],),
            ).fetchone()
        return row is not None

    # ----- overview -------------------------------------------------------------------------

    def overview(self) -> dict:
        with self.store.connect() as connection:
            one = connection.execute(
                "SELECT (SELECT count(*) FROM app_users) AS users,"
                " (SELECT count(*) FROM app_workspaces) AS workspaces,"
                " (SELECT count(*) FROM list_jobs WHERE status IN ('queued', 'running',"
                "  'retry_wait')) AS lists_running,"
                " (SELECT count(*) FROM list_jobs) AS lists_total,"
                " (SELECT coalesce(sum(-amount), 0) FROM credit_ledger"
                "  WHERE kind IN ('list', 'lookup')) AS credits_used,"
                " (SELECT coalesce(sum(amount), 0) FROM credit_ledger"
                "  WHERE kind IN ('signup', 'grant')) AS credits_given,"
                " (SELECT count(*) FROM access_requests) AS open_requests"
            ).fetchone()
        return dict(one)

    def workspaces(self) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT w.tenant, w.name, w.created_at,"
                " (SELECT string_agg(u.email, ', ' ORDER BY u.email) FROM app_memberships m"
                "  JOIN app_users u ON u.id = m.user_id WHERE m.workspace_id = w.id) AS members,"
                " coalesce(c.balance, 0) AS credits,"
                " (SELECT count(*) FROM list_jobs j WHERE j.tenant = w.tenant) AS lists,"
                " (SELECT max(j.created_at) FROM list_jobs j WHERE j.tenant = w.tenant)"
                "  AS last_list_at"
                " FROM app_workspaces w LEFT JOIN credit_accounts c ON c.tenant = w.tenant"
                " ORDER BY w.created_at DESC"
            ).fetchall()
        return [
            {
                **row,
                "created_at": row["created_at"].isoformat(),
                "last_list_at": row["last_list_at"].isoformat() if row["last_list_at"] else None,
            }
            for row in rows
        ]
