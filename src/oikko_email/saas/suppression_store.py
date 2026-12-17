"""The suppression list shared by the verifier and the finder (spec R9, DATA-1, LAW-5).

Opt-outs, complaints and reported spam traps apply to every tenant. Only a salted
SHA-256 of the address is stored, so the list never holds the people who opted out.
A workspace's own list (`app_suppressions`) also applies, to that workspace only.
"""

import hashlib
import hmac
import os
import secrets
from collections.abc import Callable

from oikko_email.saas import shared_answers
from oikko_email.verification.address import inspect_address

REASONS = ("opt_out", "complaint", "spam_trap", "data_request")

MIGRATION = """
CREATE TABLE IF NOT EXISTS suppression (
    email_hash bytea PRIMARY KEY,
    reason text NOT NULL,
    source text NOT NULL DEFAULT '',
    at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS suppression_salt (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    salt text,
    fingerprint text NOT NULL
);
CREATE INDEX IF NOT EXISTS app_suppressions_lookup
    ON app_suppressions (tenant, scope, lower(value));
"""


class SuppressionSaltError(RuntimeError):
    """The configured salt is not the one the stored hashes were made with."""


def normalize(address: str) -> str | None:
    normalized = inspect_address(address).normalized
    return normalized.lower() if normalized else None


def _fingerprint(salt: str) -> str:
    return hashlib.sha256(b"oikko-suppression-salt:" + salt.encode()).hexdigest()


class SuppressionStore:
    def __init__(self, store, tenant: str | None = None) -> None:
        self.store = store
        self.tenant = tenant

    # ----- hashing ------------------------------------------------------------

    @staticmethod
    def salt(connection) -> str:
        """OIKKO_SUPPRESSION_SALT, or one generated on first use and kept in the database.

        A changed salt would silently un-suppress everyone, so a mismatch is an error.
        """
        configured = os.getenv("OIKKO_SUPPRESSION_SALT", "")
        read = "SELECT salt, fingerprint FROM suppression_salt"
        row = connection.execute(read).fetchone()
        if row is None:
            fresh = configured or secrets.token_hex(32)
            connection.execute(
                "INSERT INTO suppression_salt (salt, fingerprint) VALUES (%s, %s)"
                " ON CONFLICT DO NOTHING",
                (None if configured else fresh, _fingerprint(fresh)),
            )
            row = connection.execute(read).fetchone()
        salt = configured or row["salt"]
        if not salt or not hmac.compare_digest(_fingerprint(salt), row["fingerprint"]):
            raise SuppressionSaltError(
                "OIKKO_SUPPRESSION_SALT does not match the salt of the stored suppression list"
            )
        return salt

    @staticmethod
    def _hash(salt: str, address: str) -> bytes:
        return hashlib.sha256((address + salt).encode("utf-8")).digest()

    @staticmethod
    def holds(connection, salt: str, address: str) -> bool:
        row = connection.execute(
            "SELECT 1 FROM suppression WHERE email_hash = %s",
            (SuppressionStore._hash(salt, address),),
        ).fetchone()
        return row is not None

    # ----- reads --------------------------------------------------------------

    def match(self, addresses) -> set[str]:
        """The suppressed ones among already normalized, lowercase addresses."""
        wanted = {address for address in addresses if address}
        if not wanted:
            return set()
        with self.store.connect() as connection:
            salt = self.salt(connection)
            hashes = {self._hash(salt, address): address for address in wanted}
            rows = connection.execute(
                "SELECT email_hash FROM suppression WHERE email_hash = ANY(%s)", (list(hashes),)
            ).fetchall()
            found = {hashes[bytes(row["email_hash"])] for row in rows}
            if self.tenant is not None:
                domains = {address.rsplit("@", 1)[-1] for address in wanted}
                rows = connection.execute(
                    "SELECT scope, lower(value) AS value FROM app_suppressions WHERE tenant = %s"
                    " AND ((scope = 'EMAIL' AND lower(value) = ANY(%s))"
                    " OR (scope = 'DOMAIN' AND lower(value) = ANY(%s)))",
                    (self.tenant, list(wanted), list(domains)),
                ).fetchall()
                own = {(row["scope"], row["value"]) for row in rows}
                found |= {
                    address
                    for address in wanted
                    if ("EMAIL", address) in own or ("DOMAIN", address.rsplit("@", 1)[-1]) in own
                }
        return found

    def suppressed(self, address: str) -> bool:
        return bool(self.match([address]))

    def snapshot(self, connection) -> Callable[[str], bool] | None:
        """The shared list as an in-memory check, for screening many rows at once."""
        rows = connection.execute("SELECT email_hash FROM suppression").fetchall()
        if not rows:
            return None
        salt = self.salt(connection)
        hashes = frozenset(bytes(row["email_hash"]) for row in rows)
        return lambda address: self._hash(salt, address) in hashes

    def counts(self) -> dict[str, int]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT reason, count(*) AS n FROM suppression GROUP BY reason ORDER BY reason"
            ).fetchall()
        return {row["reason"]: row["n"] for row in rows}

    # ----- writes -------------------------------------------------------------

    def add(self, addresses, reason: str, source: str = "") -> dict[str, int]:
        """Suppress for every tenant and drop cached verdicts for those addresses."""
        if reason not in REASONS:
            raise ValueError(f"reason must be one of: {', '.join(REASONS)}")
        raw = list(addresses)
        normalized = [address for address in map(normalize, raw) if address]
        added = 0
        from oikko_email.saas.evidence_store import forget
        from oikko_email.saas.learning_store import erase

        with self.store.connect() as connection:
            salt = self.salt(connection)
            for address in sorted(set(normalized)):
                added += connection.execute(
                    "INSERT INTO suppression (email_hash, reason, source) VALUES (%s, %s, %s)"
                    " ON CONFLICT DO NOTHING",
                    (self._hash(salt, address), reason, source[:100]),
                ).rowcount
            connection.execute(
                "DELETE FROM verifier_results WHERE normalized_email = ANY(%s)", (normalized,)
            )
            forget(connection, normalized)
            shared_answers.erase(connection, salt, normalized)
            erase(connection, salt, normalized)
        return {
            "added": added,
            "already_present": len(set(normalized)) - added,
            "invalid": len(raw) - len(normalized),
        }

    def remove(self, address: str) -> bool:
        """Operator only: undo a mistaken entry."""
        normalized = normalize(address)
        if normalized is None:
            return False
        with self.store.connect() as connection:
            return (
                connection.execute(
                    "DELETE FROM suppression WHERE email_hash = %s",
                    (self._hash(self.salt(connection), normalized),),
                ).rowcount
                == 1
            )


def _result_address(result: dict) -> str | None:
    address = result.get("email") if result.get("mode") == "find" else result.get("normalized")
    return address.lower() if address else None


def mask_suppressed(suppression: SuppressionStore, rows: list[dict]) -> list[dict]:
    """Hide results whose address was suppressed after the row was checked (R9).

    The customer's own source columns stay as uploaded; only Oikko's answer changes.
    """
    blocked = suppression.match(_result_address(row["result"]) for row in rows)
    if not blocked:
        return rows
    masked = []
    for row in rows:
        if _result_address(row["result"]) in blocked:
            result = {
                **row["result"],
                "status": "do_not_mail",
                "sub_status": "suppressed",
                "confidence": None,
                "reasons": ["suppressed"],
                "steps": [],
            }
            if result.get("mode") == "find":
                result.update(email=None, candidates=[], verification=None, evidence=[],
                              pattern=None, source=None)  # fmt: skip
            row = {**row, "status": "do_not_mail", "result": result}
        masked.append(row)
    return masked
