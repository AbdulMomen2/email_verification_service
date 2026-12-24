"""Collect emails a company publishes on its own website.

Published addresses are the strongest finder evidence (Hunter, Anymailfinder and
email-sleuth all use them). They also reveal the domain's address pattern. We
fetch only the company's own site: the homepage plus a few contact/about/team
pages, honoring robots.txt, with strict size, time and page limits, and never
connecting to private network addresses.
"""

import logging
import re
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import unescape
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from oikko_email import settings
from oikko_email.finder.domain import registrable_domain
from oikko_email.finder.visible_text import VisibleText, read_page
from oikko_email.verification.routing import is_public_destination

logger = logging.getLogger(__name__)
USER_AGENT = "OikkoBot/0.1 (+https://oikko.ai/bot; email verification research)"
PRESS = frozenset({"press", "news", "media"})
EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+'-]{0,63}@[a-z0-9.-]+\.[a-z]{2,}", re.I)
OBFUSCATED = re.compile(
    r"([a-z0-9][a-z0-9._%+-]{0,63})\s*(?:\[at\]|\(at\)|\{at\}|\s+at\s+)\s*"
    r"([a-z0-9-]+(?:\s*(?:\[dot\]|\(dot\)|\.|\s+dot\s+)\s*[a-z0-9-]+)+)",
    re.I,
)
LINK = re.compile(r"href=[\"']([^\"'#]+)[\"']", re.I)
# A company site that only forwards to a profile page says nothing about its mail domain.
PROFILE_HOSTS = frozenset(
    {"facebook.com", "linkedin.com", "instagram.com", "twitter.com", "x.com", "youtube.com",
     "linktr.ee", "google.com", "wixsite.com", "godaddysites.com", "sedo.com", "dan.com"}
)  # fmt: skip
CACHE_S = 24 * 3600

Fetch = Callable[[str], tuple[int, str, str]]  # url -> (status, final_url, text)


@dataclass(frozen=True)
class Sighting:
    """One published address on one page."""

    address: str
    url: str
    source_type: str = "company_site"  # or press; a key of [inference.source_weights]
    label: str = ""  # the link text, when it is not the address itself; often a name
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None


@dataclass
class WebEvidence:
    domain: str
    pages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    text: str = ""  # visible text of the homepage (bounded), for company-name matching
    redirect_domain: str | None = None  # where the website forwards to, if elsewhere (DOM-2)
    sightings: list[Sighting] = field(default_factory=list)

    @property
    def emails(self) -> set[str]:
        return {sighting.address for sighting in self.sightings}


def _host_is_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return bool(infos) and all(is_public_destination(info[4][0]) for info in infos)


