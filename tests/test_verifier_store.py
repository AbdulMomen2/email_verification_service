import os

import pytest

from oikko_email.jobs.store import JobStore
from oikko_email.saas.verifier_store import (
    PostgresPatternStore,
    PostgresVerifierCache,
    UsageMeter,
)
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture
from oikko_email.verification.verdict import Status


@pytest.fixture
def store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    with store.connect() as connection:
        connection.execute(
            "TRUNCATE verifier_results, verifier_domains, verifier_bounces,"
            " finder_domain_patterns, service_usage"
        )
    return store


def test_postgres_cache_is_tenant_scoped_and_feeds_the_engine(store):
    cache = PostgresVerifierCache(store, "tenant-a")
    with running_fixture() as server:
        first = fixture_verifier(server, cache=cache).verify_one("known@fixture.example.org")
        again = fixture_verifier(server, cache=cache).verify_one("known@fixture.example.org")
        other = fixture_verifier(server, cache=PostgresVerifierCache(store, "tenant-b"))
        other_result = other.verify_one("known@fixture.example.org")
        assert server.sessions == 2
    assert first.status == again.status == other_result.status == Status.VALID
    assert again.from_cache and not other_result.from_cache
    assert cache.get_domain("fixture.example.org")["catch_all"] is False


def test_bounces_override_and_evict_cached_results(store):
    cache = PostgresVerifierCache(store, "tenant-a")
    with running_fixture() as server:
        fixture_verifier(server, cache=cache).verify_one("x@catchall.example.org")
        assert cache.get("x@catchall.example.org")
        assert cache.add_bounces(["x@catchall.example.org"]) == 1
        assert cache.get("x@catchall.example.org") is None
        result = fixture_verifier(server, cache=cache).verify_one("x@catchall.example.org")
    assert result.sub_status == "mailbox_not_found"


def test_patterns_and_usage(store):
    patterns = PostgresPatternStore(store)
    patterns.record("acme.com", "first.last", verified=True)
    patterns.record("acme.com", "first.last", verified=True)
    patterns.record("acme.com", "flast", verified=False)
    assert patterns.patterns("acme.com") == {"first.last": (2, 0), "flast": (0, 1)}
    meter = UsageMeter(store)
    meter.add("tenant-a", "verifications", 3)
    meter.add("tenant-a", "verifications", 2)
    meter.add("tenant-a", "finds_valid")
    assert meter.summary("tenant-a")["totals"] == {"verifications": 5, "finds_valid": 1}
