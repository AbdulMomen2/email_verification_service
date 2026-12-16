"""Named local credentials and revocable browser sessions."""

from hashlib import sha256
from uuid import UUID, uuid4

from oikko_email.jobs.store import JobStore

SESSION_SECONDS = 30 * 86_400
BOOTSTRAP_SECONDS = 600
RECOVERY_REQUEST_SECONDS = 900
APPROVED_RECOVERY_SECONDS = 3600
MAX_NAMED_TOKENS = 32

MIGRATION = """
ALTER TABLE verification_local_workspace ALTER COLUMN token_digest DROP NOT NULL;
CREATE TABLE IF NOT EXISTS verification_named_tokens (
    id uuid PRIMARY KEY,
    tenant text NOT NULL REFERENCES verification_local_workspace(tenant) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 64),
    token_digest text NOT NULL UNIQUE CHECK (token_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS named_token_workspace_name
    ON verification_named_tokens (tenant, lower(name));
CREATE TABLE IF NOT EXISTS verification_browser_sessions (
    session_digest text PRIMARY KEY CHECK (session_digest ~ '^[0-9a-f]{64}$'),
    tenant text NOT NULL REFERENCES verification_local_workspace(tenant) ON DELETE CASCADE,
    token_id uuid REFERENCES verification_named_tokens(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS browser_session_expiry ON verification_browser_sessions (expires_at);
CREATE INDEX IF NOT EXISTS browser_session_token ON verification_browser_sessions (token_id);
CREATE TABLE IF NOT EXISTS verification_bootstrap_sessions (
    session_digest text PRIMARY KEY,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS verification_workspace_recovery (
    id uuid PRIMARY KEY,
    tenant text NOT NULL REFERENCES verification_local_workspace(tenant) ON DELETE CASCADE,
    session_digest text NOT NULL UNIQUE CHECK (session_digest ~ '^[0-9a-f]{64}$'),
    approved boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL
);
"""


class WorkspaceExists(Exception):
    pass


class WorkspaceTokenConflict(Exception):
    pass


class BootstrapExpired(Exception):
    pass


def credential_digest(secret: str) -> str:
    return sha256(secret.encode()).hexdigest()


