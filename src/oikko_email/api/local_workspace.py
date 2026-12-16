"""Browser setup, login and named API tokens for a private loopback workspace."""

import json
import re
import secrets
from ipaddress import ip_address
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from oikko_email.api.request_body import read_bounded_body
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.workspace_access import (
    SESSION_SECONDS,
    BootstrapExpired,
    WorkspaceAccess,
    WorkspaceExists,
    WorkspaceTokenConflict,
    credential_digest,
)

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto")
SESSION_COOKIE = "oikko_workspace_browser"
COOKIE_PATH = "/api/v1"


def is_direct_loopback(request: Request) -> bool:
    if (
        not request.client
        or request.url.hostname not in LOOPBACK_HOSTS
        or any(header in request.headers for header in PROXY_HEADERS)
    ):
        return False
    try:
        return ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def same_origin(request: Request) -> bool:
    return request.headers.get("origin") == f"{request.url.scheme}://{request.url.netloc}"


def require_local(request: Request) -> None:
    if not is_direct_loopback(request):
        raise HTTPException(404, "Local workspace setup is unavailable")


def require_local_write(request: Request) -> None:
    require_local(request)
    if not same_origin(request):
        raise HTTPException(
            403, "Open the dashboard directly on localhost to manage this workspace"
        )


def can_read_session(request: Request) -> bool:
    # Browsers on a different origin must not use ambient credentials.
    return is_direct_loopback(request) and request.headers.get("sec-fetch-site") in (
        None,
        "same-origin",
        "none",
    )


def cookie_value(request: Request) -> str:
    return request.cookies.get(SESSION_COOKIE, "")


def remember_browser(request: Request, response: Response, session: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        session,
        max_age=SESSION_SECONDS,
        path=COOKIE_PATH,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )


def token_auth_error() -> HTTPException:
    return HTTPException(401, "Enter a valid workspace token", {"WWW-Authenticate": "Bearer"})


async def read_object(request: Request) -> dict:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415, "Expected JSON")
    try:
        payload = json.loads(await read_bounded_body(request, 512))
    except (ValueError, UnicodeError):
        raise HTTPException(422, "Expected a JSON object") from None
    if not isinstance(payload, dict):
        raise HTTPException(422, "Expected a JSON object")
    return payload


async def read_name(request: Request) -> str:
    raw = (await read_object(request)).get("name")
    name = raw.strip() if isinstance(raw, str) else ""
    if not (1 <= len(name) <= 64) or any(not char.isprintable() for char in name):
        raise HTTPException(422, "Enter a token name of 1 to 64 printable characters")
    return name


