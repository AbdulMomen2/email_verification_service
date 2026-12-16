import hashlib
import json
import os

import pytest
from httpx import ASGITransport, AsyncClient
from mcp.shared.memory import create_connected_server_and_client_session

from oikko_email.mcp_server.backends import LocalBackend
from oikko_email.mcp_server.server import build_server
from oikko_email.pipeline.services import Services
from oikko_email.verification.smtp_fixture import running_fixture

TOOLS = {
    "verify_email", "verify_emails", "find_email", "find_emails", "check_domain",
    "start_list_job", "get_job", "get_job_rows", "probe_health", "get_usage", "get_lookup",
}  # fmt: skip


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def services():
    with running_fixture() as server:
        yield Services(None, fixture=server, web=False)


def payload(result):
    assert not result.isError, result.content
    return json.loads(result.content[0].text)


@pytest.mark.anyio
async def test_stdio_style_session_calls_every_tool(services):
    server = build_server(LocalBackend(services))
    async with create_connected_server_and_client_session(server) as session:
        tools = {tool.name for tool in (await session.list_tools()).tools}
        assert tools == TOOLS

        verified = payload(
            await session.call_tool("verify_email", {"email": "known@fixture.example.org"})
        )
        assert verified["status"] == "valid" and verified["steps"][-1].startswith("verdict")

        many = await session.call_tool(
            "verify_emails", {"emails": ["missing@fixture.example.org", "a@catchall.example.org"]}
        )
        assert [json.loads(item.text)["status"] for item in many.content] == [
            "invalid",
            "risky",
        ]

        found = payload(
            await session.call_tool(
                "find_email", {"full_name": "John Doe", "domain": "people.example.org"}
            )
        )
        assert (found["status"], found["email"]) == ("valid", "jdoe@people.example.org")
        assert found["billable"] and found["mail_domain"] == "people.example.org"

        nobody = payload(await session.call_tool("find_email", {"domain": "people.example.org"}))
        assert (nobody["status"], nobody["sub_status"]) == ("not_found", "person_required")

        people = await session.call_tool(
            "find_emails",
            {"people": [{"full_name": "Mary Major", "website": "catchall.example.org"}]},
        )
        assert json.loads(people.content[0].text)["status"] == "risky"

        domain = payload(
            await session.call_tool("check_domain", {"domain": "catchall.example.org"})
        )
        assert domain["catch_all"] is True

        job = payload(
            await session.call_tool(
                "start_list_job",
                {"csv_text": "Name,Site\nJane Doe,fixture.example.org\nBo Li,nowhere.example.org"},
            )
        )
        assert job["status"] == "completed" and job["job_type"] == "find"
        assert job["counts"] == {"valid": 1, "not_found": 1}
        assert payload(await session.call_tool("get_job", {"job_id": job["id"]}))["total"] == 2
        rows = payload(
            await session.call_tool("get_job_rows", {"job_id": job["id"], "status": "valid"})
        )
        assert [row["email"] for row in rows["rows"]] == ["jane.doe@fixture.example.org"]

        health = payload(await session.call_tool("probe_health", {}))
        assert health["mode"] == "fixture" and health["ready"]
        assert payload(await session.call_tool("get_usage", {}))["note"] == "no database"

        bad = await session.call_tool(
            "start_list_job", {"csv_text": "only,text\nx,y\n", "job_type": "verify"}
        )
        assert bad.isError


@pytest.mark.anyio
async def test_http_mount_requires_an_api_key():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    from oikko_email.api.app import create_app
    from oikko_email.jobs.store import JobStore

    store = JobStore(dsn)
    store.migrate()
    tenants = {hashlib.sha256(b"mcp-key").hexdigest(): "mcp-tenant"}
    with running_fixture() as smtp:
        services = Services(store, fixture=smtp, web=False)
        app = create_app(jobs=store, tenants=tenants, services=services)
        headers = {"Accept": "application/json, text/event-stream"}
        arguments = {"email": "known@fixture.example.org"}
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "verify_email", "arguments": arguments},
        }
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                denied = await client.post("/mcp/", json=request, headers=headers)
                assert denied.status_code == 401
                allowed = await client.post(
                    "/mcp/", json=request, headers={**headers, "Authorization": "Bearer mcp-key"}
                )
                assert allowed.status_code == 200, allowed.text
                result = allowed.json()["result"]
                assert json.loads(result["content"][0]["text"])["status"] == "valid"
