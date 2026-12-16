"""Deliver terminal job events through a PostgreSQL outbox."""

import hashlib
import hmac
import http.client
import json
import logging
import os
from dataclasses import dataclass
from time import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 8
LEASE_SECONDS = 60

MIGRATION = """
CREATE TABLE IF NOT EXISTS verification_webhook_events (
    id uuid PRIMARY KEY,
    job_id uuid NOT NULL UNIQUE REFERENCES verification_jobs(id) ON DELETE CASCADE,
    tenant text NOT NULL,
    payload jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    due_at timestamptz NOT NULL DEFAULT now(),
    lease_token uuid,
    lease_until timestamptz,
    outcome text CHECK (outcome IN ('DELIVERED', 'EXHAUSTED', 'REJECTED')),
    last_status integer
);
CREATE INDEX IF NOT EXISTS webhook_due ON verification_webhook_events (due_at, id)
    WHERE outcome IS NULL;
"""


@dataclass(frozen=True, repr=False)
class Destination:
    url: str
    secret: bytes


def configured_destinations() -> dict[str, Destination]:
    data = json.loads(os.getenv("OIKKO_WEBHOOK_DESTINATIONS", "{}"))
    if not isinstance(data, dict):
        raise ValueError("Expected an object mapping tenants to webhook destinations")
    destinations = {}
    for tenant, value in data.items():
        if not isinstance(value, dict):
            raise ValueError("Malformed webhook destination")
        url = value.get("url")
        if not isinstance(url, str):
            raise ValueError("Malformed webhook URL")
        if any(ord(character) < 33 or ord(character) > 126 for character in url):
            raise ValueError("Webhook URL must be encoded ASCII")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.fragment
            or parsed.query
            or "\\" in url
            or parsed.port == 0
        ):
            raise ValueError(
                "Configure an HTTPS webhook URL without credentials, query, or fragment"
            )
        encoded_secret = value.get("secret_hex")
        if not isinstance(encoded_secret, str):
            raise ValueError("Configure a webhook secret of at least 32 bytes encoded as hex")
        secret = bytes.fromhex(encoded_secret)
        if not 32 <= len(secret) <= 128:
            raise ValueError("Configure a webhook secret of 32 to 128 bytes encoded as hex")
        destinations[tenant] = Destination(url, secret)
    return destinations


def record_terminal_event(connection, job_id: UUID) -> None:
    """Called in the same transaction as the terminal state change."""
    connection.execute(
        """INSERT INTO verification_webhook_events (id, job_id, tenant, payload)
           SELECT %s, id, tenant, jsonb_build_object(
             'job_id', id, 'state', state, 'counts', counts, 'error_code', error_code
           )
           FROM verification_jobs WHERE id = %s AND state IN ('COMPLETED', 'FAILED')
           ON CONFLICT (job_id) DO NOTHING""",
        (uuid4(), job_id),
    )


def signature(secret: bytes, timestamp: int, event_id: str, body: bytes) -> str:
    message = f"{timestamp}.{event_id}.".encode("ascii") + body
    return "v1=" + hmac.new(secret, message, hashlib.sha256).hexdigest()


def verify_signature(
    secret: bytes,
    timestamp: str,
    event_id: str,
    provided: str,
    body: bytes,
    *,
    now: int | None = None,
    tolerance: int = 300,
) -> bool:
    """Check authenticity and freshness. Deduplicate verified event IDs in receiver storage."""
    if not all(isinstance(value, str) for value in (timestamp, event_id, provided)):
        return False
    try:
        if len(timestamp) > 12 or not timestamp.isascii() or not timestamp.isdigit():
            return False
        signed_at = int(timestamp)
        if str(UUID(event_id)) != event_id:
            return False
        if abs((int(time()) if now is None else now) - signed_at) > tolerance:
            return False
        if not provided.isascii() or len(provided) != 67:
            return False
        return hmac.compare_digest(signature(secret, signed_at, event_id, body), provided)
    except (TypeError, ValueError):
        return False


