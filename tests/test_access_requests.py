"""The public request form: stored once per address, bots and bad input turned away."""

import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.store import JobStore
from oikko_email.saas.access_requests import AccessRequests

WEB = {"X-Oikko-Client": "web"}
URL = "/api/app/auth/request-access"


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
async def test_requests_from_the_site(store):
    email = f"Ask-{uuid.uuid4().hex[:8]}@oikko.example.org"
    transport = ASGITransport(app=create_app(jobs=store))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.post(URL, json={"email": email})).status_code == 403
        assert (await client.post(URL, headers=WEB, json={"email": "nope"})).status_code == 422
        bad_kind = await client.post(URL, headers=WEB, json={"email": email, "kind": "spam"})
        assert bad_kind.status_code == 422
        assert (await client.post(URL, headers=WEB, json={"email": email})).status_code == 201
        again = {"email": email, "note": "Second try"}
        assert (await client.post(URL, headers=WEB, json=again)).status_code == 201
        privacy = {"email": email, "kind": "privacy", "note": "Remove me"}
        assert (await client.post(URL, headers=WEB, json=privacy)).status_code == 201
        bot = {"email": f"bot-{uuid.uuid4().hex[:8]}@oikko.example.org", "website": "x"}
        assert (await client.post(URL, headers=WEB, json=bot)).status_code == 201

    requests = AccessRequests(store)
    mine = [item for item in requests.open() if item["email"] == email.lower()]
    assert {(item["kind"], item["note"]) for item in mine} == {
        ("access", "Second try"),
        ("privacy", "Remove me"),
    }
    assert not [item for item in requests.open() if item["email"] == bot["email"]]
    for item in mine:
        assert requests.done(item["id"])
    assert not requests.done(mine[0]["id"])
