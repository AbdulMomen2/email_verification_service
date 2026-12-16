"""Tell a client's own system when a list is finished, paused or failed.

Signed like the campaign webhooks (`jobs.webhooks`). The address comes from a client, so it
may only lead to a public host: the connection goes to the IP address that was checked.
"""

import http.client
import json
import logging
import secrets
import socket
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

from psycopg.types.json import Jsonb

from oikko_email.jobs.webhooks import MAX_ATTEMPTS, signature
from oikko_email.verification.routing import is_public_destination

logger = logging.getLogger(__name__)
MIGRATION = """
CREATE TABLE IF NOT EXISTS workspace_webhooks (
    tenant text PRIMARY KEY,
    url text NOT NULL,
    secret text NOT NULL,
    last_status text,
    last_at timestamptz
);
CREATE TABLE IF NOT EXISTS list_events (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    type text NOT NULL,
    payload jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    due_at timestamptz NOT NULL DEFAULT now(),
    leased boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS list_events_due ON list_events (due_at);
"""
TIMEOUT_S = 5
LEASE = "1 minute"


class WebhookError(ValueError):
    pass


def check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = 0
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.fragment
        or port == 0
        or "\\" in url
        or any(not 33 <= ord(character) <= 126 for character in url)
        or len(url) > 2000
    ):
        raise WebhookError("Enter a full https:// address without a user name or password")
    return url


def public_address(host: str, port: int) -> str:
    """One address of the host, after checking that all of them are public."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except OSError:
        raise WebhookError("This host name does not exist") from None
    if not found or not all(is_public_destination(address) for address in found):
        raise WebhookError("This address is not on the public internet")
    return sorted(found, key=lambda address: ":" in address)[0]


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, address: str) -> None:
        super().__init__(host, port, timeout=TIMEOUT_S, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        raw = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def post(url: str, body: bytes, headers: dict) -> int:
    """The status code. Redirects are not followed."""
    parts = urlsplit(check_url(url))
    port = parts.port or 443
    connection = _Pinned(parts.hostname, port, public_address(parts.hostname, port))
    try:
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        connection.request("POST", path, body, headers)
        return connection.getresponse().status
    finally:
        connection.close()


class WebhookStore:
    def __init__(self, store, tenant: str) -> None:
        self.store = store
        self.tenant = tenant

    def show(self) -> dict:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT url, last_status, last_at FROM workspace_webhooks WHERE tenant = %s",
                (self.tenant,),
            ).fetchone()
        if row is None:
            return {"url": None, "last_status": None, "last_at": None}
        return {**row, "last_at": row["last_at"] and row["last_at"].isoformat()}

    def set(self, url: str) -> str:
        """Returns the new signing secret, which is shown only once."""
        url, secret = check_url(url), secrets.token_hex(32)
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO workspace_webhooks (tenant, url, secret) VALUES (%s, %s, %s)"
                " ON CONFLICT (tenant) DO UPDATE SET url = EXCLUDED.url,"
                " secret = EXCLUDED.secret, last_status = NULL, last_at = NULL",
                (self.tenant, url, secret),
            )
        return secret

    def remove(self) -> None:
        with self.store.connect() as connection:
            connection.execute("DELETE FROM workspace_webhooks WHERE tenant = %s", (self.tenant,))
            connection.execute("DELETE FROM list_events WHERE tenant = %s", (self.tenant,))

    def test(self) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO list_events (id, tenant, type, payload) VALUES (%s, %s, %s, %s)",
                (uuid4(), self.tenant, "test", Jsonb({})),
            )


def record(connection, job_id) -> None:
    """Called in the transaction that changes a list's status."""
    connection.execute(
        "INSERT INTO list_events (id, tenant, type, payload)"
        " SELECT %s, j.tenant, 'list.' || j.status, jsonb_build_object('list_id', j.id,"
        " 'name', j.name, 'status', j.status, 'reason', j.pause_reason, 'rows', j.total,"
        " 'done', j.processed, 'counts', (SELECT coalesce(jsonb_object_agg(status, n), '{}')"
        " FROM (SELECT status, count(*) AS n FROM list_job_rows WHERE job_id = j.id"
        " GROUP BY status) AS c))"
        " FROM list_jobs j JOIN workspace_webhooks w ON w.tenant = j.tenant WHERE j.id = %s",
        (uuid4(), job_id),
    )


def deliver_next(store, transport: Callable[[str, bytes, dict], int] = post) -> bool:
    """Send one due event; one at a time per workspace. False when there is none."""
    with store.connect() as connection:
        event = connection.execute(
            "UPDATE list_events SET attempts = attempts + 1, leased = true,"
            f" due_at = now() + interval '{LEASE}' WHERE id = (SELECT e.id FROM list_events e"
            " WHERE e.due_at <= now() AND NOT EXISTS (SELECT 1 FROM list_events busy"
            " WHERE busy.tenant = e.tenant AND busy.leased AND busy.due_at > now())"
            " ORDER BY e.due_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *"
        ).fetchone()
        if event is None:
            return False
        hook = connection.execute(
            "SELECT url, secret FROM workspace_webhooks WHERE tenant = %s", (event["tenant"],)
        ).fetchone()
    outcome, done = "removed", True
    if hook:
        outcome, done = _send(hook, event, transport)
    with store.connect() as connection:
        if done or event["attempts"] >= MAX_ATTEMPTS:
            connection.execute("DELETE FROM list_events WHERE id = %s", (event["id"],))
        else:
            connection.execute(
                "UPDATE list_events SET leased = false,"
                " due_at = now() + make_interval(secs => %s) WHERE id = %s",
                (min(3600, 5 * 4 ** (event["attempts"] - 1)), event["id"]),
            )
        connection.execute(
            "UPDATE workspace_webhooks SET last_status = %s, last_at = %s WHERE tenant = %s",
            (outcome, datetime.now(UTC), event["tenant"]),
        )
    return True


def _send(hook: dict, event: dict, transport) -> tuple[str, bool]:
    """(what happened, whether that is the end of it)"""
    event_id, now = str(event["id"]), int(time())
    body = json.dumps(
        {
            "id": event_id,
            "type": event["type"],
            "occurred_at": event["occurred_at"].isoformat(),
            "data": event["payload"],
        }
    ).encode()
    headers = {
        "Content-Type": "application/json",
        "X-Oikko-Event-Id": event_id,
        "X-Oikko-Event-Timestamp": str(now),
        "X-Oikko-Event-Signature": signature(bytes.fromhex(hook["secret"]), now, event_id, body),
    }
    try:
        status = transport(hook["url"], body, headers)
    except WebhookError as error:
        return str(error), True
    except ssl.SSLError:
        return "The certificate is not valid", False
    except (OSError, http.client.HTTPException):
        logger.warning("list_webhook_unreachable event=%s", event_id)
        return "No answer", False
    if 200 <= status < 300:
        return "delivered", True
    return f"HTTP {status}", status not in {408, 425, 429} and status < 500
