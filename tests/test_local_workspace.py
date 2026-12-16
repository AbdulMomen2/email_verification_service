import asyncio
import hashlib
import os

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.workspace_access import WorkspaceAccess

SETUP = "/api/v1/local-workspace"
ORIGIN = "http://127.0.0.1:8776"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_loopback_workspace_enrollment_reconnect_and_concurrency():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    tokens = ["a1" * 32, "b2" * 32]
    digests = [hashlib.sha256(token.encode()).hexdigest() for token in tokens]
    app = create_app(jobs=store, local_workspace_setup=True)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
            assert (await client.get(SETUP)).json() == {"can_generate": True}
            assert (await client.get("/api/v1/jobs/profiles")).status_code == 401
            assert (await client.post(SETUP, json={"sha256": digests[0]})).status_code == 403
            assert (
                await client.post(
                    SETUP,
                    json={"sha256": digests[0]},
                    headers={
                        "Origin": "http://127.0.0.1:9000",
                    },
                )
            ).status_code == 403
            assert (
                await client.post(
                    SETUP,
                    json={"sha256": digests[0]},
                    headers={
                        "Origin": ORIGIN,
                        "X-Forwarded-For": "127.0.0.1",
                    },
                )
            ).status_code == 403
            requests = await asyncio.gather(
                *(
                    client.post(SETUP, json={"sha256": digest}, headers={"Origin": ORIGIN})
                    for digest in digests
                )
            )
            assert sorted(response.status_code for response in requests) == [204, 409]
            claimed = next(i for i, response in enumerate(requests) if response.status_code == 204)
            assert (await client.get(SETUP)).json() == {"can_generate": False}
            assert (
                await client.post(
                    SETUP, json={"sha256": digests[claimed]}, headers={"Origin": ORIGIN}
                )
            ).status_code == 204
            loser = {"Authorization": f"Bearer {tokens[1 - claimed]}"}
            assert (await client.get("/api/v1/jobs", headers=loser)).status_code == 401

        auth = {"Authorization": f"Bearer {tokens[claimed]}"}
        restarted = create_app(jobs=store, local_workspace_setup=True)
        async with AsyncClient(transport=ASGITransport(app=restarted), base_url=ORIGIN) as client:
            assert (await client.get("/api/v1/jobs/profiles", headers=auth)).status_code == 200
            signed_in = await client.post(f"{SETUP}/session", headers={**auth, "Origin": ORIGIN})
            assert signed_in.status_code == 200
            assert (await client.get("/api/v1/jobs/profiles")).status_code == 200
            named = await client.post(
                f"{SETUP}/tokens", json={"name": "Migration"}, headers={"Origin": ORIGIN}
            )
            assert named.status_code == 201
            named_auth = {"Authorization": f"Bearer {named.json()['token']}"}
            legacy_jobs = await client.get("/api/v1/jobs", headers=auth)
            named_jobs = await client.get("/api/v1/jobs", headers=named_auth)
            assert legacy_jobs.status_code == named_jobs.status_code == 200
            assert legacy_jobs.json() == named_jobs.json()
        remote = ASGITransport(app=restarted, client=("192.0.2.10", 32123))
        async with AsyncClient(transport=remote, base_url=ORIGIN) as client:
            assert (await client.get(SETUP)).status_code == 404
            assert (await client.get("/api/v1/jobs", headers=auth)).status_code == 401
    finally:
        with store.connect() as connection:
            connection.execute(
                "DELETE FROM verification_local_workspace WHERE token_digest = ANY(%s)", (digests,)
            )


