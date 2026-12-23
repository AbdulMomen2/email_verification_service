"""Requests from the public site: to be invited, a question, or about a person's own data.

The address is kept readable because the operator must answer it; a request is deleted once
it is handled (`oikko-email requests done ID`). Logs never carry the address.
"""

import logging

logger = logging.getLogger(__name__)

MIGRATION = """
CREATE TABLE IF NOT EXISTS access_requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    kind text NOT NULL CHECK (kind IN ('access', 'question', 'privacy')),
    email text NOT NULL,
    note text NOT NULL DEFAULT '',
    UNIQUE (kind, email)
);
"""
KINDS = ("access", "question", "privacy")
MAX_OPEN = 5000
MAX_NOTE = 2000


class TooManyRequests(Exception):
    """The queue is full: someone is filling it, and the operator must look first."""


class AccessRequests:
    def __init__(self, store) -> None:
        self.store = store

    def add(self, kind: str, email: str, note: str = "") -> None:
        """Record a request. Asking twice keeps one request with the latest note."""
        if kind not in KINDS:
            raise ValueError(f"Unknown request kind {kind}")
        with self.store.connect() as connection:
            count = connection.execute("SELECT count(*) AS n FROM access_requests").fetchone()["n"]
            if count >= MAX_OPEN:
                raise TooManyRequests
            connection.execute(
                "INSERT INTO access_requests (kind, email, note) VALUES (%s, %s, %s)"
                " ON CONFLICT (kind, email) DO UPDATE SET note = EXCLUDED.note, at = now()",
                (kind, email.strip().lower(), note.strip()[:MAX_NOTE]),
            )
        logger.info("access_request_received kind=%s", kind)

    def open(self) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT id, at, kind, email, note FROM access_requests ORDER BY at, id"
            ).fetchall()
        return [{**row, "at": row["at"].isoformat()} for row in rows]

    def done(self, request_id: int) -> bool:
        with self.store.connect() as connection:
            deleted = connection.execute(
                "DELETE FROM access_requests WHERE id = %s", (request_id,)
            ).rowcount
        return bool(deleted)
