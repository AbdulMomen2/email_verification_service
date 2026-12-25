# ruff: noqa: E501  (inline HTML and CSS of the sign-in page)
"""OAuth 2.1 authorization server for the MCP endpoint, as MCP clients expect it.

- Protected resource metadata (RFC 9728) and authorization server metadata (RFC 8414).
- Dynamic client registration (RFC 7591): Claude, ChatGPT and others register themselves.
- Authorization code with PKCE S256 only; `iss` in the redirect (RFC 9207).
- The user signs in with their Oikko account and approves the client for their workspace.
"""

import hashlib
import hmac
import os
from html import escape
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from oikko_email.saas.auth import Accounts
from oikko_email.saas.oauth_store import OAuthError, OAuthStore

COOKIE = "oikko_app_session"
SCOPE = "mcp"
LOOPBACK = {"localhost", "127.0.0.1", "[::1]"}


def public_base(request: Request) -> str:
    configured = os.getenv("OIKKO_PUBLIC_URL", "").rstrip("/")
    if configured:
        return configured
    host = request.headers.get("host") or request.url.netloc
    return f"{request.url.scheme}://{host}"


def resource_of(base: str) -> str:
    return f"{base}/mcp"


def allowed_redirect(uri: str) -> bool:
    """HTTPS anywhere; plain HTTP only back to this computer (desktop and CLI clients)."""
    parts = urlsplit(uri)
    if parts.fragment or not parts.netloc:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK)


