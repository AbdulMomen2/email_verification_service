"""Collect emails a company publishes on its own website.

Published addresses are the strongest finder evidence (Hunter, Anymailfinder and
email-sleuth all use them). They also reveal the domain's address pattern. We
fetch only the company's own site: the homepage plus a few contact/about/team
pages, honoring robots.txt, with strict size, time and page limits, and never
connecting to private network addresses.
"""

import re
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from oikko_email.verification.routing import is_public_destination

USER_AGENT = "OikkoBot/0.1 (+https://oikko.ai/bot; email verification research)"
LIKELY_PAGES = (
    "contact", "contact-us", "about", "about-us", "team", "our-team", "leadership",
    "management", "staff", "people", "company", "who-we-are",
)  # fmt: skip
EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+'-]{0,63}@[a-z0-9.-]+\.[a-z]{2,}", re.I)
OBFUSCATED = re.compile(
    r"([a-z0-9][a-z0-9._%+-]{0,63})\s*(?:\[at\]|\(at\)|\{at\}|\s+at\s+)\s*"
    r"([a-z0-9-]+(?:\s*(?:\[dot\]|\(dot\)|\.|\s+dot\s+)\s*[a-z0-9-]+)+)",
    re.I,
)
MAILTO = re.compile(r"<a\b[^>]*href=[\"']mailto:([^\"'?]+)[^>]*>(.*?)</a>", re.I | re.S)
LINK = re.compile(r"href=[\"']([^\"'#]+)[\"']", re.I)
TAGS = re.compile(r"<[^>]+>")

Fetch = Callable[[str], tuple[int, str, str]]  # url -> (status, final_url, text)


@dataclass
class WebEvidence:
    domain: str
    emails: set[str] = field(default_factory=set)
    named: dict[str, str] = field(default_factory=dict)  # email -> anchor text (often a name)
    pages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    text: str = ""  # visible text of the homepage (bounded), for company-name matching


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
        max_pages: int = 8,
        max_bytes: int = 1_000_000,
        timeout: float = 5.0,
        allow_private: bool = False,
    ) -> None:
        self.max_pages = max_pages
        self.max_bytes = max_bytes
        self.timeout = timeout
        self.allow_private = allow_private
        self._fetch = fetch or self._http_fetch
        self._cache: dict[str, WebEvidence] = {}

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
        if domain in self._cache:
            return self._cache[domain]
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
            if not evidence.text:
                evidence.text = " ".join(unescape(TAGS.sub(" ", html)).split())[:20_000]
            self._extract(html, evidence)
            if url in (base, "http://" + base.removeprefix("https://")):
                queue.extend(self._likely_links(html, final_url, domain))
        self._cache[domain] = evidence
        return evidence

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
            if slug in LIKELY_PAGES:
                links.append(f"{parts.scheme}://{parts.netloc}{parts.path}")
        return list(dict.fromkeys(links))

    @staticmethod
    def _extract(html: str, evidence: WebEvidence) -> None:
        domain = evidence.domain

        def keep(email: str) -> str | None:
            email = email.strip().strip(".").lower()
            host = email.rsplit("@", 1)[-1]
            if host == domain or host.endswith("." + domain):
                return email
            return None

        for address, anchor in MAILTO.findall(html):
            if email := keep(unescape(address)):
                evidence.emails.add(email)
                label = " ".join(TAGS.sub(" ", unescape(anchor)).split())
                if label and "@" not in label and len(label) <= 60:
                    evidence.named[email] = label
        text = unescape(TAGS.sub(" ", html))
        for match in EMAIL.findall(text):
            if email := keep(match):
                evidence.emails.add(email)
        for local, host in OBFUSCATED.findall(text):
            host = re.sub(r"\s*(?:\[dot\]|\(dot\)|\s+dot\s+)\s*", ".", host, flags=re.I)
            host = re.sub(r"\s+", "", host)
            if email := keep(f"{local}@{host}"):
                evidence.emails.add(email)
