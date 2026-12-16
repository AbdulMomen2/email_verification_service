import asyncio
import csv
import hashlib
import io
import os
import time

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
            " TRUNCATE suppression, lookup_requests, verification_attempts, provider_canaries;"
            " TRUNCATE verifier_domains, finder_domain_patterns;"
            " DELETE FROM app_suppressions WHERE tenant LIKE 'svc-%%';"
            " DELETE FROM service_usage WHERE tenant LIKE 'svc-%%';"
            " TRUNCATE credit_accounts, credit_ledger, credit_emails, credit_holds, shared_answers,"
            " workspace_limits, workspace_leads"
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
        "credits": 2,  # the verified email and the found one; every other answer is free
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
    monkeypatch.setattr("oikko_email.pipeline.runner.BATCH", 2)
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

    # A worker that dies with a batch in its hands: the batch is due again later.
    from oikko_email.pipeline.queue import TaskQueue
    from oikko_email.pipeline.runner import _prepare_next

    queue = TaskQueue(store)
    assert _prepare_next(queue, services)
    dead = queue.claim(2)
    assert len(dead.tasks) == 2
    drain(store, services)
    with store.connect() as connection:
        left = connection.execute("SELECT count(*) AS n FROM row_tasks WHERE checks = 0").fetchone()
        assert left["n"] == 2
        connection.execute("UPDATE row_tasks SET due_at = now() WHERE leased_by IS NOT NULL")
        connection.execute("UPDATE list_jobs SET ready_at = now() WHERE status = 'running'")
    drain(store, services)
    state = (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).json()
    assert state["processed"] == 5
    assert state["status"] == "retry_wait" and state["stage"] == "retrying"
    assert state["counts"] == {"valid": 1, "invalid": 2, "unknown": 1, "risky": 1}

    # A retry that is still greylisted waits longer; after 24 h the row settles as unknown.
    def make_due(first_checked: str) -> None:
        with store.connect() as connection:
            connection.execute(
                "UPDATE row_tasks SET due_at = now(), first_at = now() - %s::interval"
                " WHERE job_id = %s",
                (first_checked, job["id"]),
            )
            connection.execute("UPDATE list_jobs SET ready_at = now() WHERE id = %s", (job["id"],))

    make_due("10 minutes")
    drain(store, services)
    waiting = (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).json()
    assert waiting["status"] == "retry_wait" and waiting["waiting"] == 1
    make_due("24 hours")
    drain(store, services)
    final = (await client.get(f"/api/v1/list-jobs/{job['id']}", headers=ALPHA)).json()
    assert final["status"] == "completed" and final["waiting"] == 0
    assert final["counts"] == state["counts"]  # never turned into invalid (R2)
    rows = (await client.get(f"/api/v1/list-jobs/{job['id']}/rows", headers=ALPHA)).json()["rows"]
    assert all(row["result"]["final"] for row in rows)
    usage = (await client.get("/api/v1/usage", headers=ALPHA)).json()["totals"]
    assert usage["verifications"] == 5  # each row once; retries are not new requests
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


@pytest.mark.anyio
async def test_unfinished_lookup_is_completed_in_the_background(client, store, services):
    body = {"email": "greylist@fixture.example.org"}
    first = (await client.post("/api/v1/verify", json=body, headers=ALPHA)).json()["result"]
    assert (first["status"], first["final"]) == ("unknown", False)
    path = f"/api/v1/lookups/{first['request_id']}"
    pending = (await client.get(path, headers=ALPHA)).json()
    assert pending["status"] == "pending" and pending["next_check_at"]
    assert (await client.get(path, headers=BETA)).status_code == 404

    lookups = services.lookups()
    assert not lookups.run_due()  # not due yet
    with store.connect() as connection:
        connection.execute(
            "UPDATE lookup_requests SET retry_at = now(), created_at = now() - interval '24 hours'"
        )
    assert lookups.run_due()
    done = (await client.get(path, headers=ALPHA)).json()
    assert done["status"] == "done" and done["next_check_at"] is None
    assert done["result"]["status"] == "unknown" and done["result"]["final"]
    usage = (await client.get("/api/v1/usage", headers=ALPHA)).json()["totals"]
    assert usage["verifications"] == 1 and not usage.get("credits")

    history = await client.post("/api/v1/verify/history", json=body, headers=ALPHA)
    assert [item["attempt"] for item in history.json()["attempts"]] == [2, 1]
    assert history.json()["attempts"][0]["smtp_code"] == 451
    other = await client.post("/api/v1/verify/history", json=body, headers=BETA)
    assert other.json()["attempts"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["verify", "find"])