class WorkspaceAccess:
    def __init__(self, jobs: JobStore) -> None:
        self.jobs = jobs

    def token_identity(self, raw: str) -> dict | None:
        if not raw or len(raw) > 512:
            return None
        digest = credential_digest(raw)
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT tenant, id AS token_id, name
                   FROM verification_named_tokens WHERE token_digest = %s
                   UNION ALL
                   SELECT tenant, NULL::uuid, 'Existing workspace token'
                   FROM verification_local_workspace WHERE token_digest = %s
                   LIMIT 1""",
                (digest, digest),
            ).fetchone()

    def session_identity(self, raw: str) -> dict | None:
        if not raw or len(raw) > 80:
            return None
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT session.tenant, session.token_id,
                          coalesce(token.name, 'Existing workspace token') AS name
                   FROM verification_browser_sessions session
                   LEFT JOIN verification_named_tokens token ON token.id = session.token_id
                   WHERE session.session_digest = %s AND session.expires_at > now()""",
                (credential_digest(raw),),
            ).fetchone()

    @staticmethod
    def _insert_token(connection, tenant: str, name: str, digest: str) -> dict:
        return connection.execute(
            """INSERT INTO verification_named_tokens (id, tenant, name, token_digest)
               VALUES (%s, %s, %s, %s) RETURNING id, name, created_at""",
            (uuid4(), tenant, name, digest),
        ).fetchone()

    @staticmethod
    def _insert_session(connection, tenant: str, token_id: UUID | None, session: str) -> None:
        connection.execute("DELETE FROM verification_browser_sessions WHERE expires_at <= now()")
        connection.execute(
            """INSERT INTO verification_browser_sessions
               (session_digest, tenant, token_id, expires_at)
               VALUES (%s, %s, %s, now() + make_interval(secs => %s))""",
            (credential_digest(session), tenant, token_id, SESSION_SECONDS),
        )

    def bootstrap(self, name: str, digest: str, session: str) -> dict:
        tenant = f"local-{uuid4()}"
        with self.jobs.connect() as connection:
            pending = connection.execute(
                """DELETE FROM verification_bootstrap_sessions
                   WHERE session_digest = %s AND expires_at > now()""",
                (credential_digest(session),),
            ).rowcount
            if not pending:
                raise BootstrapExpired
            created = connection.execute(
                """INSERT INTO verification_local_workspace (singleton, tenant, token_digest)
                   VALUES (true, %s, NULL) ON CONFLICT (singleton) DO NOTHING RETURNING tenant""",
                (tenant,),
            ).fetchone()
            if created is None:
                raise WorkspaceExists
            token = self._insert_token(connection, tenant, name, digest)
            self._insert_session(connection, tenant, token["id"], session)
            return token

    def prepare(self, session: str) -> None:
        with self.jobs.connect() as connection:
            connection.execute(
                "DELETE FROM verification_bootstrap_sessions WHERE expires_at <= now()"
            )
            connection.execute(
                """INSERT INTO verification_bootstrap_sessions (session_digest, expires_at)
                   VALUES (%s, now() + make_interval(secs => %s))""",
                (credential_digest(session), BOOTSTRAP_SECONDS),
            )

    def create_token(self, tenant: str, name: str, digest: str) -> dict:
        with self.jobs.connect() as connection:
            connection.execute(
                "SELECT tenant FROM verification_local_workspace WHERE tenant = %s FOR UPDATE",
                (tenant,),
            )
            return self._create_named_token(connection, tenant, name, digest)

    def _create_named_token(self, connection, tenant: str, name: str, digest: str) -> dict:
        limits = connection.execute(
            """SELECT count(*) AS active, bool_or(lower(name) = lower(%s)) AS name_taken
               FROM verification_named_tokens WHERE tenant = %s""",
            (name, tenant),
        ).fetchone()
        if limits["name_taken"]:
            raise WorkspaceTokenConflict("A token already uses that name")
        if limits["active"] >= MAX_NAMED_TOKENS:
            raise WorkspaceTokenConflict("This workspace has reached its named token limit")
        return self._insert_token(connection, tenant, name, digest)

    def request_recovery(self, session: str, previous: str) -> dict | None:
        with self.jobs.connect() as connection:
            connection.execute(
                """DELETE FROM verification_workspace_recovery
                   WHERE expires_at <= now() OR session_digest = %s""",
                (credential_digest(previous),),
            )
            return connection.execute(
                """INSERT INTO verification_workspace_recovery
                   (id, tenant, session_digest, expires_at)
                   SELECT %s, tenant, %s, now() + make_interval(secs => %s)
                   FROM verification_local_workspace WHERE singleton
                   RETURNING id, approved, expires_at""",
                (uuid4(), credential_digest(session), RECOVERY_REQUEST_SECONDS),
            ).fetchone()

    def read_recovery(self, session: str) -> dict | None:
        if not session or len(session) > 80:
            return None
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT id, approved, expires_at FROM verification_workspace_recovery
                   WHERE session_digest = %s AND expires_at > now()""",
                (credential_digest(session),),
            ).fetchone()

    def approve_recovery(self, request_id: UUID) -> bool:
        with self.jobs.connect() as connection:
            return (
                connection.execute(
                    """UPDATE verification_workspace_recovery SET approved = true,
                       expires_at = now() + make_interval(secs => %s)
                       WHERE id = %s AND NOT approved AND expires_at > now()""",
                    (APPROVED_RECOVERY_SECONDS, request_id),
                ).rowcount
                == 1
            )

    def recover(self, session: str, name: str, digest: str) -> dict | None:
        if not session or len(session) > 80:
            return None
        with self.jobs.connect() as connection:
            workspace = connection.execute(
                "SELECT tenant FROM verification_local_workspace WHERE singleton FOR UPDATE"
            ).fetchone()
            if workspace is None:
                return None
            tenant = workspace["tenant"]
            claimed = connection.execute(
                """DELETE FROM verification_workspace_recovery WHERE tenant = %s
                   AND session_digest = %s AND approved AND expires_at > now()""",
                (tenant, credential_digest(session)),
            ).rowcount
            if not claimed:
                return None
            token = self._create_named_token(connection, tenant, name, digest)
            self._insert_session(connection, tenant, token["id"], session)
            return token

    def list_tokens(self, tenant: str) -> list[dict]:
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT id, name, created_at FROM verification_named_tokens
                   WHERE tenant = %s ORDER BY created_at DESC, id""",
                (tenant,),
            ).fetchall()

    def revoke(self, tenant: str, token_id: UUID) -> bool:
        with self.jobs.connect() as connection:
            connection.execute(
                "SELECT tenant FROM verification_local_workspace WHERE tenant = %s FOR UPDATE",
                (tenant,),
            )
            count = connection.execute(
                """SELECT count(*) AS active FROM verification_named_tokens WHERE tenant = %s""",
                (tenant,),
            ).fetchone()["active"]
            legacy = connection.execute(
                "SELECT token_digest FROM verification_local_workspace WHERE tenant = %s",
                (tenant,),
            ).fetchone()
            if count <= 1 and not (legacy and legacy["token_digest"]):
                raise WorkspaceTokenConflict(
                    "Create a replacement token before revoking the last token"
                )
            return (
                connection.execute(
                    "DELETE FROM verification_named_tokens WHERE tenant = %s AND id = %s",
                    (tenant, token_id),
                ).rowcount
                == 1
            )

    def start_session(self, identity: dict, session: str, previous: str) -> None:
        with self.jobs.connect() as connection:
            self._delete_session(connection, previous)
            self._insert_session(connection, identity["tenant"], identity["token_id"], session)

    def use_named_token(
        self, tenant: str, token_id: UUID, session: str, previous: str
    ) -> dict | None:
        with self.jobs.connect() as connection:
            token = connection.execute(
                "SELECT name FROM verification_named_tokens WHERE id = %s AND tenant = %s",
                (token_id, tenant),
            ).fetchone()
            if token is not None:
                self._delete_session(connection, previous)
                self._insert_session(connection, tenant, token_id, session)
            return token

    @staticmethod
    def _delete_session(connection, raw: str) -> None:
        if raw and len(raw) <= 80:
            connection.execute(
                "DELETE FROM verification_browser_sessions WHERE session_digest = %s",
                (credential_digest(raw),),
            )

    def end_session(self, raw: str) -> None:
        with self.jobs.connect() as connection:
            self._delete_session(connection, raw)
