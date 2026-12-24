"""An address a catch-all company publishes on its own pages ranks above a made-up one."""

import os
import uuid

import pytest

from oikko_email.jobs.store import JobStore
from oikko_email.saas.evidence_store import published_evidence
from oikko_email.verification.verdict import Status, catch_all_band, catch_all_score


@pytest.fixture
def store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    return store


def test_published_address_is_medium_confidence_on_a_catch_all_domain(store):
    domain = f"c{uuid.uuid4().hex[:8]}.example.org"
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO email_evidence VALUES (%s, %s, %s, 'page', '', now(), now())",
            (f"sales@{domain}", f"https://{domain}/contact", domain),
        )
    published = published_evidence(store, f"sales@{domain}")
    made_up = published_evidence(store, f"quillon.abbershaw@{domain}")
    assert catch_all_band(catch_all_score(published))[0] == Status.ACCEPT_ALL
    assert catch_all_score(made_up) == 0
    assert catch_all_band(catch_all_score(made_up))[0] == Status.RISKY
