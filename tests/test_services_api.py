import csv
import hashlib
import io
import os

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.pipeline.runner import run_once
from oikko_email.pipeline.services import Services
from oikko_email.pipeline.store import ListStore
from oikko_email.verification.smtp_fixture import running_fixture

ALPHA = {"Authorization": "Bearer svc-alpha"}
BETA = {"Authorization": "Bearer svc-beta"}
TENANTS = {
    hashlib.sha256(b"svc-alpha").hexdigest(): "svc-alpha",
    hashlib.sha256(b"svc-beta").hexdigest(): "svc-beta",
}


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
    with store.connect() as connection:
        connection.execute(
            "DELETE FROM list_imports WHERE tenant LIKE 'svc-%%';"
            " DELETE FROM verifier_results WHERE tenant LIKE 'svc-%%';"
            " TRUNCATE verifier_domains, finder_domain_patterns;"
            " DELETE FROM service_usage WHERE tenant LIKE 'svc-%%'"
        )
    return store


@pytest.fixture
def services(store):
    with running_fixture() as server:
        yield Services(store, fixture=server, web=False)


@pytest.fixture
async def client(store, services):
    app = create_app(jobs=store, tenants=TENANTS, services=services)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


def drain(store, services) -> None:
    lists = ListStore(store)
    while run_once(lists, services, "test"):
        pass


