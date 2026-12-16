"""`Idempotency-Key`: the same request sent twice runs once and gets the first answer."""

import json
from hashlib import sha256

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

MIGRATION = """
CREATE TABLE IF NOT EXISTS api_requests (
    caller bytea NOT NULL,
    key text NOT NULL,
    digest bytea NOT NULL,
    status integer,
    body jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (caller, key)
);
CREATE INDEX IF NOT EXISTS api_requests_created ON api_requests (created_at);
"""
PATHS = ("/verify", "/find", "/list-jobs")
KEEP = "24 hours"


def idempotent_route(store_of) -> type[APIRoute]:
    """A route class for a router. `store_of()` is the job database or None."""

    class IdempotentRoute(APIRoute):
        def get_route_handler(self):
            handler = super().get_route_handler()
            if self.methods != {"POST"} or not self.path.endswith(PATHS):
                return handler

            async def once(request: Request) -> Response:
                key = request.headers.get("idempotency-key", "")
                store = store_of()
                if not key or store is None:
                    return await handler(request)
                if len(key) > 128:
                    return JSONResponse({"detail": "Idempotency-Key is too long"}, 422)
                identity = request.headers.get("authorization") or request.headers.get("cookie", "")
                caller = sha256(identity.encode()).digest()
                path = request.url.path.encode()
                digest = sha256(path + b"\n" + await request.body()).digest()
                earlier = await run_in_threadpool(_begin, store, caller, key, digest)
                if earlier is not None:
                    return _replay(earlier, digest)
                try:
                    response = await handler(request)
                except BaseException:
                    await run_in_threadpool(_drop, store, caller, key)
                    raise
                if response.status_code < 300:
                    await run_in_threadpool(_keep, store, caller, key, response)
                else:
                    await run_in_threadpool(_drop, store, caller, key)
                return response

            return once

    return IdempotentRoute


def _begin(store, caller: bytes, key: str, digest: bytes) -> dict | None:
    """None when this is the first such request. One that never finished counts as gone."""
    with store.connect() as connection:
        first = connection.execute(
            "INSERT INTO api_requests AS r (caller, key, digest) VALUES (%s, %s, %s)"
            " ON CONFLICT (caller, key) DO UPDATE SET digest = EXCLUDED.digest, status = NULL,"
            " body = NULL, created_at = now()"
            f" WHERE r.created_at < now() - interval '{KEEP}'"
            " OR (r.status IS NULL AND r.created_at < now() - interval '3 minutes') RETURNING 1",
            (caller, key, digest),
        ).fetchone()
        if first:
            return None
        return connection.execute(
            "SELECT digest, status, body FROM api_requests WHERE caller = %s AND key = %s",
            (caller, key),
        ).fetchone()


def _replay(earlier: dict, digest: bytes) -> Response:
    if bytes(earlier["digest"]) != digest:
        return JSONResponse({"detail": "This Idempotency-Key was used for another request"}, 409)
    if earlier["status"] is None:
        return JSONResponse({"detail": "The first request is still running"}, 409)
    return JSONResponse(
        earlier["body"], earlier["status"], headers={"Idempotency-Replayed": "true"}
    )


def _keep(store, caller: bytes, key: str, response: Response) -> None:
    with store.connect() as connection:
        connection.execute(
            "UPDATE api_requests SET status = %s, body = %s WHERE caller = %s AND key = %s",
            (response.status_code, json.dumps(json.loads(response.body)), caller, key),
        )


def _drop(store, caller: bytes, key: str) -> None:
    with store.connect() as connection:
        connection.execute("DELETE FROM api_requests WHERE caller = %s AND key = %s", (caller, key))


def purge(connection) -> None:
    connection.execute(f"DELETE FROM api_requests WHERE created_at < now() - interval '{KEEP}'")
