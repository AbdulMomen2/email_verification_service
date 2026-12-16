"""Email and password accounts with server-side sessions."""

import hashlib
import hmac
import secrets
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation

from oikko_email.jobs.store import JobStore

SESSION_DAYS = 14
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
MIN_PASSWORD = 10


class EmailTaken(Exception):
    """An account already uses this email."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, expected = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(digest.hex(), expected)


# Spend the same work for unknown accounts so timing does not reveal registered emails.
_DUMMY = hash_password(secrets.token_hex(8))


def session_digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


IDENTITY = """SELECT u.id AS user_id, u.email, u.name, w.id AS workspace_id, w.tenant,
    w.name AS workspace_name, w.sending_domain, m.role
    FROM app_sessions s JOIN app_users u ON u.id = s.user_id
    JOIN app_workspaces w ON w.id = s.workspace_id
    JOIN app_memberships m ON m.user_id = u.id AND m.workspace_id = w.id"""


class Accounts:
    def __init__(self, jobs: JobStore) -> None:
        self.jobs = jobs

    def signup(self, name: str, email: str, password: str, workspace: str) -> dict:
        user_id, workspace_id = uuid4(), uuid4()
        try:
            with self.jobs.connect() as connection:
                connection.execute(
                    "INSERT INTO app_users (id, email, name, password_hash) VALUES (%s,%s,%s,%s)",
                    (user_id, email.strip().lower(), name.strip(), hash_password(password)),
                )
                connection.execute(
                    "INSERT INTO app_workspaces (id, tenant, name) VALUES (%s, %s, %s)",
                    (workspace_id, f"ws-{workspace_id}", workspace.strip()),
                )
                connection.execute(
                    "INSERT INTO app_memberships (user_id, workspace_id) VALUES (%s, %s)",
                    (user_id, workspace_id),
                )
        except UniqueViolation:
            raise EmailTaken from None
        return {"user_id": user_id, "workspace_id": workspace_id}

    def authenticate(self, email: str, password: str) -> dict | None:
        with self.jobs.connect() as connection:
            row = connection.execute(
                """SELECT u.id AS user_id, u.password_hash, m.workspace_id FROM app_users u
                   JOIN app_memberships m ON m.user_id = u.id
                   WHERE u.email = %s ORDER BY m.workspace_id LIMIT 1""",
                (email.strip().lower(),),
            ).fetchone()
        if row is None:
            verify_password(password, _DUMMY)
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        return {"user_id": row["user_id"], "workspace_id": row["workspace_id"]}

    def start_session(self, user_id: UUID, workspace_id: UUID) -> str:
        raw = secrets.token_urlsafe(32)
        with self.jobs.connect() as connection:
            connection.execute("DELETE FROM app_sessions WHERE expires_at <= now()")
            connection.execute(
                """INSERT INTO app_sessions (digest, user_id, workspace_id, expires_at)
                   VALUES (%s, %s, %s, now() + make_interval(days => %s))""",
                (session_digest(raw), user_id, workspace_id, SESSION_DAYS),
            )
        return raw

    def identity(self, raw: str) -> dict | None:
        if not raw:
            return None
        with self.jobs.connect() as connection:
            return connection.execute(
                f"{IDENTITY} WHERE s.digest = %s AND s.expires_at > now()",
                (session_digest(raw),),
            ).fetchone()

    def end_session(self, raw: str) -> None:
        with self.jobs.connect() as connection:
            connection.execute("DELETE FROM app_sessions WHERE digest = %s", (session_digest(raw),))

    def update_profile(self, user_id: UUID, name: str) -> None:
        with self.jobs.connect() as connection:
            connection.execute("UPDATE app_users SET name = %s WHERE id = %s", (name, user_id))

    def change_password(self, user_id: UUID, current: str, new: str) -> bool:
        with self.jobs.connect() as connection:
            row = connection.execute(
                "SELECT password_hash FROM app_users WHERE id = %s FOR UPDATE", (user_id,)
            ).fetchone()
            if row is None or not verify_password(current, row["password_hash"]):
                return False
            connection.execute(
                "UPDATE app_users SET password_hash = %s WHERE id = %s",
                (hash_password(new), user_id),
            )
            connection.execute("DELETE FROM app_sessions WHERE user_id = %s", (user_id,))
            return True

    def update_workspace(self, workspace_id: UUID, name: str, sending_domain: str) -> None:
        with self.jobs.connect() as connection:
            connection.execute(
                "UPDATE app_workspaces SET name = %s, sending_domain = %s WHERE id = %s",
                (name, sending_domain or None, workspace_id),
            )
