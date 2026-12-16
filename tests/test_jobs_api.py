import hashlib
import os

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.worker import run_once

ALPHA = {"Authorization": "Bearer fixture-alpha"}
BETA = {"Authorization": "Bearer fixture-beta"}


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


@pytest.mark.anyio
async def test_job_upload_worker_results_export_and_tenant_isolation(store):
    tenants = {
        hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha",
        hashlib.sha256(b"fixture-beta").hexdigest(): "beta",
    }
    app = create_app(jobs=store, tenants=tenants)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/readyz")).status_code == 204
        assert (await client.get("/api/v1/jobs")).status_code == 401
        profiles = await client.get("/api/v1/jobs/profiles", headers=ALPHA)
        assert {profile["name"] for profile in profiles.json()} == {
            "conservative",
            "business-roles",
            "logistics-outreach",
        }
        inspected = await client.post(
            "/api/v1/jobs/inspect", headers=ALPHA, json={"email": "sales@example.org"}
        )
        assert inspected.json()["email_type"] == "DEPARTMENT_ROLE"
        assert inspected.json()["verification_status"] == "UNKNOWN"
        headers = {**ALPHA, "Idempotency-Key": "stage2-test", "Content-Type": "text/csv"}
        content = b"Official Business Email,private\na@example.org,excluded\nbroken,excluded\n"
        created = await client.post("/api/v1/jobs", headers=headers, content=content)
        assert created.status_code == 202
        location = created.headers["location"]
        replay = await client.post("/api/v1/jobs", headers=headers, content=content)
        assert replay.json()["id"] == created.json()["id"]
        conflict = await client.post(
            "/api/v1/jobs", headers=headers, content=content.replace(b"broken", b"another")
        )
        assert conflict.status_code == 409
        assert (await client.get(location, headers=BETA)).status_code == 404
        assert (await client.get("/api/v1/jobs", headers=BETA)).json() == []
        assert (await client.get(f"{location}/results", headers=ALPHA)).status_code == 409

        abandoned = store.claim()
        assert b"excluded" not in abandoned["input_csv"]
        with store.connect() as connection:
            connection.execute(
                "UPDATE verification_jobs SET lease_until = now() WHERE id = %s",
                (abandoned["id"],),
            )
        assert run_once(store)
        store.fail(abandoned, "STALE_FAILURE", retryable=False)
        status = (await client.get(location, headers=ALPHA)).json()
        assert status["attempts"] == 2
        assert status["state"] == "COMPLETED"
        assert status["counts"] == {"full": 2, "targets": 0, "review": 1, "rejected": 1}
        assert (await client.get(f"{location}/evidence", headers=ALPHA)).json() == {
            "processed_rows": 2,
            "syntax_accepted": 1,
            "routed": 0,
            "dns_inconclusive": 0,
            "mailbox_confirmed": 0,
            "mailbox_unchecked": 2,
        }
        assert (await client.get(f"{location}/evidence", headers=BETA)).status_code == 404
        assert (await client.get(f"{location}/rows/2", headers=BETA)).status_code == 404
        assert (await client.get(f"{location}/rows/1", headers=ALPHA)).status_code == 422
        assert (await client.get(f"{location}/rows/4", headers=ALPHA)).status_code == 404

        first = (await client.get(f"{location}/results?size=1", headers=ALPHA)).json()
        assert first["rows"][0]["campaign_decision"] == "REVIEW"
        assert (await client.get(f"{location}/rows/2", headers=ALPHA)).json() == first["rows"][0]
        second = await client.get(f"{location}/results?after={first['next_after']}", headers=ALPHA)
        assert second.json()["rows"][0]["campaign_decision"] == "REJECT"
        assert (await client.get(f"{location}/exports/full", headers=BETA)).status_code == 404
        export = await client.get(f"{location}/exports/rejected", headers=ALPHA)
        assert export.status_code == 200 and "broken" in export.text
        assert "excluded" not in export.text
        assert (await client.delete(location, headers=BETA)).status_code == 404
        assert (await client.delete(location, headers=ALPHA)).status_code == 204
        assert (await client.get(location, headers=ALPHA)).status_code == 404


