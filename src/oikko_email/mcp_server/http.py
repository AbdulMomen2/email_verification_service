"""Mount the MCP server on the API at /mcp, authenticated by Oikko API keys."""

import contextlib
import hashlib
import json
import secrets

from oikko_email.mcp_server.backends import CURRENT_TENANT, LocalBackend
from oikko_email.mcp_server.server import build_server


class BearerTenant:
    """ASGI wrapper: resolve the bearer token to a tenant, then run the MCP app."""

    def __init__(self, app, tenants: dict[str, str]) -> None:
        self.app = app
        self.tenants = tenants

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
        if not token or tenant is None:
            body = json.dumps({"detail": "Authentication required"}).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b"Bearer"),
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


def mount_mcp(app, services, tenants: dict[str, str]) -> None:
    server = build_server(LocalBackend(services), http=True, mounted=True)
    inner = server.streamable_http_app()
    app.mount("/mcp", BearerTenant(inner, tenants))
    previous = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(application):
        async with server.session_manager.run():
            async with previous(application) as state:
                yield state

    app.router.lifespan_context = lifespan