class WebCollector:
    def __init__(
        self,
        *,
        fetch: Fetch | None = None,
        max_pages: int | None = None,
        max_bytes: int = 1_000_000,
        timeout: float | None = None,
        allow_private: bool = False,
        archive=None,
    ) -> None:
        """`archive`: an `ArchiveCollector`, asked in parallel for pages the site has since
        changed."""
        self.archive = archive
        self._archive_pool = ThreadPoolExecutor(4, thread_name_prefix="web-archive")
        self.max_pages = max_pages or settings.get("finder.company_site_max_pages")
        self.max_bytes = max_bytes
        self.timeout = timeout or settings.get("finder.company_site_timeout_s")
        self.allow_private = allow_private
        self._fetch = fetch or self._http_fetch
        self._cache: dict[str, tuple[float, WebEvidence]] = {}

    def _http_fetch(self, url: str) -> tuple[int, str, str]:
        host = urlsplit(url).hostname or ""
        if not self.allow_private and not _host_is_public(host):
            raise ValueError("non-public host")
        with httpx.Client(
            timeout=self.timeout,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain"},
        ) as client:
            for _ in range(4):
                with client.stream("GET", url) as response:
                    if response.is_redirect and "location" in response.headers:
                        url = urljoin(url, response.headers["location"])
                        host = urlsplit(url).hostname or ""
                        if not self.allow_private and not _host_is_public(host):
                            raise ValueError("redirect to non-public host")
                        continue
                    body = b""
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > self.max_bytes:
                            break
                    return (
                        response.status_code,
                        str(response.url),
                        body.decode(response.encoding or "utf-8", "replace"),
                    )
        raise ValueError("too many redirects")

    def collect(self, domain: str, base_url: str | None = None) -> WebEvidence:
        if domain in self._cache and monotonic() - self._cache[domain][0] < CACHE_S:
            return self._cache[domain][1]
        if self.archive is None:
            evidence = self._crawl(domain, base_url)
        else:
            old = self._archive_pool.submit(self.archive.collect, domain)
            evidence = self._crawl(domain, base_url)
            try:
                # The archive is slow at times: a find waits only this long. A later answer
                # still lands in the archive's own cache for the next find at this company.
                archived = old.result(timeout=settings.get("finder.web_archive_wait_s"))
            except TimeoutError:
                evidence.errors.append("archive: still reading")
            except Exception:  # the archive must never break a find
                logger.exception("web_archive_failed")
            else:
                known = {(s.address, s.url) for s in evidence.sightings}
                evidence.sightings += [
                    s for s in archived.sightings if (s.address, s.url) not in known
                ]
                evidence.errors += archived.errors
        self._cache[domain] = (monotonic(), evidence)
        return evidence

    def _crawl(self, domain: str, base_url: str | None) -> WebEvidence:
        evidence = WebEvidence(domain)
        base = (base_url or f"https://{domain}").rstrip("/") + "/"
        robots = RobotFileParser()
        try:
            status, _, text = self._fetch(urljoin(base, "/robots.txt"))
            robots.parse(text.splitlines() if status == 200 else [])
        except (httpx.HTTPError, ValueError, OSError):
            robots.parse([])
        queue = [base]
        seen: set[str] = set()
        while queue and len(evidence.pages) < self.max_pages:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            if not robots.can_fetch(USER_AGENT, url):
                evidence.errors.append(f"robots.txt disallows {urlsplit(url).path}")
                continue
            try:
                status, final_url, html = self._fetch(url)
            except (httpx.HTTPError, ValueError, OSError) as error:
                evidence.errors.append(f"{urlsplit(url).path or '/'}: {type(error).__name__}")
                if url == base and base.startswith("https://") and base_url is None:
                    queue.insert(0, "http://" + base.removeprefix("https://"))
                continue
            if status != 200:
                evidence.errors.append(f"{urlsplit(url).path or '/'}: HTTP {status}")
                continue
            evidence.pages.append(final_url)
            page = read_page(html)
            if not evidence.text:
                evidence.text = " ".join(f"{page.title} {page.text}".split())[:20_000]
                evidence.redirect_domain = self._forwarded(domain, final_url)
            self._extract(page, final_url, evidence)
            if url in (base, "http://" + base.removeprefix("https://")):
                queue.extend(self._likely_links(html, final_url, domain))
        return evidence

    @staticmethod
    def _forwarded(domain: str, final_url: str) -> str | None:
        target = registrable_domain(final_url)
        if not target or target == registrable_domain(domain) or target in PROFILE_HOSTS:
            return None
        return target

    @staticmethod
    def _likely_links(html: str, page: str, domain: str) -> list[str]:
        links = []
        for href in LINK.findall(html):
            url = urljoin(page, unescape(href))
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if parts.scheme not in {"http", "https"}:
                continue
            if host and not (
                host == domain or host.endswith("." + domain) or host == urlsplit(page).hostname
            ):
                continue
            slug = (
                parts.path.strip("/")
                .lower()
                .split("/")[-1]
                .removesuffix(".html")
                .removesuffix(".php")
            )
            if slug in settings.get("finder.likely_pages"):
                links.append(f"{parts.scheme}://{parts.netloc}{parts.path}")
        return list(dict.fromkeys(links))

    @staticmethod
    def _extract(page: VisibleText, url: str, evidence: WebEvidence) -> None:
        domains = {evidence.domain, evidence.redirect_domain} - {None}
        source = "press" if PRESS & set(urlsplit(url).path.lower().split("/")) else "company_site"
        now = datetime.now(UTC)
        found: dict[str, str] = {}

        def keep(email: str, label: str = "") -> None:
            email = email.strip().strip(".").lower()
            host = email.rsplit("@", 1)[-1]
            if EMAIL.fullmatch(email) and any(
                host == domain or host.endswith("." + domain) for domain in domains
            ):
                found[email] = label or found.get(email, "")

        for match in EMAIL.findall(page.text):
            keep(match)
        for local, host in OBFUSCATED.findall(page.text):
            host = re.sub(r"\s*(?:\[dot\]|\(dot\)|\s+dot\s+)\s*", ".", host, flags=re.I)
            keep(f"{local}@{re.sub(r'\s+', '', host)}")
        for address, anchor in page.links:
            keep(unquote(address), anchor if "@" not in anchor and len(anchor) <= 60 else "")
        evidence.sightings += [
            Sighting(email, url, source, label, now, now) for email, label in found.items()
        ]