async def test_slow_server_answers_within_the_budget(client, services, kind):
    lookups = services.lookups()
    lookups.budget_s = 0.2
    services.fixture.delay_s = 0.6
    body = (
        {"email": "known@fixture.example.org"}
        if kind == "verify"
        else {"person": {"full_name": "Jane Doe", "domain": "fixture.example.org"}}
    )
    started = time.monotonic()
    first = (await client.post(f"/api/v1/{kind}", json=body, headers=ALPHA)).json()["result"]
    assert time.monotonic() - started < 0.6
    assert (first["status"], first["sub_status"], first["final"]) == ("unknown", "timeout", False)
    assert not first["billable"]
    for _ in range(100):
        current = (await client.get(f"/api/v1/lookups/{first['request_id']}", headers=ALPHA)).json()
        if current["status"] == "done":
            break
        await asyncio.sleep(0.05)
    assert current["result"]["status"] == "valid" and current["result"]["final"]
    assert current["result"]["request_id"] == first["request_id"]
    await asyncio.sleep(0.1)
    usage = (await client.get("/api/v1/usage", headers=ALPHA)).json()["totals"]
    assert usage["credits"] == 1
    if kind == "verify":
        # API-1: a cached answer is immediate and final, however slow the server is.
        again = (await client.post("/api/v1/verify", json=body, headers=ALPHA)).json()["result"]
        assert again["from_cache"] and again["final"]


@pytest.mark.anyio
async def test_pre_send_rechecks_old_verdicts_without_billing_twice(client, store):
    body = {"email": "known@fixture.example.org"}
    await client.post("/api/v1/verify", json=body, headers=ALPHA)
    with store.connect() as connection:
        connection.execute(
            "UPDATE verifier_results SET result = jsonb_set(result, '{verified_at}',"
            " to_jsonb((now() - interval '10 days')::text)) WHERE tenant = 'svc-alpha'"
        )
        connection.execute("TRUNCATE shared_answers")
    cached = (await client.post("/api/v1/verify", json=body, headers=ALPHA)).json()["result"]
    assert cached["from_cache"]
    fresh = (
        await client.post("/api/v1/verify", json={**body, "pre_send": True}, headers=ALPHA)
    ).json()["result"]
    assert not fresh["from_cache"] and fresh["status"] == "valid" and not fresh["billable"]
    bad = await client.post("/api/v1/verify", json={**body, "max_age_days": -1}, headers=ALPHA)
    assert bad.status_code == 422


@pytest.mark.anyio
async def test_suppressed_people_are_never_returned_or_exported(client, store, services):
    content = b"name,domain\nJane Doe,fixture.example.org\nJohn Doe,people.example.org\n"
    imported = (await client.post("/api/v1/imports", content=content, headers=ALPHA)).json()
    job = (
        await client.post(
            "/api/v1/list-jobs",
            json={"import_id": imported["import_id"], "job_type": "find"},
            headers=ALPHA,
        )
    ).json()
    drain(store, services)
    # Another workspace reports the opt-out; it applies everywhere.
    added = await client.post(
        "/api/v1/suppressions",
        json={"emails": ["Jane.Doe@fixture.example.org", "nope"], "reason": "opt_out"},
        headers=BETA,
    )
    assert added.json() == {"added": 1, "already_present": 0, "invalid": 1}

    path = f"/api/v1/list-jobs/{job['id']}"
    rows = (await client.get(f"{path}/rows", headers=ALPHA)).text
    everything = (await client.get(f"{path}/export", headers=ALPHA)).text
    valid = await client.get(f"{path}/export", params={"status": "valid"}, headers=ALPHA)
    for text in (rows, everything, valid.text):
        assert "jane.doe@" not in text and "jdoe@people.example.org" in text
    assert "do_not_mail" in everything and "Jane Doe" in everything  # source row is kept
    assert "Jane Doe" not in valid.text

    found = await client.post(
        "/api/v1/find",
        json={"person": {"full_name": "Jane Doe", "domain": "fixture.example.org"}},
        headers=ALPHA,
    )
    assert found.json()["result"]["status"] == "do_not_mail"
    assert "jane.doe" not in found.text
    verified = await client.post(
        "/api/v1/verify", json={"email": "jane.doe@fixture.example.org"}, headers=ALPHA
    )
    assert verified.json()["result"]["sub_status"] == "suppressed"


