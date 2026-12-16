import hashlib
import os
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.worker import run_once
from oikko_email.security.deployment import DeploymentPolicy
from oikko_email.security.evidence import SecurityRegister


@pytest.fixture
def anyio_backend():
    return "asyncio"


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_security_evidence_publication_assurance_boundaries_and_exercise():
    today = datetime.now(UTC).date()
    vendor = {
        "name": "Synthetic hosting",
        "purpose": "Host the staging database",
        "data_categories": ["Selected email"],
        "processing_regions": ["eu-example"],
        "terms_url": "https://example.org/terms",
        "reviewed_on": today,
        "approved_for_publication": True,
    }
    record = {"owner": "Security", "artifact_reference": "fixture-evidence"}
    register = SecurityRegister.model_validate(
        {
            "published_on": today,
            "vendors": [
                vendor,
                {**vendor, "name": "Private vendor", "approved_for_publication": False},
            ],
            "evidence": {
                "scope": {**record, "reviewed_on": today},
                "attestation": {
                    **record,
                    "reviewed_on": today,
                    "issued_on": today - timedelta(days=400),
                },
                "penetration_test": {**record, "reviewed_on": today},
                "baa": {**record, "reviewed_on": today},
                "inventory": {**record, "reviewed_on": today},
                "signed_terms": {**record, "reviewed_on": today},
            },
            "incident": {
                "owner_role": "Incident commander",
                "contact_reference": "internal runbook",
                "exercise_target_minutes": 15,
            },
        }
    )
    app = create_app(
        jobs=JobStore(""),
        tenants={digest("tenant-fixture"): "fixture"},
        security_register=register,
        security_credentials=frozenset({digest("operator-fixture")}),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        path = "/api/v1/security"
        denied = await client.get(f"{path}/status", headers=bearer("tenant-fixture"))
        assert denied.status_code == 401
        public = (await client.get(f"{path}/subprocessors")).json()
        assert [row["name"] for row in public["vendors"]] == ["Synthetic hosting"]
        assert "internal runbook" not in str(public)
        security = bearer("operator-fixture")
        response = await client.get(f"{path}/status", headers=security)
        assert response.headers["Cache-Control"] == "no-store"
        status = response.json()
        gates = {
            gate["key"]: gate["status"] for group in status["controls"] for gate in group["gates"]
        }
        assert gates["scope"] == gates["inventory"] == "reviewed"
        assert gates["attestation"] == "expired"
        assert (
            gates["penetration_test"] == gates["baa"] == gates["signed_terms"] == "pending_review"
        )
        assert gates["dpa"] == "missing"
        assert len(status["data_flows"]) == 7
        timestamps = {
            "awareness_at": "2026-11-28T07:00:00+06:00",
            "escalation_at": "2026-11-28T07:16:00+06:00",
        }
        assert (
            await client.post(f"{path}/tabletop", headers=bearer("tenant-fixture"), json=timestamps)
        ).status_code == 401
        timed = (await client.post(f"{path}/tabletop", headers=security, json=timestamps)).json()
        assert timed["exercise_only"] and not timed["within_exercise_target"]
        assert timed["elapsed_seconds"] == 960
        timestamps["escalation_at"] = "2026-11-28T01:15:00+00:00"
        assert (await client.post(f"{path}/tabletop", headers=security, json=timestamps)).json()[
            "within_exercise_target"
        ]
        timestamps["escalation_at"] = "2026-11-28T01:15"
        assert (
            await client.post(f"{path}/tabletop", headers=security, json=timestamps)
        ).status_code == 422


@pytest.mark.anyio
async def test_https_policy_ignores_untrusted_forwarded_headers():
    policy = DeploymentPolicy(require_https=True)
    app = create_app(deployment=policy)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.get(
            "/api/v1/security/subprocessors", headers={"X-Forwarded-Proto": "https"}
        )
        assert denied.status_code == 403
        assert "strict-transport-security" not in denied.headers
        assert (await client.get("/readyz")).status_code == 204
        permitted = await client.get("https://test/api/v1/security/subprocessors")
        assert permitted.headers["Strict-Transport-Security"] == "max-age=31536000"
        assert permitted.json() == {"published_on": None, "vendors": []}


def test_tls_requires_a_ca_and_tcp_and_overrides_weaker_dsn():
    policy = DeploymentPolicy(require_db_tls=True)
    with pytest.raises(ValueError):
        policy.database_options("host=/tmp")
    with pytest.raises(ValueError):
        policy.database_options("host=database.example.org")
    options = policy.database_options(
        "host=database.example.org sslmode=disable ssl_min_protocol_version=TLSv1.0 "
        "sslrootcert=/run/oikko/ca.pem"
    )
    assert options == {
        "sslmode": "verify-full",
        "ssl_min_protocol_version": "TLSv1.2",
        "gssencmode": "disable",
        "sslrootcert": "/run/oikko/ca.pem",
    }


@pytest.mark.anyio
async def test_operator_credential_rollover_and_retirement():
    old, new = "old-fixture", "new-fixture"
    for active, expected in (([old, new], (200, 200)), ([new], (401, 200))):
        app = create_app(security_credentials=frozenset(map(digest, active)))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            actual = []
            for token in (old, new):
                response = await client.get("/api/v1/security/status", headers=bearer(token))
                actual.append(response.status_code)
            assert tuple(actual) == expected


@pytest.fixture
def regional_store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    deployment = DeploymentPolicy(
        region="eu-fixture",
        tenant_regions={
            "eu-fixture": "eu-fixture",
            "peer-fixture": "eu-fixture",
            "us-fixture": "us-fixture",
        },
    )
    store = JobStore(dsn, deployment=deployment)
    store.migrate()
    try:
        yield store
    finally:
        with psycopg.connect(dsn) as connection:
            connection.execute("DELETE FROM oikko_deployment_region WHERE region = 'eu-fixture'")


@pytest.mark.anyio
async def test_database_and_job_admission_are_pinned_and_callbacks_are_scoped(regional_store):
    store = regional_store
    deployment = store.deployment
    dsn = store.dsn
    alternate = JobStore(dsn, deployment=DeploymentPolicy(region="us-fixture"))
    with pytest.raises(psycopg.OperationalError, match="region mismatch"):
        alternate.migrate()
    with pytest.raises(psycopg.OperationalError, match="region mismatch"), alternate.connect():
        pytest.fail("Borrowed a connection for the wrong region")
    with pytest.raises(psycopg.OperationalError, match="region mismatch"), JobStore(dsn).connect():
        pytest.fail("Borrowed a regional connection without a region")
    tenants = {digest(name): name for name in deployment.tenant_regions}
    app = create_app(jobs=store, tenants=tenants)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        prefix = "/api/v1/jobs"
        local = bearer("eu-fixture")
        foreign = bearer("us-fixture")
        assert (await client.get(f"{prefix}/limits", headers=foreign)).status_code == 403
        started = await client.post(
            f"{prefix}/bulk", headers={**local, "Idempotency-Key": "region"}
        )
        url = started.headers["Location"]
        job_id = started.json()["id"]
        base = f"{prefix}/bulk/{job_id}"
        assert (await client.get(f"{url}/callback", headers=local)).json() == {"event": None}
        assert (
            await client.put(
                f"{base}/chunks/0",
                headers={**local, "Content-Type": "text/csv"},
                content=b"email\nfixture@example.org\n",
            )
        ).status_code == 200
        assert (await client.put(f"{base}/seal?expected_rows=1", headers=local)).status_code == 200
        assert run_once(store)
        assert (await client.get(f"{url}/results/partial", headers=local)).json()[
            "state"
        ] == "COMPLETED"
        assert (
            await client.get(f"{url}/callback", headers=bearer("peer-fixture"))
        ).status_code == 404
        event = (await client.get(f"{url}/callback", headers=local)).json()["event"]
        assert event["attempts"] == 0 and event["outcome"] is None and event["id"]
        assert "fixture@example.org" not in str(event)
        await client.delete(url, headers=local)
