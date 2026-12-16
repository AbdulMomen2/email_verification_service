"""Campaign handoff safety on disposable PostgreSQL with synthetic contacts and fake DNS.

Every exported file must contain zero ineligible and zero duplicate recipients.
"""

import csv
import os
import threading
import uuid
from contextlib import asynccontextmanager
from io import StringIO

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.worker import run_once
from oikko_email.saas.store import AppStore, Conflict
from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

WEB = {"X-Oikko-Client": "web"}
CSV_HEADERS = {**WEB, "Content-Type": "text/csv"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store(monkeypatch):
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    monkeypatch.delenv("OIKKO_SUPPRESSION_DIR", raising=False)
    monkeypatch.setattr(
        "oikko_email.jobs.worker.make_lookup",
        lambda **_: lambda domain: RoutingEvidence(RoutingStatus.MX_PRESENT),
    )
    store = JobStore(dsn)
    store.migrate()
    return store


def table(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return list(csv.DictReader(StringIO(response.text)))


class Workspace:
    """One signed-in tenant with a verified list, evidence and an approved campaign setup."""

    def __init__(self, client, store, size: int):
        self.client = client
        self.store = store
        self.tag = uuid.uuid4().hex[:8]
        self.emails = [f"person{i}.{self.tag}@freight{i}.example.org" for i in range(size)]

    async def setup(self) -> "Workspace":
        client = self.client
        signup = await client.post(
            "/api/app/auth/signup",
            headers=WEB,
            json={
                "name": "Op",
                "email": f"op-{self.tag}@oikko.example.org",
                "password": "long-enough-pw",
                "workspace": "Pilot",
            },
        )
        assert signup.status_code == 201, signup.text
        source = "email,Company\n" + "".join(f"{e},Co {i}\n" for i, e in enumerate(self.emails))
        listing = await client.post(
            "/api/app/lists",
            params={"name": "Pilot", "email_column": "email"},
            headers=CSV_HEADERS,
            content=source.encode(),
        )
        assert listing.status_code == 201, listing.text
        self.list_id = listing.json()["id"]
        await client.post(
            "/api/app/suppressions",
            headers=WEB,
            json={"scope": "EMAIL", "value": f"old-optout-{self.tag}@x.example.org"},
        )
        evidence = await client.post(
            "/api/app/evidence",
            params={"source": "bouncer"},
            headers=CSV_HEADERS,
            content=(
                "email,status,reason\n"
                + "".join(f"{e},deliverable,accepted_email\n" for e in self.emails)
            ).encode(),
        )
        assert evidence.status_code == 201, evidence.text
        self.evidence_id = evidence.json()["id"]
        run = await client.post(
            f"/api/app/lists/{self.list_id}/runs",
            headers=WEB,
            json={"profile": "logistics-outreach"},
        )
        assert run_once(self.store)
        assert (await client.get(f"/api/app/runs/{run.json()['id']}")).json()["counts"][
            "targets"
        ] == len(self.emails)
        campaign = await client.post(
            "/api/app/campaigns",
            headers=WEB,
            json={
                "name": "Pilot",
                "list_id": self.list_id,
                "profile": "logistics-outreach",
                "sending_domain": "mail.oikko.example.org",
                "pause_owner": "Outreach lead",
            },
        )
        self.campaign_id = campaign.json()["id"]
        approved = await client.post(
            f"/api/app/campaigns/{self.campaign_id}/setup-approval", headers=WEB
        )
        assert approved.status_code == 200, approved.text
        return self

    @asynccontextmanager
    async def session(self):
        try:
            yield
        finally:
            await self.client.aclose()

    async def contact_ids(self) -> dict[str, int]:
        page = await self.client.get(f"/api/app/lists/{self.list_id}/contacts?size=200")
        return {row["email"]: row["id"] for row in page.json()["rows"]}

    async def prepare(self, limit: int):
        return await self.client.post(
            f"/api/app/campaigns/{self.campaign_id}/releases", headers=WEB, json={"limit": limit}
        )

    async def approve(self, wave_id: str):
        return await self.client.post(f"/api/app/releases/{wave_id}/approve", headers=WEB)

    async def download(self, wave_id: str):
        return await self.client.get(f"/api/app/releases/{wave_id}/download")

    async def preview(self) -> dict:
        return (
            await self.client.get(f"/api/app/campaigns/{self.campaign_id}/release-preview")
        ).json()

    async def campaign(self) -> dict:
        return (await self.client.get(f"/api/app/campaigns/{self.campaign_id}")).json()

    async def send(self, wave_id: str, recipients: list[str]):
        preview = "email\n" + "".join(f"{e}\n" for e in recipients)
        compared = await self.client.post(
            f"/api/app/releases/{wave_id}/esp-preview",
            headers=CSV_HEADERS,
            content=preview.encode(),
        )
        assert compared.json()["matches"], compared.text
        sent = await self.client.patch(
            f"/api/app/releases/{wave_id}", headers=WEB, json={"status": "SENT"}
        )
        assert sent.status_code == 200, sent.text


def assert_clean(rows: list[dict], allowed: set[str]) -> None:
    emails = [row["email"] for row in rows]
    assert len(emails) == len(set(emails)), "duplicate recipient in export"
    assert set(emails) <= allowed, "ineligible recipient in export"


async def workspace(store, size: int) -> tuple[AsyncClient, Workspace]:
    client = AsyncClient(transport=ASGITransport(app=create_app(jobs=store)), base_url="http://t")
    return client, await Workspace(client, store, size).setup()


@pytest.mark.anyio
async def test_address_edited_after_verification_is_held_and_wave_invalidated(store):
    client, ws = await workspace(store, 3)
    async with ws.session():
        wave = (await ws.prepare(3)).json()
        changed = ws.emails[0]
        ids = await ws.contact_ids()
        edited = await client.patch(
            f"/api/app/contacts/{ids[changed]}",
            headers=WEB,
            json={"email": f"new-{ws.tag}@elsewhere.example.org"},
        )
        assert edited.status_code == 200
        current = next(w for w in (await ws.campaign())["releases"] if w["id"] == wave["id"])
        assert current["is_current"] is False
        assert current["current_problems"] == {"ADDRESS_CHANGED_SINCE_RUN": 1}

        refused = await ws.approve(wave["id"])
        assert refused.status_code == 409
        assert refused.headers["X-Oikko-Code"] == "RELEASE_STALE"
        stale = next(w for w in (await ws.campaign())["releases"] if w["id"] == wave["id"])
        assert stale["status"] == "STALE"

        assert (await ws.preview())["held"] == {"ADDRESS_CHANGED_SINCE_RUN": 1}
        fresh = (await ws.prepare(10)).json()
        assert fresh["row_count"] == 2
        assert (await ws.approve(fresh["id"])).status_code == 200
        assert_clean(table(await ws.download(fresh["id"])), set(ws.emails[1:]))


@pytest.mark.anyio
async def test_opt_out_after_approval_blocks_download(store):
    client, ws = await workspace(store, 3)
    async with ws.session():
        wave = (await ws.prepare(3)).json()
        assert (await ws.approve(wave["id"])).status_code == 200
        opted_out = ws.emails[1]
        await client.post(
            "/api/app/suppressions",
            headers=WEB,
            json={"scope": "EMAIL", "value": opted_out, "reason": "opt-out"},
        )
        refused = await ws.download(wave["id"])
        assert refused.status_code == 409 and refused.headers["X-Oikko-Code"] == "RELEASE_STALE"
        assert "suppressed" in refused.json()["detail"].lower()
        again = await ws.download(wave["id"])
        assert again.status_code == 409  # the wave stays invalidated

        fresh = (await ws.prepare(3)).json()
        assert fresh["row_count"] == 2
        await ws.approve(fresh["id"])
        rows = table(await ws.download(fresh["id"]))
        assert_clean(rows, set(ws.emails) - {opted_out})
        assert opted_out not in {row["email"] for row in rows}


@pytest.mark.anyio
async def test_opt_out_after_handoff_blocks_marking_sent(store):
    client, ws = await workspace(store, 2)
    async with ws.session():
        wave = (await ws.prepare(2)).json()
        await ws.approve(wave["id"])
        assert_clean(table(await ws.download(wave["id"])), set(ws.emails))
        await client.post(
            "/api/app/suppressions",
            headers=WEB,
            json={"scope": "DOMAIN", "value": ws.emails[0].split("@")[1]},
        )
        compared = await client.post(
            f"/api/app/releases/{wave['id']}/esp-preview",
            headers=CSV_HEADERS,
            content=("email\n" + "\n".join(ws.emails) + "\n").encode(),
        )
        assert compared.json()["matches"]
        sent = await client.patch(
            f"/api/app/releases/{wave['id']}", headers=WEB, json={"status": "SENT"}
        )
        assert sent.status_code == 409 and "sending platform" in sent.json()["detail"]


@pytest.mark.anyio
async def test_deleted_evidence_import_revokes_release(store):
    client, ws = await workspace(store, 2)
    async with ws.session():
        wave = (await ws.prepare(2)).json()
        deleted = await client.delete(f"/api/app/evidence/{ws.evidence_id}", headers=WEB)
        assert deleted.status_code == 204
        refused = await ws.approve(wave["id"])
        assert refused.status_code == 409
        preview = await ws.preview()
        assert preview["releasable"] == 0
        assert preview["held"] == {"MAILBOX_EVIDENCE_REVOKED": 2}


@pytest.mark.anyio
async def test_backend_enforces_state_setup_and_prior_waves(store):
    client, ws = await workspace(store, 4)
    async with ws.session():
        first = await ws.prepare(1)
        assert first.status_code == 201
        duplicate = await ws.prepare(1)
        assert duplicate.headers["X-Oikko-Code"] == "PRIOR_WAVE_UNRESOLVED"

        await client.patch(
            f"/api/app/campaigns/{ws.campaign_id}", headers=WEB, json={"status": "PAUSED"}
        )
        paused = await ws.prepare(1)
        assert paused.status_code == 409
        assert "CAMPAIGN_PAUSED" in {b["code"] for b in (await ws.preview())["blockers"]}
        assert (await ws.approve(first.json()["id"])).headers["X-Oikko-Code"] == ("CAMPAIGN_PAUSED")

        await client.patch(
            f"/api/app/campaigns/{ws.campaign_id}", headers=WEB, json={"status": "ACTIVE"}
        )
        await client.patch(
            f"/api/app/releases/{first.json()['id']}", headers=WEB, json={"status": "CANCELLED"}
        )
        # Changing the sending domain withdraws the setup approval.
        await client.patch(
            f"/api/app/campaigns/{ws.campaign_id}",
            headers=WEB,
            json={"sending_domain": "other.oikko.example.org"},
        )
        unapproved = await ws.prepare(1)
        assert unapproved.headers["X-Oikko-Code"] == "SETUP_NOT_APPROVED"


@pytest.mark.anyio
async def test_wave_caps_follow_reconciled_waves(store):
    client, ws = await workspace(store, 60)
    async with ws.session():
        assert (await ws.prepare(51)).headers["X-Oikko-Code"] == "WAVE_LIMIT_EXCEEDED"
        wave = (await ws.prepare(50)).json()
        await ws.approve(wave["id"])
        rows = table(await ws.download(wave["id"]))
        assert len(rows) == 50
        assert_clean(rows, set(ws.emails))
        recipients = [row["email"] for row in rows]
        await ws.send(wave["id"], recipients)

        partial = "email,event,timestamp\n" + "".join(
            f"{e},delivered,1764547200\n" for e in recipients[:49]
        )
        await client.post(
            f"/api/app/campaigns/{ws.campaign_id}/outcomes",
            headers=CSV_HEADERS,
            content=(partial + f"stranger-{ws.tag}@nowhere.example.org,delivered,1\n").encode(),
        )
        stats = (await ws.campaign())["stats"]
        assert stats["attempted"] == 49 and stats["outcome_status"] == "PARTIAL"
        assert stats["unmatched_events"] == 1
        reconcile = f"/api/app/releases/{wave['id']}/reconcile"
        missing = await client.post(reconcile, headers=WEB, json={})
        assert missing.headers["X-Oikko-Code"] == "WAVE_OUTCOMES_MISSING"
        no_note = await client.post(reconcile, headers=WEB, json={"accept_missing": True})
        assert no_note.status_code == 422
        closed = await client.post(
            reconcile, headers=WEB, json={"accept_missing": True, "note": "ESP export lag"}
        )
        assert closed.json()["reconciliation"]["missing"] == 1
        campaign = await ws.campaign()
        assert campaign["max_wave"] == 100 and campaign["blockers"] == []
        second = (await ws.prepare(100)).json()
        assert second["row_count"] == 10


@pytest.mark.anyio
async def test_fields_edit_after_approval_changes_the_file(store):
    client, ws = await workspace(store, 2)
    async with ws.session():
        wave = (await ws.prepare(2)).json()
        await ws.approve(wave["id"])
        ids = await ws.contact_ids()
        await client.patch(
            f"/api/app/contacts/{ids[ws.emails[0]]}",
            headers=WEB,
            json={"fields": {"Company": "Renamed"}},
        )
        refused = await ws.download(wave["id"])
        assert refused.status_code == 409
        assert "changed after approval" in refused.json()["detail"]


@pytest.mark.anyio
async def test_esp_preview_mismatch_blocks_sent(store):
    client, ws = await workspace(store, 2)
    async with ws.session():
        wave = (await ws.prepare(2)).json()
        await ws.approve(wave["id"])
        await ws.download(wave["id"])
        compared = await client.post(
            f"/api/app/releases/{wave['id']}/esp-preview",
            headers=CSV_HEADERS,
            content=f"email\n{ws.emails[0]}\n{ws.emails[0]}\nextra-{ws.tag}@x.example.org\n".encode(),
        )
        result = compared.json()
        assert result["matches"] is False
        assert (result["missing_in_esp"], result["extra_in_esp"], result["duplicates_in_esp"]) == (
            1,
            1,
            1,
        )
        sent = await client.patch(
            f"/api/app/releases/{wave['id']}", headers=WEB, json={"status": "SENT"}
        )
        assert sent.headers["X-Oikko-Code"] == "ESP_PREVIEW_REQUIRED"
        sample = (await client.get(f"/api/app/releases/{wave['id']}/audit-sample?n=5")).json()
        assert len(sample) == 2 and all(row["eligible_now"] for row in sample)
        assert {row["evidence_source"] for row in sample} == {"bouncer"}


@pytest.mark.anyio
async def test_concurrent_releases_produce_one_wave(store):
    client, ws = await workspace(store, 5)
    async with ws.session():
        tenant = (await client.get("/api/app/me")).json()["tenant"]
    app_store = AppStore(store)
    results: list[str] = []
    barrier = threading.Barrier(3)

    def release():
        barrier.wait()
        try:
            app_store.create_release(tenant, None, uuid.UUID(ws.campaign_id), 5)
            results.append("created")
        except Conflict as error:
            results.append(error.code)

    threads = [threading.Thread(target=release) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["PRIOR_WAVE_UNRESOLVED", "PRIOR_WAVE_UNRESOLVED", "created"]