@pytest.mark.anyio
async def test_expiry_hides_jobs_and_purge_resumes_after_locked_rows(store):
    tenants = {hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"}
    app = create_app(jobs=store, tenants=tenants)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        inspection = await client.post(
            "/api/v1/jobs/inspect", headers=ALPHA, json={"email": "Contact+Tag@hotmial.com"}
        )
        assert inspection.json()["did_you_mean"] == "Contact+Tag@hotmail.com"
        headers = {**ALPHA, "Idempotency-Key": "expiry-test", "Content-Type": "text/csv"}
        content = b"Official Business Email\nContact+Tag@hotmial.com\n"
        created = await client.post("/api/v1/jobs", headers=headers, content=content)
        url = created.headers["location"]
        job_id = created.json()["id"]
        assert created.json()["expires_at"] is not None
        assert run_once(store)
        before = await client.get(f"{url}/results", headers=ALPHA)
        assert before.json()["rows"][0]["did_you_mean"] == "Contact+Tag@hotmail.com"
        with store.connect() as connection:
            connection.execute(
                "UPDATE verification_jobs SET expires_at = now() WHERE id = %s", (job_id,)
            )
        assert (await client.get(url, headers=ALPHA)).status_code == 404
        assert (await client.get(f"{url}/exports/full", headers=ALPHA)).status_code == 404
        assert (
            await client.post("/api/v1/jobs", headers=headers, content=content)
        ).status_code == 410
        with store.connect() as locked:
            locked.execute("SELECT id FROM verification_jobs WHERE id = %s FOR UPDATE", (job_id,))
            assert store.purge_expired() == 0
        assert store.purge_expired() == 1
        assert store.purge_expired() == 0
        with store.connect() as connection:
            assert (
                connection.execute(
                    "SELECT id FROM verification_jobs WHERE id = %s", (job_id,)
                ).fetchone()
                is None
            )
            assert (
                connection.execute(
                    "SELECT source_row FROM verification_job_rows WHERE job_id = %s", (job_id,)
                ).fetchone()
                is None
            )


@pytest.mark.anyio
async def test_tenant_suppression_is_applied_to_inspection_and_worker(store, tmp_path, monkeypatch):
    monkeypatch.setenv("OIKKO_SUPPRESSION_DIR", str(tmp_path))
    policy = tmp_path / (hashlib.sha256(b"alpha").hexdigest() + ".csv")
    policy.write_text("scope,value\nEMAIL,blocked@example.org\n", encoding="utf-8")
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        checked = await client.post(
            "/api/v1/jobs/inspect", json={"email": "blocked@example.org"}, headers=ALPHA
        )
        assert "SUPPRESSED_EMAIL" in checked.json()["reason_codes"]
        uploaded = await client.post(
            "/api/v1/jobs",
            content=b"Official Business Email\nblocked@example.org\n",
            headers={**ALPHA, "Content-Type": "text/csv", "Idempotency-Key": "suppression"},
        )
        assert uploaded.status_code == 202
        url = uploaded.headers["location"]
        assert run_once(store)
        result = (await client.get(f"{url}/results", headers=ALPHA)).json()["rows"][0]
        assert result["campaign_decision"] == "REJECT"
        assert "SUPPRESSED_EMAIL" in result["reason_codes"]
        policy.unlink()
        assert (
            await client.post(
                "/api/v1/jobs/inspect", json={"email": "a@example.org"}, headers=ALPHA
            )
        ).status_code == 503
        assert (await client.delete(url, headers=ALPHA)).status_code == 204


@pytest.mark.anyio
async def test_dns_opt_in_is_persisted_and_returns_typed_evidence(store, monkeypatch):
    from oikko_email.verification.routing import MailRoute, RoutingEvidence, RoutingStatus

    routing = RoutingEvidence(
        RoutingStatus.MX_PRESENT, (MailRoute("mx.example.org.", 10, ("8.8.8.8",)),)
    )
    monkeypatch.setattr("oikko_email.api.jobs.make_lookup", lambda **_: lambda _: routing)
    monkeypatch.setattr("oikko_email.jobs.worker.make_lookup", lambda **_: lambda _: routing)
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        inspected = await client.post(
            "/api/v1/jobs/inspect?dns=true",
            json={"email": "δοκιμή@example.org"},
            headers=ALPHA,
        )
        assert inspected.json()["requires_smtputf8"] is True
        assert inspected.json()["dns"]["routes"][0]["addresses"] == ["8.8.8.8"]
        assert inspected.json()["verification_status"] == "UNKNOWN"
        headers = {**ALPHA, "Content-Type": "text/csv", "Idempotency-Key": "dns-opt-in"}
        sample = "Official Business Email\nδοκιμή@example.org\n".encode()
        uploaded = await client.post("/api/v1/jobs?dns=true", content=sample, headers=headers)
        assert uploaded.json()["dns_requested"] is True
        offline = await client.post("/api/v1/jobs", headers=headers, content=sample)
        assert offline.status_code == 409
        assert run_once(store)
        url = uploaded.headers["location"]
        result = (await client.get(f"{url}/results", headers=ALPHA)).json()["rows"][0]
        assert result["routing_status"] == "MX_PRESENT"
        assert result["requires_smtputf8"] is True
        export = await client.get(f"{url}/exports/full", headers=ALPHA)
        assert "requires_smtputf8,routing_status" in export.text
        assert (await client.delete(url, headers=ALPHA)).status_code == 204


@pytest.mark.anyio
async def test_mailbox_greylist_is_durable_deduplicated_and_visible(store):
    from oikko_email.jobs.mailbox_retries import FIXTURE_ROUTE, RetryStore
    from oikko_email.jobs.worker import run_fixture_retry
    from oikko_email.verification.local_smtp import fixture_server

    tenants = {
        hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha",
        hashlib.sha256(b"fixture-beta").hexdigest(): "beta",
    }
    app = create_app(jobs=store, tenants=tenants)
    headers = {**ALPHA, "Content-Type": "text/csv", "Idempotency-Key": "greylist"}
    sample = (
        b"Official Business Email\ngreylist@fixture.example.org\ngreylist@FIXTURE.EXAMPLE.ORG\n"
        b"full@fixture.example.org\n"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post("/api/v1/jobs", content=sample, headers=headers)
        url = created.headers["location"]
        with fixture_server(accept_after_greylist=True) as port:
            assert run_once(store, port)
            queued = (await client.get(f"{url}/retries", headers=ALPHA)).json()["rows"]
            retry = queued[0]
            assert len(queued) == 1
            assert retry["state"] == "PENDING" and retry["attempt"] == 0
            assert retry["last_code"] == "MAILBOX_GREYLISTED"
            evidence_before = (await client.get(f"{url}/evidence", headers=ALPHA)).json()
            assert evidence_before["routed"] == 3
            assert evidence_before["mailbox_confirmed"] == 0
            assert not run_fixture_retry(store, port)
            events_url = f"{url}/retries/{retry['id']}/events"
            assert (await client.get(events_url, headers=BETA)).status_code == 404
            with store.connect() as db:
                db.execute(
                    "UPDATE mailbox_retries SET due_at = now() WHERE id = %s", (retry["id"],)
                )
            stale = RetryStore(store).claim(FIXTURE_ROUTE)
            assert stale["attempt"] == 1
            with store.connect() as db:
                db.execute(
                    "UPDATE mailbox_retries SET lease_until = now() WHERE id = %s", (retry["id"],)
                )
            assert run_fixture_retry(store, port)
            assert not RetryStore(store).finish(stale, None, "STALE_ATTEMPT")
        timeline = (await client.get(events_url, headers=ALPHA)).json()
        assert [event["kind"] for event in timeline] == [
            "SCHEDULED",
            "CLAIMED",
            "LEASE_EXPIRED",
            "CLAIMED",
            "RESOLVED",
        ]
        row_statuses = (await client.get(f"{url}/results", headers=ALPHA)).json()["rows"]
        assert [row["mailbox_status"] for row in row_statuses] == [
            "MAILBOX_ACCEPTED",
            "MAILBOX_ACCEPTED",
            "MAILBOX_QUOTA_EXCEEDED",
        ]
        job = (await client.get(url, headers=ALPHA)).json()
        assert job["counts"] == {"full": 3, "targets": 1, "review": 1, "rejected": 0}
        eligible_url = f"{url}/pipeline/decision/rows?outcome=target&unique_targets=true"
        eligible = (await client.get(eligible_url, headers=ALPHA)).json()
        assert [row["source_row"] for row in eligible["rows"]] == [2]
        assert "normalized_email" not in eligible["rows"][0]
        assert (await client.get(f"{url}/evidence", headers=ALPHA)).json()["mailbox_confirmed"] == 2
        assert (await client.delete(url, headers=ALPHA)).status_code == 204


@pytest.mark.anyio
async def test_mailbox_retry_cancellation_and_attempt_limit(store):
    from oikko_email.jobs.mailbox_retries import DELAY_SECONDS
    from oikko_email.jobs.worker import run_fixture_retry
    from oikko_email.verification.local_smtp import fixture_server

    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for should_cancel in (True, False):
            created = await client.post(
                "/api/v1/jobs",
                content=b"Official Business Email\ngreylist@fixture.example.org\n",
                headers={
                    **ALPHA,
                    "Content-Type": "text/csv",
                    "Idempotency-Key": f"end-{should_cancel}",
                },
            )
            url = created.headers["location"]
            with fixture_server() as port:
                assert run_once(store, port)
                row = (await client.get(f"{url}/retries", headers=ALPHA)).json()["rows"][0]
                if should_cancel:
                    assert (
                        await client.post(f"{url}/retries/{row['id']}/cancel", headers=ALPHA)
                    ).status_code == 204
                else:
                    for _ in DELAY_SECONDS:
                        with store.connect() as db:
                            db.execute(
                                "UPDATE mailbox_retries SET due_at = now() WHERE id = %s",
                                (row["id"],),
                            )
                        assert run_fixture_retry(store, port)
                        assert not run_fixture_retry(store, port)
                current = (await client.get(f"{url}/retries", headers=ALPHA)).json()["rows"][0]
                assert current["state"] == ("CANCELLED" if should_cancel else "EXHAUSTED")
                result = (await client.get(f"{url}/results", headers=ALPHA)).json()["rows"][0]
                assert result["recommended_action"] == "REVIEW"
            assert (await client.delete(url, headers=ALPHA)).status_code == 204


@pytest.mark.anyio
async def test_calibration_api_requires_token_and_returns_versioned_aggregate(store):
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    sample = (
        b"case_id,cohort,score_model_version,sender_risk_score,risk_label,"
        b"mailbox_confidence_score,mailbox_label\n"
        b"opaque-example,synthetic,risk-heuristic-v1,0,benign,85,present\n"
    )
    path = "/api/v1/jobs/calibration?threshold=30"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(path, content=sample)).status_code == 401
        response = await client.post(
            path, headers={**ALPHA, "Content-Type": "text/csv"}, content=sample
        )
        assert response.status_code == 200
        assert "opaque-example" not in response.text
        body = response.json()
        assert body["evaluation_version"] == "score-evaluation-v1"
        assert body["groups"][0]["false_positive_count"] == 0
        assert body["groups"][0]["confidence_bins"][0]["observed_present_rate"] == 1


@pytest.mark.anyio
async def test_concurrent_bulk_replays_and_stale_worker_checkpoint(store, monkeypatch):
    import asyncio
    from uuid import UUID

    from oikko_email.jobs.bulk import BulkStore

    monkeypatch.setattr("oikko_email.jobs.bulk.PAGE_ROWS", 2)
    tenants = {
        hashlib.sha256(b"fixture-alpha").hexdigest(): "bulk-alpha",
        hashlib.sha256(b"fixture-beta").hexdigest(): "bulk-beta",
    }
    app = create_app(jobs=store, tenants=tenants)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        start = {**ALPHA, "Idempotency-Key": "chunked-1"}
        first, replay = await asyncio.gather(
            client.post("/api/v1/jobs/bulk", headers=start),
            client.post("/api/v1/jobs/bulk", headers=start),
        )
        assert first.status_code == replay.status_code == 201
        assert first.json()["id"] == replay.json()["id"]
        assert first.json()["state"] == "UPLOADING"
        assert store.claim() is None
        path = first.headers["location"]
        job_id = UUID(first.json()["id"])
        bulk_url = f"/api/v1/jobs/bulk/{job_id}"
        headers = {**ALPHA, "Content-Type": "text/csv"}
        chunk = b"email,name\na@example.org,secret\nbroken,private\n"
        assert (await client.put(f"{bulk_url}/chunks/1", headers=headers, content=chunk)).json()[
            "detail"
        ]["next_offset"] == 0
        left, right = await asyncio.gather(
            *(client.put(f"{bulk_url}/chunks/0", headers=headers, content=chunk) for _ in range(2))
        )
        assert left.status_code == right.status_code == 200
        assert {left.json()["replayed"], right.json()["replayed"]} == {False, True}
        assert left.json()["next_offset"] == right.json()["next_offset"] == 2
        assert (
            await client.put(f"{bulk_url}/chunks/0", headers=headers, content=b"email\nchanged\n")
        ).status_code == 409
        sealed = f"{bulk_url}/seal"
        assert (
            await client.put(sealed, headers=ALPHA, params={"expected_rows": 3})
        ).status_code == 409
        assert (
            await client.put(
                f"{bulk_url}/chunks/2", headers=headers, content=b"email\nc@example.org\n"
            )
        ).status_code == 200
        assert (
            await client.put(sealed, headers=BETA, params={"expected_rows": 3})
        ).status_code == 404
        for _ in range(2):
            assert (await client.put(sealed, headers=ALPHA, params={"expected_rows": 3})).json()[
                "state"
            ] == "QUEUED"
        original = BulkStore.checkpoint
        stale = []

        def interrupt(self, claimed, *args):
            written = original(self, claimed, *args)
            if written:
                stale.append((claimed, *args))
                with store.connect() as connection:
                    connection.execute(
                        "UPDATE verification_jobs SET lease_until = now() WHERE id = %s", (job_id,)
                    )
            return written

        with monkeypatch.context() as scope:
            scope.setattr(BulkStore, "checkpoint", interrupt)
            assert run_once(store)
        prefix = (await client.get(f"{path}/results/partial?size=1", headers=ALPHA)).json()
        assert prefix["state"] == "PROCESSING" and prefix["processed_rows"] == 2
        pipeline = (await client.get(f"{path}/pipeline", headers=ALPHA)).json()
        assert pipeline["processed_rows"] == 2 and pipeline["remaining_rows"] == 1
        assert prefix["resume_after"] == 2 and prefix["has_more"]
        assert prefix["rows"][0]["original_email"] == "a@example.org"
        assert (await client.get(f"{path}/results/partial", headers=BETA)).status_code == 404
        assert not original(BulkStore(store), *stale[0])
        assert run_once(store)
        final = (await client.get(f"{path}/results/partial?after=2", headers=ALPHA)).json()
        assert final["terminal"] and final["resume_after"] == 4
        assert [row["source_row"] for row in final["rows"]] == [3, 4]
        assert (await client.get(path, headers=ALPHA)).json()["counts"]["full"] == 3
        with store.connect() as connection:
            event = connection.execute(
                "SELECT payload FROM verification_webhook_events WHERE job_id = %s", (job_id,)
            ).fetchone()
            assert event["payload"]["state"] == "COMPLETED"
            assert "example.org" not in str(event)
        await client.delete(path, headers=ALPHA)


@pytest.mark.anyio
async def test_inspection_deadline_preserves_local_evidence_and_holds_capacity(store, monkeypatch):
    import asyncio
    from threading import Event
    from time import monotonic

    from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

    started, release = Event(), Event()
    monkeypatch.setenv("OIKKO_INSPECT_CONCURRENCY", "1")

    def blocked(_):
        started.set()
        assert release.wait(5)
        return RoutingEvidence(RoutingStatus.MX_PRESENT)

    monkeypatch.setattr("oikko_email.api.jobs.make_lookup", lambda **_: blocked)
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "budget"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        path = "/api/v1/jobs/inspect"
        email = {"email": "a@example.org"}
        assert (await client.post(path, headers=ALPHA, json=email)).is_success
        begin = monotonic()
        try:
            partial = await client.post(
                f"{path}?dns=true&deadline_ms=100", headers=ALPHA, json=email
            )
            assert monotonic() - begin < 0.5
            assert started.is_set()
            assert partial.json()["reason"] == "SYNTAX_OK"
            assert partial.json()["verification_status"] == "UNKNOWN"
            assert partial.json()["inspection_incomplete_reason"] == "DEADLINE_EXCEEDED"
            blocked_request = await client.post(path, headers=ALPHA, json=email)
            assert blocked_request.status_code == 503
            assert blocked_request.headers["Retry-After"] == "1"
            assert blocked_request.headers["X-Oikko-Concurrency-Limit"] == "16"
        finally:
            release.set()
        for _ in range(30):
            response = await client.post(path, headers=ALPHA, json=email)
            if response.is_success:
                break
            await asyncio.sleep(0.01)
        assert response.json()["inspection_partial"] is False
        limits = await client.get("/api/v1/jobs/limits", headers=ALPHA)
        assert limits.json()["inspection_concurrency_per_process"] == 1


@pytest.mark.anyio
async def test_pipeline_reconciles_outcomes_and_row_exports(store, tmp_path, monkeypatch):
    from oikko_email.verification.local_smtp import fixture_server
    from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

    monkeypatch.setenv("OIKKO_SUPPRESSION_DIR", str(tmp_path))
    filename = hashlib.sha256(b"alpha").hexdigest() + ".csv"
    (tmp_path / filename).write_text("scope,value\nEMAIL,skip@example.org\n", encoding="utf-8")
    monkeypatch.setattr(
        "oikko_email.jobs.worker.make_lookup",
        lambda **_: lambda _: RoutingEvidence(RoutingStatus.TIMEOUT),
    )
    tenants = {
        hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha",
        hashlib.sha256(b"fixture-beta").hexdigest(): "beta",
    }
    app = create_app(jobs=store, tenants=tenants)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        upload = await client.post(
            "/api/v1/jobs?email_column=email&dns=true",
            content=(
                b'email\nbroken\n""\nskip@example.org\n+tag@example.org\nknown@fixture.example.org\n'
                b"greylist@fixture.example.org\nknown@catchall.example.org\n"
            ),
            headers={**ALPHA, "Content-Type": "text/csv", "Idempotency-Key": "job-pipeline-check"},
        )
        path = upload.headers["location"] + "/pipeline"
        initial = (await client.get(path, headers=ALPHA)).json()
        assert initial["submitted_rows"] == initial["remaining_rows"] == 7
        assert initial["processed_rows"] == 0
        outcome_export = f"{path}/syntax/export?outcome=invalid"
        assert (await client.get(outcome_export, headers=ALPHA)).status_code == 409
        with fixture_server() as port:
            assert run_once(store, port)
        summary = (await client.get(path, headers=ALPHA)).json()
        assert summary["remaining_rows"] == 0 and summary["processed_rows"] == 7
        assert summary["campaign_rules_versions"] == ["conservative-v7"]
        assert summary["score_coverage"]["fit_explained"] == 5
        assert sum(item["count"] for item in summary["review_blockers"]) == next(
            item["count"]
            for stage in summary["stages"]
            if stage["key"] == "decision"
            for item in stage["outcomes"]
            if item["key"] == "review"
        )
        assert (await client.get(path, headers=BETA)).status_code == 404
        for stage in summary["stages"]:
            assert sum(value["count"] for value in stage["outcomes"]) == 7
            for outcome in stage["outcomes"]:
                result = await client.get(
                    f"{path}/{stage['key']}/rows", params={"outcome": outcome["key"]}, headers=ALPHA
                )
                assert len(result.json()["rows"]) == outcome["count"]
        assert {
            stage["key"]: {outcome["key"]: outcome["count"] for outcome in stage["outcomes"]}
            for stage in summary["stages"]
        }["mailbox"] == {
            "confirmed": 1,
            "not_found": 0,
            "catch_all": 1,
            "deferred": 1,
            "blocked": 0,
            "inconclusive": 0,
            "unchecked": 4,
        }
        scoped = await client.get(f"{path}/routing/rows?outcome=deferred", headers=ALPHA)
        row = scoped.json()["rows"][0]
        assert row["source_row"] == 5
        assert {"stage": "DNS and mail routing", "outcome": "DNS deferred"} in row["pipeline_path"]
        assert {"stage": "Campaign decision", "outcome": "Needs review"} in row["pipeline_path"]
        review = f"{path}/decision/rows?outcome=review&review_blocker=routing"
        filtered = (await client.get(review, headers=ALPHA)).json()["rows"]
        assert [record["source_row"] for record in filtered] == [5]
        assert filtered[0]["review_blocker"] == "routing"
        assert (await client.get(review, headers=BETA)).status_code == 404
        assert (
            await client.get(
                f"{path}/routing/rows?outcome=deferred&review_blocker=routing", headers=ALPHA
            )
        ).status_code == 422
        review_export = await client.get(
            f"{path}/decision/export?outcome=review&review_blocker=routing", headers=ALPHA
        )
        assert review_export.status_code == 200 and "'+tag@example.org" in review_export.text
        assert "greylist@fixture.example.org" not in review_export.text
        emitted = await client.get(f"{path}/routing/export?outcome=deferred", headers=ALPHA)
        assert emitted.status_code == 200 and "'+tag@example.org" in emitted.text
        assert (await client.get(outcome_export, headers=BETA)).status_code == 404
        assert (
            await client.get(f"{path}/routing/rows?outcome=invalid", headers=ALPHA)
        ).status_code == 422
        first = (
            await client.get(f"{path}/syntax/rows?outcome=accepted&size=1", headers=ALPHA)
        ).json()
        assert first["next_after"] == 4
        second = (
            await client.get(f"{path}/syntax/rows?outcome=accepted&size=1&after=4", headers=ALPHA)
        ).json()
        assert second["rows"][0]["source_row"] == 5
        await client.delete(upload.headers["location"], headers=ALPHA)


@pytest.mark.anyio
async def test_pipeline_api_reports_sanitized_failures_with_a_request_id(store, monkeypatch):
    from oikko_email.jobs.pipeline import PipelineStore

    def fail(*args):
        raise RuntimeError("sensitive fixture data")

    monkeypatch.setattr(PipelineStore, "summary", fail)
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/api/v1/jobs/00000000-0000-0000-0000-000000000001/pipeline", headers=ALPHA
        )
    assert response.status_code == 500
    assert response.json()["request_id"] == response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"
    assert "sensitive fixture data" not in response.text


