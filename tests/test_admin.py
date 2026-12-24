"""The super-admin section: only configured operators reach it; every change is audited."""

import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.saas.access_requests import AccessRequests
from oikko_email.saas.operator_store import PROBING_PAUSED, OperatorStore

WEB = {"X-Oikko-Client": "web"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    return store


async def signup(client, email, workspace="W"):
    response = await client.post(
        "/api/app/auth/signup",
        headers=WEB,
        json={"name": "N", "email": email, "password": "long-enough-pw", "workspace": workspace},
    )
    assert response.status_code == 201, response.text


@pytest.mark.anyio
async def test_only_operators_see_the_section_and_changes_are_audited(store, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    boss, other = f"boss.{tag}@oikko.example", f"user.{tag}@client.example"
    monkeypatch.setenv("OIKKO_SUPERADMIN_EMAILS", boss)
    monkeypatch.delenv("OIKKO_SIGNUP_ALLOW", raising=False)
    app = create_app(jobs=store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as user:
        await signup(user, other, f"Client {tag}")
        assert (await user.get("/api/app/me")).json()["superadmin"] is False
        assert (await user.get("/api/app/admin/overview")).status_code == 404
    async with AsyncClient(transport=transport, base_url="http://test") as admin:
        await signup(admin, boss, f"Oikko {tag}")
        assert (await admin.get("/api/app/me")).json()["superadmin"] is True
        overview = (await admin.get("/api/app/admin/overview")).json()
        assert overview["users"] >= 2 and "checking" in overview

        rows = (await admin.get("/api/app/admin/workspaces")).json()
        client_ws = next(r for r in rows if other in (r["members"] or ""))
        tenant = client_ws["tenant"]
        before = client_ws["credits"]
        granted = await admin.post(
            f"/api/app/admin/workspaces/{tenant}/credits", headers=WEB, json={"amount": 50}
        )
        assert granted.status_code == 200 and granted.json()["balance"] == before + 50
        limited = await admin.put(
            f"/api/app/admin/workspaces/{tenant}/limits", headers=WEB, json={"daily_leads": 7}
        )
        assert limited.json()["daily_leads"] == 7
        missing = await admin.post(
            "/api/app/admin/workspaces/nope/credits", headers=WEB, json={"amount": 1}
        )
        assert missing.status_code == 404
        bad = await admin.post(
            f"/api/app/admin/workspaces/{tenant}/credits", headers=WEB, json={"amount": 0}
        )
        assert bad.status_code == 422

    with store.connect() as connection:
        actions = {
            row["action"]
            for row in connection.execute(
                "SELECT action FROM audit_events WHERE actor = 'N' AND target = %s", (tenant,)
            ).fetchall()
        }
    assert {"credits_granted", "limits_changed"} <= actions


@pytest.mark.anyio
async def test_invites_requests_and_the_checking_switch(store, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    boss = f"boss.{tag}@oikko.example"
    monkeypatch.setenv("OIKKO_SUPERADMIN_EMAILS", boss)
    monkeypatch.setenv("OIKKO_SIGNUP_ALLOW", f"{boss},nobody.invalid")
    app = create_app(jobs=store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as admin:
        await signup(admin, boss, f"Oikko {tag}")
        guest = f"guest.{tag}@newclient.example"
        async with AsyncClient(transport=transport, base_url="http://test") as outsider:
            refused = await outsider.post(
                "/api/app/auth/signup",
                headers=WEB,
                json={"name": "G", "email": guest, "password": "long-enough-pw", "workspace": "G"},
            )
            assert refused.status_code == 403
            invited = await admin.post("/api/app/admin/invites", headers=WEB, json={"value": guest})
            assert invited.status_code == 201
            await signup(outsider, guest, f"Guest {tag}")
        assert guest in {i["value"] for i in (await admin.get("/api/app/admin/invites")).json()}
        assert (
            await admin.delete(f"/api/app/admin/invites/{guest}", headers=WEB)
        ).status_code == 204

        AccessRequests(store).add("access", f"asker.{tag}@x.example", "please")
        open_requests = (await admin.get("/api/app/admin/requests")).json()
        mine = next(r for r in open_requests if r["email"] == f"asker.{tag}@x.example")
        done = await admin.post(f"/api/app/admin/requests/{mine['id']}/done", headers=WEB)
        assert done.status_code == 204

        paused = await admin.put(
            "/api/app/admin/checking", headers=WEB, json={"paused": True, "reason": "blocklist"}
        )
        assert paused.status_code == 200
        assert OperatorStore(store).setting(PROBING_PAUSED) == "blocklist"
        await admin.put("/api/app/admin/checking", headers=WEB, json={"paused": False})
        assert OperatorStore(store).setting(PROBING_PAUSED) is None


def test_the_database_switch_pauses_services(store, monkeypatch):
    from oikko_email.pipeline.services import Services
    from oikko_email.verification.smtp_probe import ProbeIdentity

    monkeypatch.delenv("OIKKO_PROBE_PAUSED", raising=False)
    monkeypatch.setattr(
        "oikko_email.verification.identity.sender_domain_listing", lambda identity: None
    )
    operators = OperatorStore(store)
    operators.set_setting(PROBING_PAUSED, "paused in the app", "test")
    try:
        services = Services(
            store, identity=ProbeIdentity("p.example.org", "v@c.example.org"), web=False
        )
        assert services.probing_paused() == "paused in the app" and services._prober() is None
    finally:
        operators.set_setting(PROBING_PAUSED, None, "test")
