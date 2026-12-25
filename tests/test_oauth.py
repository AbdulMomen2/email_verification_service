"""OAuth 2.1 for the MCP server, the way Claude and ChatGPT connect: discover, register,
sign in and approve, exchange the code with PKCE, call MCP, refresh."""

import base64
import hashlib
import json
import os
import re
import secrets
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.oauth import allowed_redirect
from oikko_email.pipeline.services import Services
from oikko_email.verification.smtp_fixture import running_fixture

WEB = {"X-Oikko-Client": "web"}
MCP = {"Accept": "application/json, text/event-stream"}
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
VERIFY = {
    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
    "params": {"name": "verify_email", "arguments": {"email": "known@fixture.example.org"}},
}  # fmt: skip


@pytest.fixture
def anyio_backend():
    return "asyncio"


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    return verifier, challenge.decode()


def form(page: str) -> dict:
    return dict(re.findall(r'name="([^"]+)" value="([^"]*)"', page))


def test_redirect_addresses():
    assert allowed_redirect(CALLBACK)
    assert allowed_redirect("https://chatgpt.com/connector_platform_oauth_redirect")
    assert allowed_redirect("http://localhost:33418/callback")
    assert not allowed_redirect("http://evil.example/callback")
    assert not allowed_redirect("javascript:alert(1)")
    assert not allowed_redirect("https://claude.ai/cb#frag")


@pytest.mark.anyio
async def test_a_connector_signs_in_and_calls_mcp(monkeypatch):
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    from oikko_email.api.app import create_app
    from oikko_email.jobs.store import JobStore

    monkeypatch.delenv("OIKKO_SIGNUP_ALLOW", raising=False)
    monkeypatch.delenv("OIKKO_PUBLIC_URL", raising=False)
    store = JobStore(dsn)
    store.migrate()
    tag = uuid.uuid4().hex[:8]
    email, password = f"op.{tag}@client.example", "long-enough-pw"
    with running_fixture() as smtp:
        app = create_app(jobs=store, services=Services(store, fixture=smtp, web=False))
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. MCP says where to sign in.
                denied = await client.post("/mcp/", json=VERIFY, headers=MCP)
                assert denied.status_code == 401
                challenge_header = denied.headers["www-authenticate"]
                assert (
                    'resource_metadata="http://test/.well-known/oauth-protected-resource/mcp"'
                    in challenge_header
                )
                resource = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()
                assert resource["resource"] == "http://test/mcp"
                meta = (await client.get("/.well-known/oauth-authorization-server")).json()
                assert meta["code_challenge_methods_supported"] == ["S256"]
                assert meta["authorization_response_iss_parameter_supported"] is True

                # 2. The connector registers itself.
                bad = await client.post(
                    "/oauth/register", json={"redirect_uris": ["http://evil.example/cb"]}
                )
                assert bad.status_code == 400
                registered = await client.post(
                    "/oauth/register", json={"client_name": "Claude", "redirect_uris": [CALLBACK]}
                )
                assert registered.status_code == 201
                client_id = registered.json()["client_id"]

                # 3. The user signs in and approves.
                verifier, challenge = pkce()
                query = {
                    "response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK,
                    "code_challenge": challenge, "code_challenge_method": "S256",
                    "state": "st4te", "scope": "mcp", "resource": "http://test/mcp",
                }  # fmt: skip
                no_pkce = await client.get(
                    "/oauth/authorize", params={**query, "code_challenge": ""}
                )
                assert (
                    no_pkce.status_code == 302
                    and "error=invalid_request" in no_pkce.headers["location"]
                )
                unknown = await client.get(
                    "/oauth/authorize", params={**query, "redirect_uri": "https://x.example/cb"}
                )
                assert unknown.status_code == 400
                account = {"name": "Op", "email": email, "password": password, "workspace": tag}
                await client.post("/api/app/auth/signup", headers=WEB, json=account)
                client.cookies.clear()  # a connector opens a fresh browser: sign in on the page
                login_page = await client.get("/oauth/authorize", params=query)
                assert "Sign in to Oikko" in login_page.text
                assert (
                    "form-action 'self' https://claude.ai"
                    in login_page.headers["content-security-policy"]
                )
                wrong = await client.post(
                    "/oauth/authorize",
                    data={**form(login_page.text), "email": email, "password": "nope"},
                )
                assert "incorrect" in wrong.text
                consent = await client.post(
                    "/oauth/authorize",
                    data={**form(login_page.text), "email": email, "password": password},
                )
                assert "Allow Claude?" in consent.text
                fields = form(consent.text)
                forged = await client.post(
                    "/oauth/authorize", data={**fields, "csrf": "x", "action": "allow"}
                )
                assert "expired" in forged.text
                approved = await client.post("/oauth/authorize", data={**fields, "action": "allow"})
                assert approved.status_code == 302
                back = urlsplit(approved.headers["location"])
                answer = {k: v[0] for k, v in parse_qs(back.query).items()}
                assert back.geturl().startswith(CALLBACK)
                assert answer["state"] == "st4te" and answer["iss"] == "http://test"

                # 4. Code for tokens, with PKCE; a code works once.
                exchange = {"grant_type": "authorization_code", "code": answer["code"],
                            "redirect_uri": CALLBACK, "client_id": client_id}  # fmt: skip
                wrong_verifier = await client.post(
                    "/oauth/token", data={**exchange, "code_verifier": "x" * 50}
                )
                assert wrong_verifier.status_code == 400
                # The failed attempt spent the code: start again.
                again = await client.post("/oauth/authorize", data={**fields, "action": "allow"})
                code = parse_qs(urlsplit(again.headers["location"]).query)["code"][0]
                tokens = await client.post(
                    "/oauth/token", data={**exchange, "code": code, "code_verifier": verifier}
                )
                assert tokens.status_code == 200, tokens.text
                pair = tokens.json()
                assert pair["token_type"] == "Bearer" and pair["expires_in"] == 3600
                reused = await client.post(
                    "/oauth/token", data={**exchange, "code": code, "code_verifier": verifier}
                )
                assert reused.status_code == 400

                # 5. MCP works with the access token, for this workspace.
                bearer = {**MCP, "Authorization": f"Bearer {pair['access_token']}"}
                called = await client.post("/mcp/", json=VERIFY, headers=bearer)
                assert called.status_code == 200, called.text
                text = called.json()["result"]["content"][0]["text"]
                assert json.loads(text)["status"] == "valid"

                # 6. Refresh rotates the pair; the old refresh token is spent.
                refreshed = await client.post("/oauth/token", data={
                    "grant_type": "refresh_token", "refresh_token": pair["refresh_token"],
                    "client_id": client_id})  # fmt: skip
                assert refreshed.status_code == 200
                spent = await client.post("/oauth/token", data={
                    "grant_type": "refresh_token", "refresh_token": pair["refresh_token"],
                    "client_id": client_id})  # fmt: skip
                assert spent.status_code == 400
                new_bearer = {**MCP, "Authorization": f"Bearer {refreshed.json()['access_token']}"}
                assert (
                    await client.post("/mcp/", json=VERIFY, headers=new_bearer)
                ).status_code == 200

                # 7. A revoked token no longer works.
                await client.post("/oauth/revoke", data={"token": refreshed.json()["access_token"]})
                assert (
                    await client.post("/mcp/", json=VERIFY, headers=new_bearer)
                ).status_code == 401