@pytest.mark.anyio
async def test_single_verify_find_domain_and_auth(client):
    assert (await client.post("/api/v1/verify", json={"email": "a@b.co"})).status_code == 401
    response = await client.post(
        "/api/v1/verify", json={"email": "known@fixture.example.org"}, headers=ALPHA
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "fixture"
    assert body["result"]["status"] == "valid"
    assert body["result"]["steps"][-1]["name"] == "verdict"
    assert body["result"]["request_id"].startswith("req_") and body["result"]["billable"]

    batch = await client.post(
        "/api/v1/verify",
        json={"emails": ["missing@fixture.example.org", "x@catchall.example.org"]},
        headers=ALPHA,
    )
    assert [r["status"] for r in batch.json()["results"]] == ["invalid", "risky"]
    bad = await client.post("/api/v1/verify", json={}, headers=ALPHA)
    assert bad.status_code == 422

    found = await client.post(
        "/api/v1/find",
        json={"person": {"full_name": "Jane Doe", "website": "https://fixture.example.org"}},
        headers=ALPHA,
    )
    assert found.json()["result"]["email"] == "jane.doe@fixture.example.org"

    domain = await client.get("/api/v1/domains/catchall.example.org", headers=ALPHA)
    assert domain.json()["catch_all"] is True

    health = await client.get("/api/v1/probe/health", headers=ALPHA)
    assert health.json()["ready"] is True and health.json()["mode"] == "fixture"

    usage = (await client.get("/api/v1/usage", headers=ALPHA)).json()
    assert usage["totals"] == {
        "verifications": 3,
        "finds_attempted": 1,
        "finds_valid": 1,
        "billable": 3,  # valid + invalid verifications and the valid find; risky is free
    }


@pytest.mark.anyio
async def test_any_format_import_to_find_job_export(client, store, services):
    content = (
        "Contact;Organisation;Site web;Notes\n"
        "Jane Doe;Fixture Co;https://www.fixture.example.org;=cmd\n"
        "John Doe;People Inc;people.example.org;\n"
        "Mary Major;Catch Co;catchall.example.org;\n"
        "Acme Only;Nobody;;\n"
    ).encode("cp1252")
    imported = await client.post(
        "/api/v1/imports", params={"filename": "people.csv"}, content=content, headers=ALPHA
    )
    assert imported.status_code == 201, imported.text
    payload = imported.json()
    assert payload["rows"] == 4 and payload["has_header"]
    fields = payload["mapping"]["fields"]
    assert fields["full_name"]["column"] == "Contact"
    assert fields["website"]["column"] == "Site web"
    assert payload["mapping"]["modes"] == ["find", "find_then_verify"]

    rejected = await client.post(
        "/api/v1/list-jobs",
        json={"import_id": payload["import_id"], "job_type": "verify"},
        headers=ALPHA,
    )
    assert rejected.status_code == 422
    job = await client.post(
        "/api/v1/list-jobs",
        json={"import_id": payload["import_id"], "job_type": "find"},
        headers=ALPHA,
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["id"]
    assert job.json()["status"] == "queued"
    other = await client.get(f"/api/v1/list-jobs/{job_id}", headers=BETA)
    assert other.status_code == 404

    drain(store, services)

    done = (await client.get(f"/api/v1/list-jobs/{job_id}", headers=ALPHA)).json()
    assert done["status"] == "completed" and done["processed"] == 4 and done["percent"] == 100.0
    assert done["counts"] == {
        "valid": 2,
        "risky": 1,
        "not_found": 1,
    }
    rows = (await client.get(f"/api/v1/list-jobs/{job_id}/rows", headers=ALPHA)).json()["rows"]
    assert [row["source_row"] for row in rows] == [2, 3, 4, 5]
    assert rows[1]["result"]["email"] == "jdoe@people.example.org"
    assert rows[0]["result"]["steps"][0]["name"] == "name"

    export = await client.get(
        f"/api/v1/list-jobs/{job_id}/export", params={"status": "valid"}, headers=ALPHA
    )
    table = list(csv.reader(io.StringIO(export.text)))
    assert table[0][:4] == ["Contact", "Organisation", "Site web", "Notes"]
    assert table[0][4:7] == ["oikko_found_email", "oikko_find_status", "oikko_find_sub_status"]
    assert [row[4] for row in table[1:]] == [
        "jane.doe@fixture.example.org",
        "jdoe@people.example.org",
    ]
    assert table[1][3] == "'=cmd"  # spreadsheet-safe passthrough
    assert services.fixture.data_attempts == 0


@pytest.mark.anyio
async def test_verify_job_resumes_and_retries(client, store, services, monkeypatch):
    monkeypatch.setattr("oikko_email.pipeline.runner.CHUNK", 2)
    emails = "email\nknown@fixture.example.org\nmissing@fixture.example.org\n"
    emails += "greylist@fixture.example.org\nx@catchall.example.org\nnot-an-email\n"
    imported = (await client.post("/api/v1/imports", content=emails.encode(), headers=ALPHA)).json()
    job = (
        await client.post(
            "/api/v1/list-jobs",
            json={"import_id": imported["import_id"], "job_type": "verify"},
            headers=ALPHA,
        )
    ).json()
    lists = ListStore(store)

    # Simulate a worker that dies after the first chunk.
    claimed = lists.claim("crashing")
    from oikko_email.ingest import read_table, records
    from oikko_email.pipeline.runner import handle_chunk, mapping_from_job

    table = read_table(claimed["content"])
    recs = list(records(table, mapping_from_job(table.columns, claimed["mapping"])))
    first = handle_chunk("verify", recs[:2], services.verifier("svc-alpha"), None, [])
    lists.checkpoint(
        claimed,
        "processing",
        [(i, recs[i].source_row, s, r) for i, (s, r) in enumerate(first)],
        2,
    )
    with store.connect() as connection:
        connection.execute(
            "UPDATE list_jobs SET lease_until = now() - interval '1 minute' WHERE id = %s",
            (claimed["id"],),
        )
    drain(store, services)
    state = (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).json()
    assert state["processed"] == 5
    assert state["status"] == "retry_wait" and state["stage"] == "retrying"
    assert state["counts"] == {"valid": 1, "invalid": 2, "unknown": 1, "risky": 1}

    # Make the retry due now; the greylisted row stays unknown after both rounds.
    for _ in range(2):
        with store.connect() as connection:
            connection.execute("UPDATE list_jobs SET retry_at = now() WHERE id = %s", (job["id"],))
        drain(store, services)
    final = (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).json()
    assert final["status"] == "completed" and final["retry_round"] == 2
    listed = (await client.get("/api/v1/list-jobs", headers=ALPHA)).json()
    assert listed[0]["id"] == job["id"]


@pytest.mark.anyio
async def test_cancel_and_delete(client, store, services):
    imported = (
        await client.post("/api/v1/imports", content=b"a@fixture.example.org\n", headers=ALPHA)
    ).json()
    job = (
        await client.post(
            "/api/v1/list-jobs",
            json={"import_id": imported["import_id"], "job_type": "verify"},
            headers=ALPHA,
        )
    ).json()
    assert (
        await client.post(f"/api/v1/list-jobs/{job['id']}/cancel", headers=ALPHA)
    ).status_code == 204
    drain(store, services)
    state = (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).json()
    assert state["status"] == "cancelled" and state["processed"] == 0
    assert (await client.delete(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).status_code == 204
    assert (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).status_code == 404
