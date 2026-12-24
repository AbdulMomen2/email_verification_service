"""Pattern mixes per segment move with confirmations; checks go where the guess is weak."""

import os
import uuid

import pytest

from oikko_email.finder.engine import Finder, PersonQuery, _how_many
from oikko_email.finder.patterns import Candidate, priors
from oikko_email.finder.segments import MemorySegmentStore, blend, region_of, role_of, segment_key
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture


def test_segment_keys():
    assert role_of("Owner & CEO") == "owner" and role_of("President") == "exec"
    assert role_of("Office Manager") == "staff"
    assert region_of("Boston, Massachusetts, United States") == "us"
    assert region_of("Dhaka, Bangladesh") == "south_asia" and region_of("") == "unknown"
    assert segment_key("11-50", "Founder", "UAE") == "11-50|owner|gulf"


def test_blend_starts_at_the_table_and_follows_confirmations():
    base = priors("owner")
    assert blend(base, {}) == base
    few = blend(base, {"flast": 5})
    many = blend(base, {"flast": 500})
    assert base["flast"] < few["flast"] < many["flast"] < 1
    assert many["flast"] > 0.9 and abs(sum(many.values()) - 1) < 1e-9
    assert blend(base, {"no_such_pattern": 9}) == base


def test_confirmed_finds_teach_the_segment():
    segments = MemorySegmentStore()
    with running_fixture() as server:
        finder = Finder(fixture_verifier(server), segments=segments)
        result = finder.find(
            PersonQuery(
                full_name="Jane Doe",
                domain="people.example.org",
                extra={"title": "Owner", "country": "United States"},
            )
        )
    assert result.status == "valid"
    assert segments.counts("owner|owner|us") == {"flast": 1.0}


def candidate(probability):
    return Candidate("x@d.example", "first", 0.0, "prior", probability=probability)


def test_second_opinions_go_where_the_guess_is_weak():
    assert _how_many([candidate(0.85), candidate(0.1)]) == 1
    assert _how_many([candidate(0.43), candidate(0.37), candidate(0.08)]) == 2
    assert _how_many([candidate(0.3), candidate(0.25), candidate(0.2), candidate(0.1)]) == 3


@pytest.fixture
def store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    from oikko_email.jobs.store import JobStore

    store = JobStore(dsn)
    store.migrate()
    return store


def test_segment_totals_are_shared_and_add_up(store):
    from oikko_email.saas.verifier_store import PostgresSegmentStore

    segment = f"test-{uuid.uuid4().hex[:8]}"
    first, second = PostgresSegmentStore(store), PostgresSegmentStore(store)
    first.add(segment, "flast", 1.0)
    second.add(segment, "flast", 0.8)
    second.add(segment, "first", 1.5)
    assert first.counts(segment) == pytest.approx({"flast": 1.8, "first": 1.5})