@pytest.mark.anyio
async def test_standard_dns_job_checkpoints_resume_and_distinguish_incomplete_evidence(
    store, tmp_path, monkeypatch
):
    from collections import Counter
    from threading import Barrier, Event

    from oikko_email.jobs.bulk import BulkStore
    from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

    monkeypatch.setenv("OIKKO_SUPPRESSION_DIR", str(tmp_path))
    (tmp_path / (hashlib.sha256(b"alpha").hexdigest() + ".csv")).write_text(
        "scope,value\nEMAIL,stop@alpha.example.org\n"
    )
    monkeypatch.setattr("oikko_email.jobs.worker.DNS_ROWS_PER_WORKER", 2)
    resolve_together = Barrier(2)
    stopped = Event()
    queried = []

    def lookup(domain):
        queried.append(domain)
        if domain in {"alpha.example.org", "beta.example.org"}:
            resolve_together.wait(timeout=3)
        if domain == "late.example.org":
            return RoutingEvidence(RoutingStatus.TIMEOUT)
        if domain == "limit.example.org":
            return RoutingEvidence(RoutingStatus.BUDGET_EXHAUSTED, mx_truncated=True)
        return RoutingEvidence(RoutingStatus.MX_PRESENT)

    def make_dns_lookup(**options):
        assert options.get("job_budget") is None
        return lookup

    monkeypatch.setattr("oikko_email.jobs.worker.make_lookup", make_dns_lookup)
    sample = (
        b"email\nfirst@alpha.example.org\nsecond@alpha.example.org\n"
        b"first@beta.example.org\nstop@alpha.example.org\n"
        b"first@late.example.org\nfirst@limit.example.org\nfirst@new.example.org\n"
    )
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        uploaded = await client.post(
            "/api/v1/jobs?email_column=email&dns=true",
            content=sample,
            headers={**ALPHA, "Content-Type": "text/csv", "Idempotency-Key": "dns-checkpoint"},
        )
        assert uploaded.status_code == 202
        path = uploaded.headers["location"]
        with store.connect() as connection:
            connection.execute(
                "UPDATE verification_jobs SET submitted_rows = NULL WHERE id = %s",
                (uploaded.json()["id"],),
            )
        commit = BulkStore.checkpoint

        def stop_after_first_page(self, *args):
            committed = commit(self, *args)
            stopped.set()
            return committed

        with monkeypatch.context() as scope:
            scope.setattr(BulkStore, "checkpoint", stop_after_first_page)
            assert run_once(store, stopped=stopped, dns_workers=2)

        prefix = (await client.get(f"{path}/results/partial", headers=ALPHA)).json()
        assert prefix["state"] == "QUEUED"
        assert prefix["processed_rows"] == 4
        assert prefix["resume_after"] == 5
        assert [row["routing_status"] for row in prefix["rows"]] == ["MX_PRESENT"] * 3 + [None]
        assert Counter(queried) == {"alpha.example.org": 1, "beta.example.org": 1}

        assert run_once(store, dns_workers=2)
        final = (await client.get(f"{path}/results/partial?after=5", headers=ALPHA)).json()
        assert final["terminal"]
        assert [row["source_row"] for row in final["rows"]] == [6, 7, 8]
        assert [row["routing_status"] for row in final["rows"]] == [
            "DNS_TIMEOUT",
            "DNS_BUDGET_EXHAUSTED",
            "MX_PRESENT",
        ]
        assert all(row["mailbox_status"] == "MAILBOX_UNCHECKED" for row in final["rows"])
        summary = (await client.get(f"{path}/pipeline", headers=ALPHA)).json()
        routing = next(stage for stage in summary["stages"] if stage["key"] == "routing")
        assert {item["key"]: item["count"] for item in routing["outcomes"]} == {
            "routed": 4,
            "no_route": 0,
            "unusable": 0,
            "deferred": 1,
            "budget_exhausted": 0,
            "mx_limit": 1,
            "unchecked": 1,
        }
        assert (await client.delete(path, headers=ALPHA)).status_code == 204


