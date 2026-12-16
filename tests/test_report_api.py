import json

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.api.reports import import_report


@pytest.fixture
def anyio_backend():
    return "asyncio"


PASSWORD = "test-password-only-for-fixtures"


@pytest.fixture
def report_client(tmp_path):
    source = tmp_path / "report.jsonl"
    database = tmp_path / "report.sqlite3"
    records = [
        {
            "source_row": number,
            "original_email": f"+example{number}@example.org"
            if number != 4
            else "δοκιμή@example.org",
            "normalized_email": f"+example{number}@example.org",
            "verification_status": "UNKNOWN",
            "campaign_decision": "REVIEW",
            "recommended_action": "REVIEW",
            "reason_codes": ["SYNTAX_OK", "MAILBOX_UNCHECKED"],
            "campaign_rules_version": "test",
            "sender_risk_score": {2: 55, 3: 80}.get(number),
            "mailbox_confidence_score": {2: 30, 4: 30}.get(number),
        }
        for number in (2, 3, 4)
    ]
    source.write_text("\n".join(map(json.dumps, records)))
    import_report(source, database)
    return ASGITransport(app=create_app(database, password=PASSWORD))


@pytest.mark.anyio
async def test_report_auth_and_readiness(report_client):
    async with AsyncClient(transport=report_client, base_url="http://test") as client:
        assert (await client.get("/readyz")).status_code == 204
        denied = await client.get("/api/v1/report")
        assert denied.status_code == 401
        assert denied.headers["cache-control"] == "no-store"
        response = await client.get("/api/v1/report", auth=("oikko", PASSWORD))
        assert response.json() == {
            "total": 3,
            "decisions": {"TARGET": 0, "REVIEW": 3, "REJECT": 0},
            "evidence": {"syntax": 3, "routing": 0, "mailbox": 0, "suppressed": 0},
        }


@pytest.mark.anyio
async def test_report_pagination_filters_and_export(report_client):
    async with AsyncClient(transport=report_client, base_url="http://test") as client:
        auth = ("oikko", PASSWORD)
        response = await client.get(
            "/api/v1/report/rows?decision=REVIEW&status=UNKNOWN&page=2&size=1", auth=auth
        )
        assert response.json()["total"] == 3
        assert response.json()["rows"][0]["source_row"] == 3
        response = await client.get("/api/v1/report/rows?q=example3", auth=auth)
        assert response.json()["total"] == 1
        assert (await client.get("/api/v1/report/rows?size=101", auth=auth)).status_code == 422
        exported = await client.get("/api/v1/report/export?decision=REVIEW", auth=auth)
        assert exported.status_code == 200
        assert "'+example2@example.org" in exported.text


@pytest.mark.anyio
async def test_report_score_filters_and_stable_sorting(report_client):
    async with AsyncClient(transport=report_client, base_url="http://test") as client:
        auth = ("oikko", PASSWORD)

        async def rows(query):
            response = await client.get(f"/api/v1/report/rows?{query}", auth=auth)
            assert response.status_code == 200
            payload = response.json()
            return payload["total"], [row["source_row"] for row in payload["rows"]]

        assert await rows("sort=risk_desc&size=2") == (3, [3, 2])
        assert await rows("sort=risk_desc&size=2&page=2") == (3, [4])
        assert await rows("sort=confidence_desc") == (3, [2, 4, 3])
        assert await rows("sort=source_desc") == (3, [4, 3, 2])
        assert await rows("min_risk=0") == (2, [2, 3])
        assert await rows("min_risk=60&decision=REVIEW&status=UNKNOWN") == (1, [3])
        assert await rows("min_risk=60&q=example2") == (0, [])
        response = await client.get("/api/v1/report/rows", params={"q": " ΔΟΚΙΜΉ "}, auth=auth)
        assert [row["source_row"] for row in response.json()["rows"]] == [4]
        assert (await client.get("/api/v1/report/rows?min_risk=101", auth=auth)).status_code == 422
        assert (await client.get("/api/v1/report/rows?sort=unknown", auth=auth)).status_code == 422


@pytest.mark.anyio
async def test_stream_lifetime_holds_capacity():
    import asyncio

    from oikko_email.api.middleware import ReportRequestMiddleware

    entered = asyncio.Event()
    finish = asyncio.Event()

    async def slow_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        entered.set()
        await finish.wait()
        await send({"type": "http.response.body", "body": b"ok"})

    transport = ASGITransport(app=ReportRequestMiddleware(slow_app, limit=1))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        running = asyncio.create_task(client.get("/api/v1/report/export"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            busy = await asyncio.wait_for(client.get("/api/v1/report/rows"), timeout=2)
            assert busy.status_code == 503
            assert busy.headers["retry-after"] == "2"
            assert busy.json()["request_id"] == busy.headers["x-request-id"]
        finally:
            finish.set()
            response = await asyncio.wait_for(running, timeout=2)
        assert response.status_code == 200
        assert (await client.get("/api/v1/report/rows")).status_code == 200
