"""Where published addresses were seen (spec EVD-1), shared by every workspace.

Only a company's own public pages are stored. Addresses from a customer's upload teach
that customer's job and are never written here.
"""

import json
from datetime import UTC, datetime, timedelta

from oikko_email import settings
from oikko_email.finder.learn import MONTH_DAYS
from oikko_email.finder.web_evidence import Sighting, WebEvidence

MIGRATION = """
CREATE TABLE IF NOT EXISTS web_crawls (
    domain text PRIMARY KEY,
    crawled_at timestamptz NOT NULL,
    pages jsonb NOT NULL,
    redirect_domain text,
    homepage_text text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS email_evidence (
    address text NOT NULL,
    url text NOT NULL,
    domain text NOT NULL,
    source_type text NOT NULL,
    label text NOT NULL DEFAULT '',
    first_seen_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    PRIMARY KEY (address, url)
);
CREATE INDEX IF NOT EXISTS email_evidence_domain ON email_evidence (domain);
CREATE TABLE IF NOT EXISTS finder_observations (
    domain text NOT NULL,
    person bytea NOT NULL,
    pattern text NOT NULL,
    source text NOT NULL,
    seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (domain, person)
);
-- Pattern totals per segment of people (finder/segments.py); no addresses.
CREATE TABLE IF NOT EXISTS finder_segments (
    segment text NOT NULL,
    pattern text NOT NULL,
    weight double precision NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (segment, pattern)
);
"""


class StoredWeb:
    """A `WebCollector` that remembers what it read, so a company's site is read once per
    `cache_ttl_days.pattern_refresh` for all finders, and older sightings are kept."""

    def __init__(self, store, collector, suppressed=None) -> None:
        self.store = store
        self.collector = collector
        self.suppressed = suppressed or (lambda addresses: set())

    def collect(self, domain: str, base_url: str | None = None) -> WebEvidence:
        fresh = timedelta(days=settings.get("cache_ttl_days.pattern_refresh"))
        with self.store.connect() as connection:
            crawl = connection.execute(
                "SELECT * FROM web_crawls WHERE domain = %s AND crawled_at > %s",
                (domain, datetime.now(UTC) - fresh),
            ).fetchone()
        errors = []
        if crawl is None:
            read = self.collector.collect(domain, base_url)
            errors = read.errors
            if not read.pages:  # unreachable now: use older sightings, try again next time
                self._save(read, crawled=False)  # what the archive still shows is kept
                return WebEvidence(domain, errors=errors, sightings=self._sightings(domain))
            self._save(read)
            crawl = {
                "pages": read.pages,
                "redirect_domain": read.redirect_domain,
                "homepage_text": read.text,
            }
        return WebEvidence(
            domain,
            pages=list(crawl["pages"]),
            errors=errors,
            text=crawl["homepage_text"],
            redirect_domain=crawl["redirect_domain"],
            sightings=self._sightings(domain),
        )

    def _save(self, read: WebEvidence, crawled: bool = True) -> None:
        blocked = self.suppressed({sighting.address for sighting in read.sightings})
        with self.store.connect() as connection:
            if crawled:
                connection.execute(
                    "INSERT INTO web_crawls VALUES (%s, now(), %s, %s, %s)"
                    " ON CONFLICT (domain) DO UPDATE SET crawled_at = now(),"
                    " pages = EXCLUDED.pages, redirect_domain = EXCLUDED.redirect_domain,"
                    " homepage_text = EXCLUDED.homepage_text",
                    (read.domain, json.dumps(read.pages), read.redirect_domain, read.text),
                )
            for item in read.sightings:
                if item.address in blocked:
                    continue
                # An archived copy keeps its own date, so its evidence ages from then.
                connection.execute(
                    "INSERT INTO email_evidence VALUES (%s, %s, %s, %s, %s,"
                    " COALESCE(%s, now()), COALESCE(%s, now()))"
                    " ON CONFLICT (address, url) DO UPDATE SET last_seen_at ="
                    " GREATEST(email_evidence.last_seen_at, EXCLUDED.last_seen_at),"
                    " label = EXCLUDED.label",
                    (item.address, item.url, read.domain, item.source_type, item.label,
                     item.first_seen_at, item.last_seen_at),
                )  # fmt: skip

    def _sightings(self, domain: str) -> list[Sighting]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM email_evidence WHERE domain = %s ORDER BY last_seen_at DESC, url",
                (domain,),
            ).fetchall()
        return [
            Sighting(
                row["address"],
                row["url"],
                row["source_type"],
                row["label"],
                row["first_seen_at"],
                row["last_seen_at"],
            )
            for row in rows
        ]


def published_evidence(store, address: str):
    """Catch-all evidence for an address the company publishes on its own pages (CA-2).

    The address is known, not guessed from a pattern, so it counts as the pattern's full
    weight; its sightings count by number of pages and age, as in the finder."""
    from oikko_email.verification.verdict import CatchAllEvidence

    with store.connect() as connection:
        rows = connection.execute(
            "SELECT last_seen_at FROM email_evidence WHERE address = %s", (address,)
        ).fetchall()
    if not rows:
        return CatchAllEvidence()
    half_life = settings.get("inference.recency_half_life_months") * MONTH_DAYS
    age = (datetime.now(UTC) - max(row["last_seen_at"] for row in rows)).days
    fresh = 0.5 ** (max(0, age) / half_life)
    return CatchAllEvidence(
        pattern=1.0, evidence=round(min(0.95, 0.7 + 0.1 * len(rows)) * fresh, 3)
    )


def forget(connection, addresses: list[str]) -> None:
    """Drop everything learned from these addresses: opt-outs and data requests."""
    connection.execute("DELETE FROM email_evidence WHERE address = ANY(%s)", (addresses,))
    connection.execute(
        "DELETE FROM finder_observations WHERE person = ANY("
        " SELECT sha256(convert_to(address, 'UTF8')) FROM unnest(%s::text[]) AS address)",
        (addresses,),
    )