def send_https(destination: Destination, body: bytes, headers: dict) -> tuple[int, str | None]:
    parsed = urlsplit(destination.url)
    connection = http.client.HTTPSConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.request("POST", parsed.path or "/", body, headers)
        response = connection.getresponse()
        return response.status, response.getheader("Retry-After")
    finally:
        connection.close()


class WebhookDispatcher:
    def __init__(self, store, destinations: dict[str, Destination], transport=send_https) -> None:
        self.store = store
        self.destinations = destinations
        self.transport = transport

    def _claim(self) -> dict | None:
        with self.store.connect() as connection:
            connection.execute(
                """UPDATE verification_webhook_events SET outcome = 'EXHAUSTED',
                   lease_token = NULL, lease_until = NULL
                   WHERE outcome IS NULL AND attempts >= %s AND lease_until <= now()""",
                (MAX_ATTEMPTS,),
            )
            return connection.execute(
                """WITH due AS (
                   SELECT event.id FROM verification_webhook_events AS event
                   JOIN verification_jobs AS job ON job.id = event.job_id
                   WHERE event.outcome IS NULL AND event.attempts < %s AND event.due_at <= now()
                     AND (event.lease_until IS NULL OR event.lease_until <= now())
                     AND (job.expires_at IS NULL OR job.expires_at > now())
                     AND event.tenant = ANY(%s)
                   ORDER BY event.due_at, event.id LIMIT 1 FOR UPDATE OF event SKIP LOCKED
                 )
                 UPDATE verification_webhook_events AS event
                 SET lease_token = %s, lease_until = now() + make_interval(secs => %s),
                     attempts = event.attempts + 1
                 FROM due WHERE event.id = due.id RETURNING event.*""",
                (MAX_ATTEMPTS, list(self.destinations), uuid4(), LEASE_SECONDS),
            ).fetchone()

    def run_once(self) -> bool:
        if not self.destinations or (event := self._claim()) is None:
            return False
        event_id = str(event["id"])
        body = json.dumps(
            {
                "id": event_id,
                "type": "verification.job.terminal.v1",
                "occurred_at": event["occurred_at"].isoformat(),
                "data": event["payload"],
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        timestamp = int(time())
        destination = self.destinations[event["tenant"]]
        headers = {
            "Content-Type": "application/json",
            "X-Oikko-Event-Id": event_id,
            "X-Oikko-Event-Timestamp": str(timestamp),
            "X-Oikko-Event-Signature": signature(destination.secret, timestamp, event_id, body),
        }
        status, retry_after = None, None
        try:
            status, retry_after = self.transport(destination, body, headers)
        except (OSError, http.client.HTTPException):
            logger.warning("webhook_transport_failure event_id=%s", event_id)
        outcome = None
        if status is not None:
            if 200 <= status < 300:
                outcome = "DELIVERED"
            elif status not in {408, 425, 429} and not 500 <= status <= 599:
                outcome = "REJECTED"
        if outcome is None and event["attempts"] >= MAX_ATTEMPTS:
            outcome = "EXHAUSTED"
        suggested = 0
        if (
            retry_after
            and len(retry_after) <= 8
            and retry_after.isascii()
            and retry_after.isdigit()
        ):
            suggested = int(retry_after)
        delay = min(3600, max(suggested, 5 * 2 ** (event["attempts"] - 1)))
        with self.store.connect() as connection:
            connection.execute(
                """UPDATE verification_webhook_events SET outcome = %s, last_status = %s,
                   lease_token = NULL, lease_until = NULL,
                   due_at = now() + make_interval(secs => %s)
                   WHERE id = %s AND lease_token = %s""",
                (outcome, status, delay, event["id"], event["lease_token"]),
            )
        logger.info("webhook_delivery event_id=%s status=%s outcome=%s", event_id, status, outcome)
        return True
