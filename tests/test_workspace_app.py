"""End-to-end workspace app flow on disposable PostgreSQL with synthetic data and fake DNS."""

import csv
import os
import uuid
from io import StringIO

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.worker import run_once
from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

WEB = {"X-Oikko-Client": "web"}
ONE = f"owner-{uuid.uuid4().hex[:8]}@oikko.example.org"
TWO = f"owner-{uuid.uuid4().hex[:8]}@oikko.example.org"
CSV_HEADERS = {**WEB, "Content-Type": "text/csv"}
SOURCE = (
    "Company Name,Official Business Email,City\n"
    "Acme Freight,jane@acme.example.org,Austin\n"
    "Haul Co,info@haul.example.org,Dallas\n"
    "Owner Op,bob@gmail.com,Reno\n"
    "Broken Inc,not-an-email,Boise\n"
    "Slow Lane,late@slow.example.org,Tulsa\n"
    "Stop Ltd,stop@acme.example.org,Austin\n"
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store(monkeypatch):
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    monkeypatch.delenv("OIKKO_SUPPRESSION_DIR", raising=False)

    def lookup(domain):
        if domain == "slow.example.org":
            return RoutingEvidence(RoutingStatus.TIMEOUT)
        return RoutingEvidence(RoutingStatus.MX_PRESENT)

    monkeypatch.setattr("oikko_email.jobs.worker.make_lookup", lambda **_: lookup)
    store = JobStore(dsn)
    store.migrate()
    return store


def rows(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return list(csv.DictReader(StringIO(response.text)))


async def signup(client, email):
    response = await client.post(
        "/api/app/auth/signup",
        headers=WEB,
        json={"name": "Op", "email": email, "password": "long-enough-pw", "workspace": "Oikko"},
    )
    assert response.status_code == 201, response.text


@pytest.mark.anyio
async def test_workspace_flow_from_upload_to_release_and_outcomes(store):
    app = create_app(jobs=store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/app/me")).status_code == 401
        missing_header = await client.post(
            "/api/app/auth/signup",
            json={"name": "x", "email": "a@b.example", "password": "x" * 12, "workspace": "w"},
        )
        assert missing_header.status_code == 403
        await signup(client, ONE)
        assert (await client.get("/api/app/me")).json()["workspace_name"] == "Oikko"

        created = await client.post(
            "/api/app/lists",
            params={"name": "Logistics", "email_column": "Official Business Email"},
            headers=CSV_HEADERS,
            content=SOURCE.encode(),
        )
        assert created.status_code == 201, created.text
        listing = created.json()
        list_id = listing["id"]
        assert listing["contacts"] == 6 and listing["invalid_syntax"] == 1
        assert listing["columns"] == ["Company Name", "City"]

        page = (await client.get(f"/api/app/lists/{list_id}/contacts")).json()
        assert page["total"] == 6 and page["run"] is None
        first = page["rows"][0]
        edited = await client.patch(
            f"/api/app/contacts/{first['id']}", headers=WEB, json={"fields": {"City": "Houston"}}
        )
        assert edited.json()["fields"]["City"] == "Houston"
        added = await client.post(
            f"/api/app/lists/{list_id}/contacts",
            headers=WEB,
            json={"email": "extra@acme.example.org", "fields": {"Company Name": "Extra"}},
        )
        assert added.status_code == 201 and added.json()["row_number"] == 7
        deleted = await client.post(
            f"/api/app/lists/{list_id}/contacts/delete",
            headers=WEB,
            json={"ids": [added.json()["id"]]},
        )
        assert deleted.json() == {"deleted": 1}

        suppressed = await client.post(
            "/api/app/suppressions",
            headers=WEB,
            json={"scope": "EMAIL", "value": "stop@acme.example.org", "reason": "opt-out"},
        )
        assert suppressed.json()["added"] == 1
        imported = await client.post(
            "/api/app/suppressions/import",
            headers=CSV_HEADERS,
            content=b"domain\nblocked.example.org\nnot a domain@\n",
        )
        assert imported.json() == {"added": 1, "already_present": 0, "invalid": 1}

        run = await client.post(
            f"/api/app/lists/{list_id}/runs", headers=WEB, json={"profile": "logistics-outreach"}
        )
        assert run.status_code == 202, run.text
        assert run_once(store)
        detail = (await client.get(f"/api/app/runs/{run.json()['id']}")).json()
        assert detail["state"] == "COMPLETED"
        assert detail["counts"]["targets"] == 0
        assert detail["needs_verification"]["addresses"] == 3
        verify = rows(await client.get(f"/api/app/runs/{run.json()['id']}/needs-verification"))
        assert sorted(row["email"] for row in verify) == [
            "bob@gmail.com",
            "info@haul.example.org",
            "jane@acme.example.org",
        ]

        evidence = await client.post(
            "/api/app/evidence",
            params={"source": "bouncer", "filename": "bouncer.csv"},
            headers=CSV_HEADERS,
            content=(
                b"email,status,reason\n"
                b"jane@acme.example.org,deliverable,accepted_email\n"
                b"info@haul.example.org,deliverable,accepted_email\n"
                b"bob@gmail.com,undeliverable,rejected_email\n"
            ),
        )
        assert evidence.status_code == 201, evidence.text
        assert evidence.json()["counts"]["matched_contacts"] == 3
        bad = await client.post(
            "/api/app/evidence",
            params={"source": "bouncer"},
            headers=CSV_HEADERS,
            content=b"email,status\njane@acme.example.org,perhaps\n",
        )
        assert bad.status_code == 422 and "Line 2" in bad.json()["detail"]

        campaign = await client.post(
            "/api/app/campaigns",
            headers=WEB,
            json={"name": "Wave test", "list_id": list_id, "profile": "logistics-outreach"},
        )
        campaign_id = campaign.json()["id"]
        checklist = {item["key"]: item["state"] for item in campaign.json()["checklist"]}
        assert checklist["evidence"] == "warn"  # imported after the latest run
        no_targets = await client.post(
            f"/api/app/campaigns/{campaign_id}/releases", headers=WEB, json={"limit": 10}
        )
        assert no_targets.status_code == 409

        rerun = await client.post(
            f"/api/app/lists/{list_id}/runs", headers=WEB, json={"profile": "logistics-outreach"}
        )
        assert run_once(store)
        assert (await client.get(f"/api/app/runs/{rerun.json()['id']}")).json()["counts"][
            "targets"
        ] == 2
        targets = rows(
            await client.get(
                f"/api/app/runs/{rerun.json()['id']}/export", params={"decision": "TARGET"}
            )
        )
        assert {row["release_status"] for row in targets} == {"RELEASABLE"}
        assert "Company Name" in targets[0]

        preview = (await client.get(f"/api/app/campaigns/{campaign_id}/release-preview")).json()
        assert preview["releasable"] == 2
        blocked = {item["code"] for item in preview["blockers"]}
        assert {"SETUP_NOT_APPROVED", "RUN_DEGRADED"} <= blocked
        early = await client.post(
            f"/api/app/campaigns/{campaign_id}/releases", headers=WEB, json={"limit": 1}
        )
        assert early.status_code == 409
        assert early.headers["X-Oikko-Code"] == "SETUP_NOT_APPROVED"

        await client.patch(
            f"/api/app/campaigns/{campaign_id}",
            headers=WEB,
            json={"sending_domain": "mail.oikko.example.org", "pause_owner": "Outreach lead"},
        )
        ack = await client.post(
            f"/api/app/runs/{rerun.json()['id']}/acknowledge-degraded", headers=WEB
        )
        assert ack.status_code == 200, ack.text
        approved_setup = await client.post(
            f"/api/app/campaigns/{campaign_id}/setup-approval", headers=WEB
        )
        assert approved_setup.status_code == 200, approved_setup.text
        assert approved_setup.json()["blockers"] == []
        too_big = await client.post(
            f"/api/app/campaigns/{campaign_id}/releases", headers=WEB, json={"limit": 51}
        )
        assert too_big.headers["X-Oikko-Code"] == "WAVE_LIMIT_EXCEEDED"
        wave = await client.post(
            f"/api/app/campaigns/{campaign_id}/releases", headers=WEB, json={"limit": 1}
        )
        assert wave.status_code == 201, wave.text
        assert wave.json()["manifest"]["released"] == 1
        wave_id = wave.json()["id"]
        unapproved = await client.get(f"/api/app/releases/{wave_id}/download")
        assert unapproved.status_code == 409
        approved = await client.post(f"/api/app/releases/{wave_id}/approve", headers=WEB)
        assert approved.json()["status"] == "APPROVED", approved.text
        response = await client.get(f"/api/app/releases/{wave_id}/download")
        download = rows(response)
        assert download == [
            {"email": "jane@acme.example.org", "Company Name": "Acme Freight", "City": "Houston"}
        ]
        assert response.headers["X-Oikko-CSV-SHA256"] == approved.json()["csv_sha256"]

        await client.post(
            "/api/app/suppressions",
            headers=WEB,
            json={"scope": "EMAIL", "value": "info@haul.example.org", "reason": "asked"},
        )
        held = (await client.get(f"/api/app/campaigns/{campaign_id}/release-preview")).json()
        assert held["releasable"] == 0
        assert held["held"] == {"ALREADY_RELEASED": 1, "SUPPRESSED_EMAIL": 1}

        no_preview = await client.patch(
            f"/api/app/releases/{wave_id}", headers=WEB, json={"status": "SENT"}
        )
        assert no_preview.headers["X-Oikko-Code"] == "ESP_PREVIEW_REQUIRED"
        compared = await client.post(
            f"/api/app/releases/{wave_id}/esp-preview",
            headers=CSV_HEADERS,
            content=b"Email Address,First\njane@acme.example.org,Jane\n",
        )
        assert compared.json()["matches"] is True, compared.text
        sent = await client.patch(
            f"/api/app/releases/{wave_id}", headers=WEB, json={"status": "SENT"}
        )
        assert sent.json()["status"] == "SENT", sent.text
        waiting = (await client.get(f"/api/app/campaigns/{campaign_id}")).json()["stats"]
        assert waiting["attempted"] == 0 and waiting["handed_off"] == 1
        assert waiting["outcome_status"] == "AWAITING_OUTCOMES"
        assert waiting["hard_bounce_rate"] is None
        outcomes = await client.post(
            f"/api/app/campaigns/{campaign_id}/outcomes",
            headers=CSV_HEADERS,
            content=(
                b"email,event,timestamp,smtp_code,enhanced_status,message_id\n"
                b"jane@acme.example.org,bounce,1764547200,550,5.1.1,m1\n"
            ),
        )
        assert outcomes.json()["suppressions_added"] == 1
        replay = await client.post(
            f"/api/app/campaigns/{campaign_id}/outcomes",
            headers=CSV_HEADERS,
            content=(
                b"email,event,timestamp,smtp_code,enhanced_status,message_id\n"
                b"jane@acme.example.org,bounce,1764547200,550,5.1.1,m1\n"
            ),
        )
        assert replay.json()["duplicates"] == 1
        stats = (await client.get(f"/api/app/campaigns/{campaign_id}")).json()["stats"]
        assert stats["attempted"] == 1 and stats["counts"]["hard_bounce_mailbox"] == 1
        assert stats["stop_reasons"] == ["HARD_BOUNCE_ABOVE_2_PERCENT"]
        assert stats["outcome_status"] == "COMPLETE"
        reconciled = await client.post(
            f"/api/app/releases/{wave_id}/reconcile", headers=WEB, json={}
        )
        assert reconciled.json()["reconciliation"]["missing"] == 0, reconciled.text
        report = rows(await client.get(f"/api/app/campaigns/{campaign_id}/reconciliation.csv"))
        assert len(report) == 6
        assert {row["release_status"] for row in report if row["wave"]} == {"WAVE_RECONCILED"}

        export = rows(await client.get(f"/api/app/lists/{list_id}/export"))
        assert len(export) == 6 and export[0]["City"] == "Houston"

    async with AsyncClient(transport=transport, base_url="http://test") as other:
        await signup(other, TWO)
        assert (await other.get(f"/api/app/lists/{list_id}")).status_code == 404
        assert (await other.get(f"/api/app/campaigns/{campaign_id}")).status_code == 404
        assert (await other.get("/api/app/lists")).json() == []
        assert (await other.get("/api/app/suppressions")).json()["total"] == 0

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/app/auth/login",
            headers=WEB,
            json={"email": ONE, "password": "long-enough-pw"},
        )
        assert login.status_code == 200
        wrong = await client.post(
            "/api/app/auth/login",
            headers=WEB,
            json={"email": ONE, "password": "wrong-password"},
        )
        assert wrong.status_code == 401
        assert (await client.delete(f"/api/app/lists/{list_id}", headers=WEB)).status_code == 204
        assert (await client.get("/api/app/runs")).json() == []
