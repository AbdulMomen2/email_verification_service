from datetime import UTC, datetime

import pytest
from test_stage2_stores import store  # noqa: F401 (fixture)

from oikko_email.finder.engine import PersonQuery
from oikko_email.finder.learn import Observation
from oikko_email.finder.web_evidence import WebCollector
from oikko_email.pipeline.services import Services
from oikko_email.saas.evidence_store import StoredWeb
from oikko_email.saas.suppression_store import SuppressionStore
from oikko_email.saas.verifier_store import PostgresPatternStore
from oikko_email.verification.smtp_fixture import running_fixture

HOME = "https://people.example.org/"
PAGE = '<a href="mailto:jdoe@people.example.org">John Doe</a> office@people.example.org'


@pytest.fixture
def pages(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute("TRUNCATE web_crawls, email_evidence, finder_observations")
        connection.execute("TRUNCATE finder_domain_patterns, verifier_domains")
    return {HOME: PAGE}


def collector(pages, visits):
    def fetch(url):
        visits.append(url)
        return (200, url, pages[url]) if url in pages else (404, url, "")

    return WebCollector(fetch=fetch)


def test_a_site_is_read_once_and_old_sightings_are_kept(store, pages):  # noqa: F811
    visits = []
    web = StoredWeb(store, collector(pages, visits))
    first = web.collect("people.example.org")
    count = len(visits)
    again = StoredWeb(store, collector(pages, visits)).collect("people.example.org")
    assert len(visits) == count and again.emails == first.emails and len(first.emails) == 2
    john = next(s for s in again.sightings if s.address.startswith("jdoe"))
    assert (john.label, john.url) == ("John Doe", HOME) and john.first_seen_at <= datetime.now(UTC)

    # A month later the address is gone from the page; the sighting keeps its date.
    with store.connect() as connection:
        connection.execute("UPDATE web_crawls SET crawled_at = now() - interval '31 days'")
        connection.execute("UPDATE email_evidence SET last_seen_at = now() - interval '31 days'")
    later = StoredWeb(store, collector({HOME: "office@people.example.org"}, visits))
    ages = {
        s.address: (datetime.now(UTC) - s.last_seen_at).days
        for s in later.collect("people.example.org").sightings
    }
    assert ages == {"office@people.example.org": 0, "jdoe@people.example.org": 31}


def test_opt_outs_erase_what_was_learned(store, pages):  # noqa: F811
    web = StoredWeb(store, collector(pages, []), SuppressionStore(store).match)
    web.collect("people.example.org")
    patterns = PostgresPatternStore(store)
    patterns.record("people.example.org", "jdoe@people.example.org", "flast", "verified_find")
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM finder_observations").fetchone()
    assert "jdoe" not in str(row)
    SuppressionStore(store).add(["jdoe@people.example.org"], "data_request")
    assert web.collect("people.example.org").emails == {"office@people.example.org"}
    assert patterns.observations("people.example.org") == []
    with store.connect() as connection:
        connection.execute("DELETE FROM web_crawls")
    assert "jdoe@people.example.org" not in web.collect("people.example.org").emails


def test_one_person_counts_once_and_older_counts_still_help(store, pages):  # noqa: F811
    patterns = PostgresPatternStore(store)
    for _ in range(3):
        patterns.record("acme.example", "a@acme.example", "first", "verified_find")
    assert [type(item) for item in patterns.observations("acme.example")] == [Observation]
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO finder_domain_patterns (domain, pattern, verified) VALUES"
            " ('acme.example', 'flast', 2)"
        )
    found = patterns.observations("acme.example")
    assert [item.pattern for item in found] == ["first", "flast"]


def test_result_names_its_source_and_uploads_stay_private(store, pages):  # noqa: F811
    with running_fixture() as server:
        services = Services(store, fixture=server, web_collector=collector(pages, []))
        finder = services.finder("s2-a")
        result = finder.find(PersonQuery(full_name="John Doe", domain="people.example.org"))
        assert (result.status, result.source) == ("valid", "published")
        (page,) = result.evidence  # John is the only known person, so no pattern is claimed
        assert page["source_type"] == "company_site" and page["source_url"] == HOME
        assert page["last_seen_at"]
        services.finder("s2-a").find(PersonQuery(full_name="John Doe", domain="people.example.org"))
        PostgresPatternStore(store).record(
            "people.example.org", "rroe@people.example.org", "flast", "verified_find"
        )
        again = services.finder("s2-a").find(
            PersonQuery(full_name="John Doe", domain="people.example.org")
        )
        pattern = again.evidence[-1]
        assert (pattern["people"], pattern["known_people"]) == (1, 1)

        uploaded = [
            PersonQuery(full_name="Ann Lee", email="secret.lee@people.example.org"),
            PersonQuery(full_name="Bob Ray", domain="people.example.org"),
        ]
        services.finder("s2-a").find_many(uploaded)
    with store.connect() as connection:
        for table in ("email_evidence", "finder_observations"):
            rows = connection.execute(f"SELECT * FROM {table}").fetchall()
            assert "secret" not in str(rows)
