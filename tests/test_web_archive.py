"""Archived company pages add the addresses a site no longer shows, dated by their copy."""

import json
import os
import uuid
from datetime import UTC, datetime

import httpx
import pytest

from oikko_email.finder.web_archive import CDX, ArchiveCollector
from oikko_email.finder.web_evidence import WebCollector

INDEX = [
    ["timestamp", "original"],
    ["20190101000000", "http://acme.example.org/team"],
    ["20210601000000", "http://acme.example.org/team"],
    ["20200101000000", "http://acme.example.org/contact-us"],
    ["20200101000000", "http://acme.example.org/blog/post-1"],
]
PAGES = {
    "20210601000000": '<a href="mailto:austin.jones@acme.example.org">Austin Jones</a>'
    " write to info@acme.example.org or someone@other.example.com",
    "20200101000000": "<p>Reach chandler.knudson@acme.example.org</p>",
}


def fake_get(asked):
    def get(url, params=None):
        asked.append(url)
        if url == CDX:
            assert params["url"] == "acme.example.org/*" and "statuscode:200" in params["filter"]
            return 200, json.dumps(INDEX)
        timestamp = url.split("/web/")[1].split("id_/")[0]
        return 200, PAGES.get(timestamp, "")

    return get


def test_latest_copy_of_likely_pages_only_and_dated_sightings():
    asked = []
    evidence = ArchiveCollector(get=fake_get(asked), max_pages=4).collect("acme.example.org")
    # The newest copy of /team and /contact-us; never the blog post or the old /team copy.
    assert not any("blog" in url or "20190101" in url for url in asked)
    found = {s.address: s for s in evidence.sightings}
    assert set(found) == {
        "austin.jones@acme.example.org",
        "info@acme.example.org",
        "chandler.knudson@acme.example.org",
    }
    jones = found["austin.jones@acme.example.org"]
    assert jones.source_type == "web_archive" and jones.label == "Austin Jones"
    assert jones.last_seen_at == datetime(2021, 6, 1, tzinfo=UTC)


def test_an_archive_that_fails_or_has_nothing_gives_no_evidence():
    def down(url, params=None):
        raise httpx.ConnectError("down")

    failed = ArchiveCollector(get=down).collect("acme.example.org")
    assert failed.sightings == [] and failed.errors == ["archive index: ConnectError"]
    empty = ArchiveCollector(get=lambda url, params=None: (200, "")).collect("acme.example.org")
    assert empty.sightings == [] and empty.errors == []


def test_the_live_crawl_merges_archived_addresses():
    home = (200, "https://acme.example.org/", "<p>info@acme.example.org</p>")
    site = {"https://acme.example.org/robots.txt": (404, "", ""), "https://acme.example.org/": home}
    collector = WebCollector(
        fetch=lambda url: site.get(url, (404, url, "")),
        archive=ArchiveCollector(get=fake_get([])),
    )
    evidence = collector.collect("acme.example.org")
    sources = {(s.address, s.source_type) for s in evidence.sightings}
    assert ("info@acme.example.org", "company_site") in sources
    assert ("austin.jones@acme.example.org", "web_archive") in sources


def test_an_archive_crash_does_not_break_the_crawl():
    class Broken:
        def collect(self, domain):
            raise RuntimeError("bug")

    site = {"https://acme.example.org/": (200, "https://acme.example.org/", "hello")}
    collector = WebCollector(fetch=lambda url: site.get(url, (404, url, "")), archive=Broken())
    assert collector.collect("acme.example.org").pages == ["https://acme.example.org/"]


@pytest.fixture
def store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    from oikko_email.jobs.store import JobStore

    store = JobStore(dsn)
    store.migrate()
    return store


def test_stored_archive_sightings_keep_their_own_date(store):
    from oikko_email.saas.evidence_store import StoredWeb

    domain = f"a{uuid.uuid4().hex[:8]}.example.org"
    index = [["timestamp", "original"], ["20210601000000", f"http://{domain}/team"]]
    page = f'<a href="mailto:pat.lee@{domain}">Pat Lee</a>'

    def get(url, params=None):
        return 200, json.dumps(index) if url == CDX else page

    web = StoredWeb(
        store,
        WebCollector(fetch=lambda url: (404, url, ""), archive=ArchiveCollector(get=get)),
    )
    web.collect(domain)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT source_type, last_seen_at FROM email_evidence WHERE domain = %s", (domain,)
        ).fetchone()
    assert row["source_type"] == "web_archive"
    assert row["last_seen_at"].year == 2021


def test_a_slow_archive_does_not_hold_up_a_find(monkeypatch):
    import threading

    from oikko_email import settings

    real = settings.get
    monkeypatch.setattr(
        settings,
        "get",
        lambda key, d=None: 0.05 if key == "finder.web_archive_wait_s" else real(key, d),
    )
    release = threading.Event()

    class Slow:
        def collect(self, domain):
            release.wait(5)
            return ArchiveCollector(get=fake_get([])).collect(domain)

    site = {"https://acme.example.org/": (200, "https://acme.example.org/", "hello")}
    evidence = WebCollector(
        fetch=lambda url: site.get(url, (404, url, "")), archive=Slow()
    ).collect("acme.example.org")
    release.set()
    assert (
        evidence.pages == ["https://acme.example.org/"]
        and "archive: still reading" in evidence.errors
    )


def test_the_archive_is_read_once_per_company():
    asked = []
    archive = ArchiveCollector(get=fake_get(asked))
    archive.collect("acme.example.org")
    first = len(asked)
    archive.collect("acme.example.org")
    assert len(asked) == first