def create_local_workspace_router(store: JobStore, reserved_digests: frozenset[str]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/local-workspace", include_in_schema=False)
    access = WorkspaceAccess(store)

    def new_secret() -> tuple[str, str]:
        while True:
            raw = secrets.token_urlsafe(32)
            digest = credential_digest(raw)
            if digest not in reserved_digests:
                return raw, digest

    async def authenticated(request: Request) -> dict:
        require_local(request)
        if request.headers.get("authorization"):
            prefix, _, token = request.headers["authorization"].partition(" ")
            if prefix.lower() != "bearer":
                raise token_auth_error()
            identity = await run_in_threadpool(access.token_identity, token)
        else:
            identity = await browser_identity(request)
        if identity is None:
            raise token_auth_error()
        return identity

    async def browser_identity(request: Request) -> dict | None:
        if not can_read_session(request):
            return None
        return await run_in_threadpool(access.session_identity, cookie_value(request))

    @router.get("")
    def status(request: Request) -> dict:
        require_local(request)
        return {"can_generate": not store.local_workspace_exists()}

    @router.post("", status_code=204)
    async def register(request: Request) -> Response:
        # Compatibility with the original local setup workflow.
        if not is_direct_loopback(request) or not same_origin(request):
            raise HTTPException(
                403, "Open the dashboard directly on localhost to set up a workspace"
            )
        digest = (await read_object(request)).get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise HTTPException(422, "Expected a SHA-256 token digest")
        if digest in reserved_digests:
            raise HTTPException(422, "Generate a different workspace token")
        if not await run_in_threadpool(store.register_local_workspace, digest):
            raise HTTPException(
                409, "This database already has a local workspace. Enter its token."
            )
        return Response(status_code=204)

    @router.post("/prepare", status_code=204)
    async def prepare(request: Request) -> Response:
        require_local_write(request)
        if await run_in_threadpool(store.local_workspace_exists):
            raise HTTPException(409, "A workspace already exists. Connect with its token.")
        raw_session = secrets.token_urlsafe(32)
        await run_in_threadpool(access.prepare, raw_session)
        response = Response(status_code=204)
        remember_browser(request, response, raw_session)
        return response

    @router.post("/create", status_code=201)
    async def create_workspace(request: Request) -> dict:
        require_local_write(request)
        name = await read_name(request)
        token, digest = new_secret()
        try:
            created = await run_in_threadpool(access.bootstrap, name, digest, cookie_value(request))
        except WorkspaceExists:
            raise HTTPException(
                409, "A workspace already exists. Connect with its token."
            ) from None
        except BootstrapExpired:
            raise HTTPException(409, "Setup expired. Create the workspace again.") from None
        return {**created, "token": token}

    @router.get("/recovery")
    async def recovery_status(request: Request) -> dict | None:
        require_local(request)
        if not can_read_session(request):
            return None
        return await run_in_threadpool(access.read_recovery, cookie_value(request))

    @router.post("/recovery/request", status_code=201)
    async def request_recovery(request: Request, response: Response) -> dict:
        require_local_write(request)
        if await browser_identity(request) is not None:
            raise HTTPException(409, "This browser is already connected to the workspace")
        raw_session = secrets.token_urlsafe(32)
        recovery = await run_in_threadpool(
            access.request_recovery, raw_session, cookie_value(request)
        )
        if recovery is None:
            raise HTTPException(409, "Create a workspace and its first token to get started")
        remember_browser(request, response, raw_session)
        return recovery

    @router.post("/recovery", status_code=201)
    async def finish_recovery(request: Request) -> dict:
        require_local_write(request)
        name = await read_name(request)
        token, digest = new_secret()
        try:
            created = await run_in_threadpool(access.recover, cookie_value(request), name, digest)
        except WorkspaceTokenConflict as error:
            raise HTTPException(409, str(error)) from None
        if created is None:
            raise HTTPException(403, "Start a recovery request in this browser and get it approved")
        return {**created, "token": token}

    @router.get("/session")
    async def read_session(request: Request) -> dict:
        require_local(request)
        identity = await browser_identity(request)
        return {
            "authenticated": identity is not None,
            "token_name": identity["name"] if identity else None,
        }

    @router.post("/session")
    async def login(request: Request, response: Response) -> dict:
        require_local_write(request)
        if not request.headers.get("authorization"):
            raise token_auth_error()
        identity = await authenticated(request)
        raw_session = secrets.token_urlsafe(32)
        await run_in_threadpool(access.start_session, identity, raw_session, cookie_value(request))
        remember_browser(request, response, raw_session)
        return {"authenticated": True, "token_name": identity["name"]}

    @router.delete("/session", status_code=204)
    async def logout(request: Request) -> Response:
        require_local_write(request)
        await run_in_threadpool(access.end_session, cookie_value(request))
        response = Response(status_code=204)
        response.delete_cookie(
            SESSION_COOKIE,
            path=COOKIE_PATH,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    @router.get("/tokens")
    async def list_tokens(request: Request) -> dict:
        identity = await authenticated(request)
        tokens = await run_in_threadpool(access.list_tokens, identity["tenant"])
        return {
            "tokens": tokens,
            "active_id": identity["token_id"],
            "active_name": identity["name"],
        }

    @router.post("/tokens", status_code=201)
    async def create_token(request: Request) -> dict:
        require_local_write(request)
        identity = await authenticated(request)
        name = await read_name(request)
        token, digest = new_secret()
        try:
            created = await run_in_threadpool(access.create_token, identity["tenant"], name, digest)
        except WorkspaceTokenConflict as error:
            raise HTTPException(409, str(error)) from None
        return {**created, "token": token}

    @router.delete("/tokens/{token_id}", status_code=204)
    async def revoke_token(token_id: UUID, request: Request) -> Response:
        require_local_write(request)
        identity = await authenticated(request)
        if identity["token_id"] == token_id:
            raise HTTPException(409, "Switch to another token before revoking the active token")
        try:
            found = await run_in_threadpool(access.revoke, identity["tenant"], token_id)
        except WorkspaceTokenConflict as error:
            raise HTTPException(409, str(error)) from None
        if not found:
            raise HTTPException(404, "Named token not found")
        return Response(status_code=204)

    @router.post("/tokens/{token_id}/use")
    async def use_token(token_id: UUID, request: Request, response: Response) -> dict:
        require_local_write(request)
        identity = await authenticated(request)
        raw_session = secrets.token_urlsafe(32)
        token = await run_in_threadpool(
            access.use_named_token, identity["tenant"], token_id, raw_session, cookie_value(request)
        )
        if token is None:
            raise HTTPException(404, "Named token not found")
        remember_browser(request, response, raw_session)
        return {"authenticated": True, "token_name": token["name"]}

    return router
