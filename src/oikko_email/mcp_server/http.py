"""Mount the MCP server on the API at /mcp, authenticated by Oikko API keys."""

import contextlib
import hashlib
import json
import os
import secrets

import anyio

from oikko_email.mcp_server.backends import CURRENT_TENANT, LocalBackend
from oikko_email.mcp_server.server import build_server
from oikko_email.saas.oauth_store import OAuthStore


class BearerTenant:
    """ASGI wrapper: resolve the bearer token (an API key or an OAuth access token) to a
    tenant, then run the MCP app. Without one, answer 401 with the address of the protected
    resource metadata (RFC 9728), which MCP clients follow to sign the user in."""

    def __init__(self, app, tenants: dict[str, str], oauth=None) -> None:
        self.app = app
        self.tenants = tenants
        self.oauth = OAuthStore(oauth) if oauth is not None else None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        value = headers.get(b"authorization", b"").decode("latin-1")
        token = value[7:] if value.lower().startswith("bearer ") else ""
        digest = hashlib.sha256(token.encode()).hexdigest()
        tenant = next(
            (name for key, name in self.tenants.items() if secrets.compare_digest(digest, key)),
            None,
        )
        base = _base(scope, headers)
        if token and tenant is None and self.oauth is not None:
            tenant = await anyio.to_thread.run_sync(self.oauth.tenant_for, token, f"{base}/mcp")
        if not token or tenant is None:
            challenge = (
                f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'
            )
            body = json.dumps({"detail": "Authentication required"}).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", challenge.encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        reset = CURRENT_TENANT.set(tenant)
        try:
            await self.app(scope, receive, send)
        finally:
            CURRENT_TENANT.reset(reset)


def _base(scope, headers: dict) -> str:
    configured = os.getenv("OIKKO_PUBLIC_URL", "").rstrip("/")
    if configured:
        return configured
    host = headers.get(b"host", b"localhost").decode("latin-1")
    return f"{scope.get('scheme', 'https')}://{host}"


def mount_mcp(app, services, tenants: dict[str, str], oauth=None) -> None:
    server = build_server(LocalBackend(services), http=True, mounted=True)
    inner = server.streamable_http_app()
    app.mount("/mcp", BearerTenant(inner, tenants, oauth))
    previous = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(application):
        async with server.session_manager.run():
            async with previous(application) as state:
                yield state

    app.router.lifespan_context = lifespan