def create_oauth_router(jobs) -> APIRouter:
    router = APIRouter(tags=["OAuth for MCP"])
    store = OAuthStore(jobs)
    accounts = Accounts(jobs)

    def resource_metadata(request: Request) -> dict:
        base = public_base(request)
        return {
            "resource": resource_of(base),
            "authorization_servers": [base],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
            "resource_name": "Oikko email finder and verifier",
            "resource_documentation": f"{base}/llms.txt",
        }

    def server_metadata(request: Request) -> dict:
        base = public_base(request)
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "registration_endpoint": f"{base}/oauth/register",
            "revocation_endpoint": f"{base}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": [SCOPE],
            "authorization_response_iss_parameter_supported": True,
            "service_documentation": f"{base}/llms.txt",
        }

    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        router.add_api_route(path, resource_metadata, methods=["GET"])
    for path in (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/mcp",
        "/.well-known/openid-configuration",
    ):
        router.add_api_route(path, server_metadata, methods=["GET"])

    @router.post("/oauth/register", status_code=201)
    async def register(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            return _client_error("invalid_client_metadata", "The body must be JSON")
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > 10:
            return _client_error("invalid_redirect_uri", "Give one to ten redirect_uris")
        if not all(isinstance(u, str) and len(u) <= 2000 and allowed_redirect(u) for u in uris):
            return _client_error(
                "invalid_redirect_uri", "Redirect addresses must be HTTPS or loopback"
            )
        name = str(body.get("client_name") or "")[:200]
        client_id = await run_in_threadpool(store.register, name, uris)
        return {
            "client_id": client_id,
            "client_name": name,
            "redirect_uris": uris,
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": SCOPE,
        }

    async def checked(params: dict) -> tuple[dict, str]:
        """The registered client and its redirect address, or an error page (never a redirect
        to an address we cannot trust)."""
        client = await run_in_threadpool(store.client, params.get("client_id", ""))
        redirect = params.get("redirect_uri", "")
        if client is None:
            raise HTTPException(400, "Unknown client. Register it first.")
        if redirect not in client["redirect_uris"]:
            raise HTTPException(400, "This redirect address is not registered for the client.")
        return client, redirect

    def page(request: Request, body: str, redirect: str, status: int = 200) -> HTMLResponse:
        # The form posts here and is then redirected to the client: allow that one origin.
        target = urlsplit(redirect)
        origin = f"{target.scheme}://{target.netloc}"
        response = HTMLResponse(_layout(body), status_code=status)
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
            f"base-uri 'none'; frame-ancestors 'none'; form-action 'self' {origin}"
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    def back(redirect: str, values: dict, request: Request) -> RedirectResponse:
        values = {**values, "iss": public_base(request)}
        join = "&" if "?" in redirect else "?"
        return RedirectResponse(f"{redirect}{join}{urlencode(values)}", status_code=302)

    def ask(request: Request, params: dict, client: dict, redirect: str, user: dict | None,
            problem: str = "") -> HTMLResponse:  # fmt: skip
        hidden = "".join(
            f'<input type="hidden" name="{escape(k)}" value="{escape(v)}">'
            for k, v in params.items()
            if k in {"client_id", "redirect_uri", "state", "code_challenge",
                     "code_challenge_method", "scope", "resource", "response_type"}
        )  # fmt: skip
        name = escape(client["name"] or "An application")
        host = escape(urlsplit(redirect).netloc)
        note = f'<p class="err">{escape(problem)}</p>' if problem else ""
        if user is None:
            body = (
                f"<h1>Sign in to Oikko</h1><p><b>{name}</b> wants to use Oikko for you.</p>{note}"
                f'<form method="post" action="/oauth/authorize">{hidden}'
                '<input type="hidden" name="action" value="login">'
                '<label>Email<input name="email" type="email" autocomplete="email" required></label>'
                '<label>Password<input name="password" type="password" autocomplete="current-password" required></label>'
                '<button type="submit">Sign in</button></form>'
                '<p class="small">No account? Ask for access at verify.oikkoai.com.</p>'
            )
        else:
            token = _csrf(request.cookies.get(COOKIE, ""))
            body = (
                f"<h1>Allow {name}?</h1>{note}"
                f"<p>{name} will be able to find and verify emails in the workspace "
                f"<b>{escape(user['workspace_name'])}</b>, start list jobs and read their results, "
                "using this workspace's credits.</p>"
                f'<p class="small">Signed in as {escape(user["email"])}. After you allow it, you go back to {host}.</p>'
                f'<form method="post" action="/oauth/authorize">{hidden}'
                f'<input type="hidden" name="csrf" value="{token}">'
                '<button type="submit" name="action" value="allow">Allow</button>'
                '<button type="submit" name="action" value="deny" class="ghost">Cancel</button></form>'
            )
        return page(request, body, redirect)

    @router.get("/oauth/authorize")
    async def authorize(request: Request):
        params = dict(request.query_params)
        client, redirect = await checked(params)
        if params.get("response_type") != "code":
            return back(
                redirect,
                {"error": "unsupported_response_type", "state": params.get("state", "")},
                request,
            )
        if not params.get("code_challenge") or params.get("code_challenge_method") != "S256":
            return back(redirect, {"error": "invalid_request", "error_description": "PKCE S256 is required",
                                   "state": params.get("state", "")}, request)  # fmt: skip
        user = await run_in_threadpool(accounts.identity, request.cookies.get(COOKIE, ""))
        return ask(request, params, client, redirect, user)

    @router.post("/oauth/authorize")
    async def decide(request: Request):
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        client, redirect = await checked(form)
        state = form.get("state", "")
        if form.get("action") == "login":
            found = await run_in_threadpool(
                accounts.authenticate, form.get("email", ""), form.get("password", "")
            )
            if found is None:
                return ask(request, form, client, redirect, None, "Email or password is incorrect.")
            raw = await run_in_threadpool(
                accounts.start_session, found["user_id"], found["workspace_id"]
            )
            user = await run_in_threadpool(accounts.identity, raw)
            request.cookies[COOKIE] = raw
            response = ask(request, form, client, redirect, user)
            response.set_cookie(COOKIE, raw, max_age=14 * 86400, httponly=True, samesite="lax",
                                secure=request.url.scheme == "https", path="/")  # fmt: skip
            return response
        session = request.cookies.get(COOKIE, "")
        user = await run_in_threadpool(accounts.identity, session)
        if user is None:
            return ask(request, form, client, redirect, None, "Your session ended. Sign in again.")
        if not hmac.compare_digest(form.get("csrf", ""), _csrf(session)):
            return ask(request, form, client, redirect, user, "The form expired. Try again.")
        if form.get("action") != "allow":
            return back(redirect, {"error": "access_denied", "state": state}, request)
        resource = (form.get("resource") or resource_of(public_base(request))).rstrip("/")
        if resource != resource_of(public_base(request)):
            return back(redirect, {"error": "invalid_target", "state": state}, request)
        code = await run_in_threadpool(
            lambda: store.issue_code(
                client_id=client["client_id"], tenant=user["tenant"], user_id=user["user_id"],
                redirect_uri=redirect, challenge=form["code_challenge"], scope=SCOPE,
                resource=resource,
            )
        )  # fmt: skip
        return back(redirect, {"code": code, "state": state}, request)

    @router.post("/oauth/token")
    async def token(request: Request):
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        try:
            if form.get("grant_type") == "authorization_code":
                result = await run_in_threadpool(
                    lambda: store.redeem_code(
                        form.get("code", ""), client_id=form.get("client_id", ""),
                        redirect_uri=form.get("redirect_uri", ""),
                        verifier=form.get("code_verifier", ""),
                    )
                )  # fmt: skip
            elif form.get("grant_type") == "refresh_token":
                result = await run_in_threadpool(
                    lambda: store.refresh(
                        form.get("refresh_token", ""), client_id=form.get("client_id", "")
                    )
                )
            else:
                raise OAuthError("unsupported_grant_type")
        except OAuthError as error:
            return JSONResponse(
                {"error": error.error, "error_description": error.description},
                status_code=400, headers={"Cache-Control": "no-store"},
            )  # fmt: skip
        return JSONResponse(result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @router.post("/oauth/revoke")
    async def revoke(request: Request):
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        await run_in_threadpool(store.revoke, form.get("token", ""))
        return JSONResponse({}, headers={"Cache-Control": "no-store"})

    return router


def _csrf(session: str) -> str:
    return hashlib.sha256(f"oauth-consent:{session}".encode()).hexdigest()[:32]


def _client_error(error: str, description: str) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=400)


def _layout(body: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Oikko · Connect</title><style>
body{{margin:0;font:15px/1.5 system-ui,sans-serif;background:#f6f5fb;color:#18181b}}
main{{max-width:420px;margin:12vh auto;background:#fff;border:1px solid #e4e4e7;border-radius:14px;padding:28px}}
h1{{font-size:20px;margin:0 0 12px}}label{{display:block;margin:12px 0 0;font-size:13px;font-weight:600}}
input{{display:block;width:100%;box-sizing:border-box;margin-top:6px;padding:9px 11px;border:1px solid #d4d4d8;border-radius:8px;font:inherit}}
button{{margin-top:18px;margin-right:8px;padding:9px 16px;border:0;border-radius:8px;background:#6a35e6;color:#fff;font:inherit;font-weight:600;cursor:pointer}}
button.ghost{{background:#f4f4f5;color:#18181b}}.small{{font-size:13px;color:#71717a}}.err{{color:#be123c}}
.logo{{display:flex;gap:8px;align-items:center;font-weight:700;margin-bottom:18px}}
.logo span{{width:26px;height:26px;border-radius:7px;background:#6a35e6;display:inline-block}}
</style></head><body><main><div class="logo"><span></span>Oikko</div>{body}</main></body></html>"""