@pytest.mark.anyio
async def test_setup_opt_in_leaves_existing_workspace_tokens_valid():
    token = "existing-configured-test-token"
    digest = hashlib.sha256(token.encode()).hexdigest()
    app = create_app(jobs=JobStore(""), tenants={digest: "existing"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.get(SETUP)).status_code == 404
        assert (
            await client.get("/api/v1/jobs/profiles", headers={"Authorization": f"Bearer {token}"})
        ).status_code == 200


@pytest.mark.anyio
async def test_named_tokens_remember_browser_allow_switch_and_revoke():
    from uuid import uuid4

    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    app = create_app(jobs=store, local_workspace_setup=True)
    origin = {"Origin": ORIGIN}
    transport = ASGITransport(app=app)
    tenant = None
    try:
        async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
            prepared = await client.post(f"{SETUP}/prepare", headers=origin)
            assert prepared.status_code == 204
            cookie_header = prepared.headers["set-cookie"].lower()
            assert "httponly" in cookie_header and "samesite=strict" in cookie_header
            ready = await client.post(
                f"{SETUP}/create", json={"name": "Main browser"}, headers=origin
            )
            assert ready.status_code == 201
            first = ready.json()
            cookie = client.cookies.get("oikko_workspace_browser")
            assert cookie and first["token"] != cookie
            assert (await client.get(f"{SETUP}/session")).json()["token_name"] == "Main browser"
            assert (await client.get("/api/v1/jobs/profiles")).status_code == 200
            assert (
                await client.get(
                    "/api/v1/jobs/profiles", headers={"Authorization": "Bearer invalid"}
                )
            ).status_code == 401
            assert (
                await client.get("/api/v1/jobs/profiles", headers={"Sec-Fetch-Site": "same-site"})
            ).status_code == 401
            denied = await client.post("/api/v1/jobs/bulk", headers={"Idempotency-Key": "forged"})
            assert denied.status_code == 403
            job = await client.post(
                "/api/v1/jobs/bulk", headers={**origin, "Idempotency-Key": "fixture"}
            )
            assert job.status_code == 201

            with store.connect() as connection:
                stored = connection.execute(
                    "SELECT tenant, token_digest FROM verification_named_tokens WHERE id = %s",
                    (first["id"],),
                ).fetchone()
            tenant = stored["tenant"]
            assert stored["token_digest"] == hashlib.sha256(first["token"].encode()).hexdigest()

            assert (await client.post(f"{SETUP}/prepare", headers=origin)).status_code == 409
            second = await client.post(
                f"{SETUP}/tokens", json={"name": "Bulk client"}, headers=origin
            )
            assert second.status_code == 201
            replacement = second.json()
            assert replacement["token"] != first["token"]
            duplicate = await client.post(
                f"{SETUP}/tokens", json={"name": "BULK CLIENT"}, headers=origin
            )
            assert duplicate.status_code == 409
            tokens = (await client.get(f"{SETUP}/tokens")).json()
            assert {item["name"] for item in tokens["tokens"]} == {"Main browser", "Bulk client"}
            assert all(
                "token" not in item and "token_digest" not in item for item in tokens["tokens"]
            )

            assert (
                await client.post(f"{SETUP}/tokens/{uuid4()}/use", headers=origin)
            ).status_code == 404
            assert (
                await client.post(f"{SETUP}/tokens/{replacement['id']}/use", headers=origin)
            ).status_code == 200
            assert (await client.get(f"{SETUP}/session")).json()["token_name"] == "Bulk client"
            assert (await client.get(job.headers["location"])).status_code == 200
            assert (
                await client.delete(f"{SETUP}/tokens/{first['id']}", headers=origin)
            ).status_code == 204
            assert (
                await client.get(
                    "/api/v1/jobs/profiles", headers={"Authorization": f"Bearer {first['token']}"}
                )
            ).status_code == 401
            assert (
                await client.delete(f"{SETUP}/tokens/{replacement['id']}", headers=origin)
            ).status_code == 409
            await client.delete(job.headers["location"], headers=origin)
            assert (await client.delete(f"{SETUP}/session", headers=origin)).status_code == 204
            assert not (await client.get(f"{SETUP}/session")).json()["authenticated"]
            assert (await client.get("/api/v1/jobs/profiles")).status_code == 401
            restored = await client.post(
                f"{SETUP}/session",
                headers={
                    **origin,
                    "Authorization": f"Bearer {replacement['token']}",
                },
            )
            assert restored.status_code == 200 and restored.json()["token_name"] == "Bulk client"
            restarted = create_app(jobs=JobStore(dsn), local_workspace_setup=True)
            async with AsyncClient(
                transport=ASGITransport(app=restarted), base_url=ORIGIN, cookies=client.cookies
            ) as browser:
                assert (await browser.get("/api/v1/jobs/profiles")).status_code == 200
    finally:
        if tenant:
            with store.connect() as connection:
                connection.execute("DELETE FROM verification_jobs WHERE tenant = %s", (tenant,))
                connection.execute(
                    "DELETE FROM verification_local_workspace WHERE tenant = %s", (tenant,)
                )


@pytest.mark.anyio
async def test_owner_recovery_is_browser_bound_and_preserves_existing_jobs():
    from uuid import UUID

    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    access = WorkspaceAccess(store)
    legacy = "legacy-workspace-fixture"
    digest = hashlib.sha256(legacy.encode()).hexdigest()
    assert store.register_local_workspace(digest)
    owner = access.token_identity(legacy)
    assert owner is not None
    tenant = owner["tenant"]
    transport = ASGITransport(app=create_app(jobs=store, local_workspace_setup=True))
    origin = {"Origin": ORIGIN}
    try:
        async with (
            AsyncClient(transport=transport, base_url=ORIGIN) as client,
            AsyncClient(transport=transport, base_url=ORIGIN) as other,
        ):
            job = await other.post(
                "/api/v1/jobs/bulk",
                headers={"Authorization": f"Bearer {legacy}", "Idempotency-Key": "keep-old-job"},
            )
            assert job.status_code == 201
            assert (await client.post(f"{SETUP}/recovery/request")).status_code == 403
            pending = await client.post(f"{SETUP}/recovery/request", headers=origin)
            assert pending.status_code == 201 and not pending.json()["approved"]
            assert "httponly" in pending.headers["set-cookie"].lower()
            assert (await client.get("/api/v1/jobs/profiles")).status_code == 401
            path = f"{SETUP}/recovery"
            payload = {"name": "Replacement dashboard token"}
            assert (await client.post(path, headers=origin, json=payload)).status_code == 403

            request_id = UUID(pending.json()["id"])
            assert access.approve_recovery(request_id)
            assert not access.approve_recovery(request_id)
            assert (await client.get(path)).json()["approved"]
            assert (await other.get(path)).json() is None
            assert (await other.post(path, headers=origin, json=payload)).status_code == 403
            assert (await client.post(path, json=payload)).status_code == 403
            attempts = await asyncio.gather(
                client.post(path, headers=origin, json=payload),
                client.post(path, headers=origin, json=payload),
            )
            assert sorted(result.status_code for result in attempts) == [201, 403]
            created = next(result.json() for result in attempts if result.status_code == 201)
            assert access.token_identity(created["token"])["tenant"] == tenant
            assert (await client.get(job.headers["location"])).status_code == 200
            assert (await client.get(path)).json() is None

            expired = await other.post(f"{SETUP}/recovery/request", headers=origin)
            expired_id = UUID(expired.json()["id"])
            with store.connect() as connection:
                connection.execute(
                    "UPDATE verification_workspace_recovery SET expires_at = now() WHERE id = %s",
                    (expired_id,),
                )
            assert not access.approve_recovery(expired_id)
            assert (await other.get(path)).json() is None
    finally:
        with store.connect() as connection:
            connection.execute("DELETE FROM verification_jobs WHERE tenant = %s", (tenant,))
            connection.execute(
                "DELETE FROM verification_local_workspace WHERE tenant = %s", (tenant,)
            )
