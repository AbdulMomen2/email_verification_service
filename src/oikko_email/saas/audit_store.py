"""Activity log of a workspace (spec SEC-2): who did what, when. Never an address."""

import logging
import re
from collections.abc import Iterator

from oikko_email import settings

logger = logging.getLogger(__name__)

MIGRATION = """
CREATE TABLE IF NOT EXISTS audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    actor text NOT NULL,
    action text NOT NULL,
    target text NOT NULL DEFAULT '',
    count integer
);
CREATE INDEX IF NOT EXISTS audit_events_tenant ON audit_events (tenant, at DESC, id DESC);
"""
ACTIONS = (
    "sign_in", "password_changed", "workspace_updated", "list_created", "list_renamed",
    "list_stopped", "list_resumed", "list_deleted", "list_exported", "results_exported",
    "results_deleted", "addresses_blocked", "addresses_unblocked", "blocked_exported",
    "bounces_reported", "opt_outs_added", "health_checked", "webhook_changed", "webhook_removed",
    "send_results_added", "credits_granted", "limits_changed", "request_handled",
    "invite_added", "invite_removed", "checking_paused", "checking_resumed",
)  # fmt: skip
ADDRESS = re.compile(r"[^\s@]+@[^\s@]+")


class AuditStore:
    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def add(self, actor: str, action: str, target: str = "", count: int | None = None) -> None:
        """Record one action. The action already happened, so a failure here is logged and
        does not turn it into an error."""
        if action not in ACTIONS:
            raise ValueError(f"Unknown action {action}")
        try:
            with self.store.connect() as connection:
                connection.execute(
                    "INSERT INTO audit_events (tenant, actor, action, target, count)"
                    " VALUES (%s, %s, %s, %s, %s)",
                    (self.tenant, actor[:120], action, ADDRESS.sub("[address]", target)[:160],
                     count),
                )  # fmt: skip
        except Exception:
            logger.exception("audit_write_failed action=%s", action)

    def search(self, action: str = "", offset: int = 0, limit: int = 50) -> dict:
        where, params = "WHERE tenant = %s", [self.tenant]
        if action:
            where += " AND action = %s"
            params.append(action)
        with self.store.connect() as connection:
            total = connection.execute(
                f"SELECT count(*) AS n FROM audit_events {where}", params
            ).fetchone()["n"]
            rows = connection.execute(
                f"SELECT id, at, actor, action, target, count FROM audit_events {where}"
                " ORDER BY at DESC, id DESC OFFSET %s LIMIT %s",
                [*params, offset, limit],
            ).fetchall()
        return {"total": total, "events": [{**row, "at": row["at"].isoformat()} for row in rows]}

    def export(self, action: str = "") -> Iterator[list]:
        offset = 0
        while events := self.search(action, offset, 1000)["events"]:
            for event in events:
                yield [event[key] for key in ("at", "actor", "action", "target", "count")]
            offset += len(events)


def purge_audit(connection) -> None:
    connection.execute(
        "DELETE FROM audit_events WHERE at < now() - make_interval(months => %s)",
        (settings.get("retention.audit_months", 18),),
    )
