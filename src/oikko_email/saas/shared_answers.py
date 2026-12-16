"""Mail servers' answers, reused between workspaces.

Only what a server itself said about a mailbox is kept, under a keyed hash: no address,
company, workspace, list or bounce, and not the reply text, which can contain the address.
"""

import hmac
from hashlib import sha256

from psycopg.types.json import Jsonb

MIGRATION = """
CREATE TABLE IF NOT EXISTS shared_answers (
    key bytea PRIMARY KEY,
    answer jsonb NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS shared_answers_expiry ON shared_answers (expires_at);
"""
# Outcomes that rest on the server's reply alone, never on one workspace's own knowledge.
SERVER_SAID = frozenset({"smtp_accepted", "mailbox_not_found", "mailbox_disabled"})
KEPT = (
    "status", "sub_status", "confidence", "reasons", "free_provider", "role", "disposable",
    "mx_found", "provider_class", "gateway_type", "is_catch_all", "smtp_code", "enhanced_code",
    "verified_at", "verdict_version",
)  # fmt: skip


def key_of(salt: str, address: str) -> bytes:
    return hmac.new(salt.encode(), b"answer:" + address.encode(), sha256).digest()


def shareable(result: dict) -> bool:
    # A workspace's own bounce can turn a server's yes into "invalid"; that stays private.
    said = {"valid": 2, "invalid": 5}.get(result.get("status"))
    return (
        result.get("sub_status") in SERVER_SAID
        and (result.get("smtp_code") or 0) // 100 == said
        and not result.get("is_catch_all")
        and not result.get("from_cache")
    )


def read(connection, salt: str, addresses: list[str]) -> dict[str, dict]:
    keys = {key_of(salt, address): address for address in addresses}
    rows = connection.execute(
        "SELECT key, answer FROM shared_answers WHERE key = ANY(%s) AND expires_at > now()",
        (list(keys),),
    ).fetchall()
    found = {}
    for row in rows:
        address = keys[bytes(row["key"])]
        found[address] = {
            **row["answer"],
            "email": address,
            "normalized": address,
            "mail_domain": address.rsplit("@", 1)[1],
        }
    return found


def write(connection, salt: str, address: str, result: dict, expires_at) -> None:
    answer = {name: result[name] for name in KEPT if name in result}
    connection.execute(
        "INSERT INTO shared_answers (key, answer, expires_at) VALUES (%s, %s, %s)"
        " ON CONFLICT (key) DO UPDATE SET answer = EXCLUDED.answer,"
        " expires_at = EXCLUDED.expires_at",
        (key_of(salt, address), Jsonb(answer), expires_at),
    )


def erase(connection, salt: str, addresses: list[str]) -> None:
    connection.execute(
        "DELETE FROM shared_answers WHERE key = ANY(%s)",
        ([key_of(salt, address) for address in addresses],),
    )
