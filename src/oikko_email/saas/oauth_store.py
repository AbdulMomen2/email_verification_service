"""OAuth 2.1 for the MCP server: registered clients, one-time codes and tokens.

Connectors such as Claude and ChatGPT register themselves (RFC 7591), send the user here to
sign in and approve, and get short-lived access tokens with a refresh token. Codes and
tokens are stored only as SHA-256 digests; a token is bound to one workspace and to the MCP
resource it was issued for.
"""

import base64
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta

MIGRATION = """
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id text PRIMARY KEY,
    name text NOT NULL DEFAULT '',
    redirect_uris jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS oauth_codes (
    digest text PRIMARY KEY,
    client_id text NOT NULL,
    tenant text NOT NULL,
    user_id uuid NOT NULL,
    redirect_uri text NOT NULL,
    challenge text NOT NULL,
    scope text NOT NULL,
    resource text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    digest text PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('access', 'refresh')),
    client_id text NOT NULL,
    tenant text NOT NULL,
    user_id uuid NOT NULL,
    scope text NOT NULL,
    resource text NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS oauth_tokens_expiry ON oauth_tokens (expires_at);
"""

CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def s256(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )


class OAuthError(Exception):
    def __init__(self, error: str, description: str = "") -> None:
        super().__init__(description or error)
        self.error = error
        self.description = description


class OAuthStore:
    def __init__(self, store) -> None:
        self.store = store

    # ----- clients (RFC 7591) ---------------------------------------------------------------

    def register(self, name: str, redirect_uris: list[str]) -> str:
        client_id = "oikko-" + secrets.token_urlsafe(18)
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO oauth_clients (client_id, name, redirect_uris) VALUES (%s, %s, %s)",
                (client_id, name[:200], json.dumps(redirect_uris)),
            )
        return client_id

    def client(self, client_id: str) -> dict | None:
        with self.store.connect() as connection:
            return connection.execute(
                "SELECT client_id, name, redirect_uris FROM oauth_clients WHERE client_id = %s",
                (client_id,),
            ).fetchone()

    # ----- codes ----------------------------------------------------------------------------

    def issue_code(self, *, client_id, tenant, user_id, redirect_uri, challenge, scope, resource):
        code = secrets.token_urlsafe(32)
        with self.store.connect() as connection:
            connection.execute("DELETE FROM oauth_codes WHERE expires_at <= now()")
            connection.execute(
                "INSERT INTO oauth_codes VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (digest(code), client_id, tenant, user_id, redirect_uri, challenge, scope,
                 resource, datetime.now(UTC) + CODE_TTL),
            )  # fmt: skip
        return code

    def redeem_code(self, code: str, *, client_id: str, redirect_uri: str, verifier: str) -> dict:
        """One use only; the PKCE verifier, client and redirect must match."""
        with self.store.connect() as connection:
            row = connection.execute(
                "DELETE FROM oauth_codes WHERE digest = %s RETURNING *", (digest(code),)
            ).fetchone()
        if row is None or row["expires_at"] <= datetime.now(UTC):
            raise OAuthError("invalid_grant", "The code is unknown, used or expired")
        if row["client_id"] != client_id or row["redirect_uri"] != redirect_uri:
            raise OAuthError("invalid_grant", "The code was issued to another client or address")
        if not verifier or not secrets.compare_digest(s256(verifier), row["challenge"]):
            raise OAuthError("invalid_grant", "The PKCE code verifier does not match")
        return self._tokens(row)

    # ----- tokens ---------------------------------------------------------------------------

    def _tokens(self, grant: dict) -> dict:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        with self.store.connect() as connection:
            connection.execute("DELETE FROM oauth_tokens WHERE expires_at <= now()")
            for kind, value, ttl in (
                ("access", access, ACCESS_TTL),
                ("refresh", refresh, REFRESH_TTL),
            ):
                connection.execute(
                    "INSERT INTO oauth_tokens (digest, kind, client_id, tenant, user_id, scope,"
                    " resource, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (digest(value), kind, grant["client_id"], grant["tenant"], grant["user_id"],
                     grant["scope"], grant["resource"], now + ttl),
                )  # fmt: skip
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": int(ACCESS_TTL.total_seconds()),
            "refresh_token": refresh,
            "scope": grant["scope"],
        }

    def refresh(self, token: str, *, client_id: str) -> dict:
        """Rotate: the old refresh token is spent, a new pair is issued."""
        with self.store.connect() as connection:
            row = connection.execute(
                "DELETE FROM oauth_tokens WHERE digest = %s AND kind = 'refresh' RETURNING *",
                (digest(token),),
            ).fetchone()
        if row is None or row["expires_at"] <= datetime.now(UTC):
            raise OAuthError("invalid_grant", "The refresh token is unknown, used or expired")
        if row["client_id"] != client_id:
            raise OAuthError("invalid_grant", "The refresh token belongs to another client")
        return self._tokens(row)

    def tenant_for(self, token: str, resource: str) -> str | None:
        """The workspace of a valid access token issued for this resource."""
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT tenant, resource FROM oauth_tokens WHERE digest = %s AND kind = 'access'"
                " AND expires_at > now()",
                (digest(token),),
            ).fetchone()
        if row is None or row["resource"].rstrip("/") != resource.rstrip("/"):
            return None
        return row["tenant"]

    def revoke(self, token: str) -> None:
        with self.store.connect() as connection:
            connection.execute("DELETE FROM oauth_tokens WHERE digest = %s", (digest(token),))
