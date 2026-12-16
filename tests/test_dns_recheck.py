"""Domain-level DNS recheck (PRD R2.2) and the run operator summary. Synthetic data only."""

import os
import threading
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.dns_recheck import resolve_with_retries
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.worker import run_once
from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

WEB = {"X-Oikko-Client": "web"}
CSV_HEADERS = {**WEB, "Content-Type": "text/csv"}
TIMEOUT = RoutingEvidence(RoutingStatus.TIMEOUT)
MX = RoutingEvidence(RoutingStatus.MX_PRESENT)
NO_MAIL = RoutingEvidence(RoutingStatus.NO_MAIL_SERVER)


def test_transient_domain_recovers_after_backoff():
    calls = []
    delays = []

    def lookup(domain):
        calls.append(domain)
        return MX if calls.count(domain) == 2 else TIMEOUT

    results = resolve_with_retries(
        ["slow.example.org", "slow.example.org"], lookup, sleep=delays.append, jitter=lambda: 0
    )
    assert results == {"slow.example.org": (MX, 2)}
    assert calls == ["slow.example.org", "slow.example.org"]  # deduplicated by domain
    assert delays == [0.5]


def test_domain_is_exhausted_after_three_attempts_with_growing_delay():
    delays = []
    results = resolve_with_retries(
        ["down.example.org"], lambda _: TIMEOUT, sleep=delays.append, jitter=lambda: 0
    )
    assert results == {"down.example.org": (TIMEOUT, 3)}
    assert delays == [0.5, 1.0]


def test_concurrency_is_bounded():
    active = 0
    peak = 0
    lock = threading.Lock()
    gate = threading.Event()

    def lookup(domain):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        gate.wait(0.05)
        with lock:
            active -= 1
        return MX

    domains = [f"d{i}.example.org" for i in range(12)]
    assert len(resolve_with_retries(domains, lookup, concurrency=4)) == 12
    assert peak <= 4


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def store(monkeypatch):
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    monkeypatch.delenv("OIKKO_SUPPRESSION_DIR", raising=False)
    return JobStore(dsn)


@pytest.mark.anyio
async def test_recheck_recovers_transient_rows_and_never_requeries_stable_negatives(
    store, monkeypatch
):
    store.migrate()
    healthy = {"up": False}
    calls: list[str] = []

    def lookup(domain):
        calls.append(domain)
        if domain == "slow.example.org":
            return MX if healthy["up"] else TIMEOUT
        if domain == "nomail.example.org":
            return NO_MAIL
        return MX

    monkeypatch.setattr("oikko_email.jobs.worker.make_lookup", lambda **_: lookup)
    tag = uuid.uuid4().hex[:8]
    app = create_app(jobs=store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        await client.post(
            "/api/app/auth/signup",
            headers=WEB,
            json={
                "name": "Op",
                "email": f"op-{tag}@oikko.example.org",
                "password": "long-enough-pw",
                "workspace": "DNS",
            },
        )
        source = (
            "email\n"
            "late@slow.example.org\nlater@slow.example.org\n"
            "gone@nomail.example.org\nok@fine.example.org\n"
        )
        listing = await client.post(
            "/api/app/lists",
            params={"name": "DNS", "email_column": "email"},
            headers=CSV_HEADERS,
            content=source.encode(),
        )
        list_id = listing.json()["id"]
        await client.post(
            "/api/app/evidence",
            params={"source": "bouncer"},
            headers=CSV_HEADERS,
            content=(
                b"email,status,reason\n"
                b"late@slow.example.org,deliverable,accepted_email\n"
                b"ok@fine.example.org,deliverable,accepted_email\n"
            ),
        )
        run = await client.post(
            f"/api/app/lists/{list_id}/runs", headers=WEB, json={"profile": "logistics-outreach"}
        )
        run_id = run.json()["id"]
        assert run_once(store)
        detail = (await client.get(f"/api/app/runs/{run_id}")).json()
        assert detail["counts"]["targets"] == 1
        summary = detail["operator_summary"]
        groups = {group["code"]: group for group in summary["groups"]}
        assert groups["NEEDS_DNS_RECHECK"]["count"] == 2
        assert groups["NEEDS_DNS_RECHECK"]["domains"] == 1
        assert groups["NEEDS_DNS_RECHECK"]["owner"] and groups["NEEDS_DNS_RECHECK"]["next_action"]
        assert summary["health"]["degraded"] is True

        healthy["up"] = True
        calls.clear()
        rechecked = await client.post(f"/api/app/runs/{run_id}/dns-recheck", headers=WEB)
        assert rechecked.status_code == 200, rechecked.text
        result = rechecked.json()
        assert calls == ["slow.example.org"]
        assert result["recovered_domains"] == 1 and result["recovered_rows"] == 2
        assert result["now_target"] == 1  # the address with mailbox evidence
        after = result["run"]
        assert after["counts"]["targets"] == 2
        assert after["operator_summary"]["health"]["degraded"] is False
        groups = {group["code"]: group for group in after["operator_summary"]["groups"]}
        assert groups["NEEDS_DNS_RECHECK"]["count"] == 0
        assert groups["NEEDS_MAILBOX_EVIDENCE"]["count"] == 1  # later@slow now needs evidence
