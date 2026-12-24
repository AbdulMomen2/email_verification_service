"""Addresses a company published on pages it has since changed, from the Internet Archive.

Small companies often listed their people on a team or contact page years ago and show only a
form today. One archived address settles the company's pattern, and an archived address of the
person themselves is direct evidence. We ask the archive's public index (CDX, no key) for the
company's contact, about and team pages, fetch the latest copy of a few of them, and read the
addresses at the company's domain. Each sighting carries the date of its copy, so old ones
count less (`inference.recency_half_life_months`).
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from oikko_email import settings
from oikko_email.finder.visible_text import read_page
from oikko_email.finder.web_evidence import USER_AGENT, Sighting, WebCollector, WebEvidence

logger = logging.getLogger(__name__)

CDX = "https://web.archive.org/cdx/search/cdx"
SNAPSHOT = "https://web.archive.org/web/{timestamp}id_/{url}"

Get = Callable[[str, dict | None], tuple[int, str]]  # url, params -> (status, text)


def _slug(url: str) -> str:
    path = urlsplit(url).path.strip("/").lower()
    return path.split("/")[-1].removesuffix(".html").removesuffix(".htm").removesuffix(".php")


def _when(timestamp: str) -> datetime | None:
    try:
        return datetime.strptime(timestamp[:14], "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


class ArchiveCollector:
    def __init__(
        self,
        *,
        get: Get | None = None,
        max_pages: int | None = None,
        timeout: float | None = None,
        max_bytes: int = 1_000_000,
    ) -> None:
        self.max_pages = max_pages or settings.get("finder.web_archive_max_pages")
        self.timeout = timeout or settings.get("finder.web_archive_timeout_s")
        self.max_bytes = max_bytes
        self._get = get or self._http_get
        self._done: dict[str, WebEvidence] = {}  # read once per process, also when slow

    def _http_get(self, url: str, params: dict | None = None) -> tuple[int, str]:
        with httpx.Client(
            timeout=self.timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        ) as client:
            response = client.get(url, params=params)
            return response.status_code, response.text[: self.max_bytes]

    def pages(self, domain: str) -> list[tuple[str, str]]:
        """(timestamp, url) of the latest copy of each likely page, most promising first."""
        status, text = self._get(
            CDX,
            {
                "url": f"{domain}/*",
                "output": "json",
                "fl": "timestamp,original",
                "filter": ["statuscode:200", "mimetype:text/html"],
                "collapse": "urlkey",
                "limit": "3000",
            },
        )
        if status != 200 or not text.strip():
            return []
        rows = json.loads(text)[1:]
        likely = settings.get("finder.likely_pages")
        latest: dict[str, tuple[str, str]] = {}
        for timestamp, url in rows:
            slug = _slug(url)
            if slug in likely and timestamp > latest.get(slug, ("", ""))[0]:
                latest[slug] = (timestamp, url)
        ranked = sorted(latest.items(), key=lambda item: likely.index(item[0]))
        return [page for _, page in ranked][: self.max_pages]

    def collect(self, domain: str) -> WebEvidence:
        if domain in self._done:
            return self._done[domain]
        evidence = self._read(domain)
        if not evidence.errors:
            self._done[domain] = evidence
        return evidence

    def _read(self, domain: str) -> WebEvidence:
        evidence = WebEvidence(domain)
        try:
            pages = self.pages(domain)
        except (httpx.HTTPError, ValueError, OSError) as error:
            evidence.errors.append(f"archive index: {type(error).__name__}")
            return evidence
        for timestamp, url in pages:
            try:
                status, html = self._get(SNAPSHOT.format(timestamp=timestamp, url=url), None)
            except (httpx.HTTPError, ValueError, OSError) as error:
                evidence.errors.append(f"archive {_slug(url)}: {type(error).__name__}")
                continue
            if status != 200:
                continue
            evidence.pages.append(url)
            found = WebEvidence(domain)
            WebCollector._extract(read_page(html), url, found)
            seen_at = _when(timestamp)
            evidence.sightings += [
                Sighting(s.address, url, "web_archive", s.label, seen_at, seen_at)
                for s in found.sightings
            ]
        return evidence