@pytest.mark.anyio
async def test_cancel_stops_a_job_that_waits_for_retries(client, store, services):
    imported = (
        await client.post(
            "/api/v1/imports", content=b"greylist@fixture.example.org\n", headers=ALPHA
        )
    ).json()
    job = (
        await client.post(
            "/api/v1/list-jobs",
            json={"import_id": imported["import_id"], "job_type": "verify", "pre_send": True},
            headers=ALPHA,
        )
    ).json()
    assert job["options"] == {"max_age_days": 7}
    drain(store, services)
    path = f"/api/v1/list-jobs/{job['id']}"
    assert (await client.get(path, headers=ALPHA)).json()["status"] == "retry_wait"
    assert (await client.post(f"{path}/cancel", headers=ALPHA)).status_code == 204
    assert (await client.get(path, headers=ALPHA)).json()["status"] == "cancelled"


@pytest.mark.anyio
async def test_lookups_are_kept_searched_exported_and_deleted(client):
    for email in ("known@fixture.example.org", "missing@fixture.example.org", "bad"):
        await client.post("/api/v1/verify", json={"email": email}, headers=ALPHA)
    await client.post(
        "/api/v1/find",
        json={"person": {"full_name": "Jane Doe", "domain": "fixture.example.org"}},
        headers=ALPHA,
    )

    async def listed(headers=ALPHA, **params):
        response = await client.get("/api/v1/lookups", params=params, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    page = await listed(kind="verify")
    assert page["total"] == 3
    assert page["lookups"][0]["query"] == {"email": "bad"}
    assert (await listed(kind="verify", status="valid"))["total"] == 1
    assert (await listed(kind="verify", q="KNOWN@"))["total"] == 1
    assert (await listed(kind="verify", q="%"))["total"] == 0  # matched literally
    assert (await listed(kind="find", q="jane"))["lookups"][0]["result"]["status"] == "valid"
    assert (await listed(BETA, kind="verify"))["total"] == 0

    ids = [item["request_id"] for item in page["lookups"][:2]]
    export = await client.get(
        "/api/v1/lookups/export", params={"kind": "verify", "ids": ",".join(ids)}, headers=ALPHA
    )
    assert [row["email"] for row in csv.DictReader(io.StringIO(export.text))] == [
        "bad",
        "missing@fixture.example.org",
    ]
    removed = await client.post("/api/v1/lookups/delete", json={"ids": ids}, headers=BETA)
    assert removed.json() == {"deleted": 0}
    removed = await client.post("/api/v1/lookups/delete", json={"ids": ids}, headers=ALPHA)
    assert removed.json() == {"deleted": 2}
    assert (await listed(kind="verify"))["total"] == 1


@pytest.mark.anyio
async def test_job_rows_are_searched_renamed_and_resumed(client, store, services):
    content = b"Email,City\nknown@fixture.example.org,Austin\nblocked@fixture.example.org,Boise\n"
    imported = (await client.post("/api/v1/imports", content=content, headers=ALPHA)).json()
    body = {"import_id": imported["import_id"], "job_type": "verify"}
    job = (await client.post("/api/v1/list-jobs", json=body, headers=ALPHA)).json()
    path = f"/api/v1/list-jobs/{job['id']}"

    await client.post(f"{path}/cancel", headers=ALPHA)
    assert (await client.post(f"{path}/resume", headers=BETA)).status_code == 404
    assert (await client.post(f"{path}/resume", headers=ALPHA)).json()["status"] == "queued"
    drain(store, services)
    assert (await client.get(path, headers=ALPHA)).json()["status"] == "completed"

    found = (await client.get(f"{path}/rows", params={"q": "boise"}, headers=ALPHA)).json()
    assert found["total"] == 1 and found["rows"][0]["status"] == "unknown"
    ranked = await client.get(f"{path}/rows", params={"sort": "-confidence"}, headers=ALPHA)
    assert [row["status"] for row in ranked.json()["rows"]] == ["valid", "unknown"]
    export = await client.get(f"{path}/export", params={"rows": "1"}, headers=ALPHA)
    assert [row["City"] for row in csv.DictReader(io.StringIO(export.text))] == ["Boise"]

    renamed = await client.patch(path, json={"name": " Spring "}, headers=ALPHA)
    assert renamed.json()["name"] == "Spring"
    assert (await client.patch(path, json={"name": "x"}, headers=BETA)).status_code == 404

    # The unknown row is checked again; the valid one is left alone.
    before = len(services.fixture.rcpts)
    assert (await client.post(f"{path}/resume", headers=ALPHA)).json()["status"] == "running"
    drain(store, services)
    assert "known@fixture.example.org" not in services.fixture.rcpts[before:]
    assert "blocked@fixture.example.org" in services.fixture.rcpts[before:]
    with store.connect() as connection:
        connection.execute("DELETE FROM list_job_rows WHERE status = 'unknown'")
    assert (await client.post(f"{path}/resume", headers=ALPHA)).status_code == 409


@pytest.mark.anyio
async def test_results_are_filtered_sorted_counted_and_blocked_together(client, store, services):
    emails = ["known", "missing", "blocked"]
    rows = "".join(
        f"{name}@fixture.example.org,{city}\n" for name, city in zip(emails, "CBA", strict=True)
    )
    content = (
        b"Email,City\n" + rows.encode() + b"owner@m365.example.org,\nx@catchall.example.org,D\n"
    )
    imported = (await client.post("/api/v1/imports", content=content, headers=ALPHA)).json()
    body = {"import_id": imported["import_id"], "job_type": "verify"}
    job = (await client.post("/api/v1/list-jobs", json=body, headers=ALPHA)).json()
    drain(store, services)
    path = f"/api/v1/list-jobs/{job['id']}"

    async def cities(**params):
        page = (await client.get(f"{path}/rows", params=params, headers=ALPHA)).json()
        assert page["total"] == len(page["rows"])
        return [row["result"]["input"][1] for row in page["rows"]]

    assert await cities(sort="column:1") == ["A", "B", "C", "D", ""]  # empty cells last
    assert await cities(sort="-column:1") == ["D", "C", "B", "A", ""]
    assert await cities(status="valid,unknown", sort="email") == ["A", "C", ""]
    assert await cities(provider="google") == [] and len(await cities(days=1)) == 5
    for sort in ("status; DROP TABLE list_jobs", "column:x", "result", "column:1)--"):
        bad = await client.get(f"{path}/rows", params={"sort": sort}, headers=ALPHA)
        assert bad.status_code == 422, sort

    facets = (await client.get(f"{path}/facets", params={"status": "valid"}, headers=ALPHA)).json()
    assert facets["status"] == {"valid": 2, "invalid": 1, "unknown": 1, "risky": 1}
    assert facets["provider"] == {"self_hosted": 2} and facets["gateway"] == {"none": 2}
    assert (await client.get(f"{path}/facets", headers=BETA)).status_code == 404

    chosen = {"matching": {"status": "valid"}}
    assert (await client.post(f"{path}/block", json=chosen, headers=BETA)).status_code == 404
    assert (await client.post(f"{path}/block", json={}, headers=ALPHA)).status_code == 422
    done = (await client.post(f"{path}/block", json=chosen, headers=ALPHA)).json()
    assert done == {"added": 2, "already_present": 0, "invalid": 0}
    shown = (await client.get(f"{path}/rows", headers=ALPHA)).json()["rows"]
    assert [row["status"] for row in shown].count("do_not_mail") == 2
    facets = (await client.get(f"{path}/facets", headers=ALPHA)).json()["status"]
    assert facets == {"do_not_mail": 2, "invalid": 1, "unknown": 1, "risky": 1}

    for email in ("known@fixture.example.org", "missing@fixture.example.org"):
        await client.post("/api/v1/verify", json={"email": email}, headers=BETA)
    counts = await client.get("/api/v1/lookups/facets", params={"kind": "verify"}, headers=BETA)
    assert counts.json()["status"] == {"valid": 1, "invalid": 1}  # blocked only for alpha
    everything = {"kind": "verify", "matching": {"status": "invalid"}}
    for headers, deleted in ((ALPHA, 0), (BETA, 1)):
        reply = await client.post("/api/v1/lookups/delete", json=everything, headers=headers)
        assert reply.json() == {"deleted": deleted}
    unsafe = await client.post("/api/v1/lookups/delete", json={"matching": {}}, headers=BETA)
    assert unsafe.status_code == 422