@pytest.mark.anyio
async def test_target_export_rechecks_current_suppression(store, tmp_path, monkeypatch):
    """PRD M1 / P0-1: an opt-out added after completion removes the row at export."""
    import csv
    from io import StringIO

    from oikko_email.verification.local_smtp import fixture_server

    monkeypatch.setenv("OIKKO_SUPPRESSION_DIR", str(tmp_path))
    suppression = tmp_path / (hashlib.sha256(b"alpha").hexdigest() + ".csv")
    suppression.write_text("scope,value\n", encoding="utf-8")
    app = create_app(jobs=store, tenants={hashlib.sha256(b"fixture-alpha").hexdigest(): "alpha"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/api/v1/jobs",
            content=b"Official Business Email\nknown@fixture.example.org\n",
            headers={
                **ALPHA,
                "Content-Type": "text/csv",
                "Idempotency-Key": f"release-gate-{os.urandom(4).hex()}",
            },
        )
        url = created.headers["location"]
        with fixture_server() as port:
            assert run_once(store, port)

        def rows(response):
            assert response.status_code == 200
            return list(csv.DictReader(StringIO(response.text)))

        targets = rows(await client.get(f"{url}/exports/targets", headers=ALPHA))
        assert len(targets) == 1
        assert "normalized_email" not in targets[0]
        # Fixture evidence stays available for lab use but is never releasable.
        assert targets[0]["release_status"] == "HELD"
        assert targets[0]["release_reasons"] == "SYNTHETIC_EVIDENCE"
        pipeline = f"{url}/pipeline/decision/export?outcome=target"
        assert len(rows(await client.get(pipeline, headers=ALPHA))) == 1

        suppression.write_text("scope,value\nEMAIL,known@fixture.example.org\n", encoding="utf-8")
        assert rows(await client.get(f"{url}/exports/targets", headers=ALPHA)) == []
        assert rows(await client.get(pipeline, headers=ALPHA)) == []
        full = rows(await client.get(f"{url}/exports/full", headers=ALPHA))
        # History is preserved; the release decision is recorded separately.
        assert full[0]["campaign_decision"] == "TARGET"
        assert full[0]["mailbox_status"] == "MAILBOX_ACCEPTED"
        assert full[0]["release_reasons"] == "SYNTHETIC_EVIDENCE|SUPPRESSED_EMAIL"

        suppression.write_text("not,a,suppression,list\n", encoding="utf-8")
        assert (await client.get(f"{url}/exports/targets", headers=ALPHA)).status_code == 503
        assert (await client.get(pipeline, headers=ALPHA)).status_code == 503
        results = (await client.get(f"{url}/results", headers=ALPHA)).json()["rows"]
        assert "normalized_email" not in results[0]
