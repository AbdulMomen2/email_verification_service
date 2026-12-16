"""Resolve the company mail domain for a person from website, email, domain or company name."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from oikko_email.verification.address import inspect_address
from oikko_email.verification.providers import is_free_mail

# Two-label public suffixes where the registrable domain has three labels.
MULTI_PART_SUFFIXES = frozenset(
    {
        "co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "me.uk",
        "com.au", "net.au", "org.au", "co.nz", "org.nz", "co.za", "co.in", "net.in", "org.in",
        "co.jp", "ne.jp", "or.jp", "com.br", "net.br", "com.mx", "com.sg", "com.my", "com.ph",
        "com.hk", "com.tw", "com.cn", "co.kr", "com.tr", "com.ar", "com.co", "com.pe", "com.bd",
        "co.id", "co.il", "com.pk", "com.ng", "co.ke", "com.eg", "com.sa", "ae.org", "us.com",
    }
)  # fmt: skip
HOST = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


@dataclass(frozen=True)
class DomainResolution:
    domain: str | None
    method: str  # domain | website | email | none
    status: str  # ok | free_provider_domain | domain_unresolved
    detail: str = ""
    alternates: tuple[str, ...] = ()  # e.g. the registrable parent of a subdomain


def host_of(value: str) -> str | None:
    """'https://WWW.Acme.com/contact' → 'acme.com' (only www-style prefixes are removed)."""
    value = value.strip().lower()
    if not value:
        return None
    if "@" in value and "://" not in value:
        value = value.rsplit("@", 1)[1]
    if "://" not in value:
        value = "http://" + value
    try:
        host = (urlsplit(value).hostname or "").rstrip(".")
        host = host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return None
    if not HOST.match(host):
        return None
    labels = host.split(".")
    while len(labels) > 2 and re.fullmatch(r"www\d*|m", labels[0]):
        labels.pop(0)
    return ".".join(labels)


def registrable_domain(value: str) -> str | None:
    """'https://www.Sales.Acme.co.uk/contact' → 'acme.co.uk'."""
    value = value.strip().lower()
    if not value:
        return None
    if "@" in value and "://" not in value:
        value = value.rsplit("@", 1)[1]
    if "://" not in value:
        value = "http://" + value
    try:
        host = urlsplit(value).hostname or ""
    except ValueError:
        return None
    host = host.rstrip(".")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if not HOST.match(host):
        return None
    labels = host.split(".")
    if len(labels) < 2:
        return None
    if ".".join(labels[-2:]) in MULTI_PART_SUFFIXES and len(labels) >= 3:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def resolve_domain(
    *,
    domain: str | None = None,
    website: str | None = None,
    email: str | None = None,
) -> DomainResolution:
    """Prefer an explicit domain, then the website, then a known work email's domain."""
    for method, value in (("domain", domain), ("website", website)):
        if value and (resolved := host_of(value)):
            parent = registrable_domain(resolved)
            if is_free_mail(resolved) or is_free_mail(parent):
                return DomainResolution(
                    None, method, "free_provider_domain", f"{resolved} is a free mail provider"
                )
            alternates = (parent,) if parent and parent != resolved else ()
            return DomainResolution(resolved, method, "ok", f"from {method}", alternates)
    if email:
        parsed = inspect_address(email)
        if parsed.domain:
            if is_free_mail(parsed.domain):
                return DomainResolution(
                    None,
                    "email",
                    "free_provider_domain",
                    f"{parsed.domain} is a free mail provider; a work domain is needed",
                )
            return DomainResolution(parsed.domain, "email", "ok", "from email")
    return DomainResolution(None, "none", "domain_unresolved", "no domain, website or work email")


LEGAL = re.compile(
    r"\b(inc|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|gmbh|plc|pty|lp|llp|pc|sa|"
    r"the|and|&)\b\.?",
    re.I,
)


def company_domain_guesses(company: str, tlds: tuple[str, ...] = ("com", "net", "co", "io", "us")):
    """Slug guesses from a company name ('Acme Trucking, LLC' → acmetrucking.com, ...).

    Guesses must be confirmed (MX + matching homepage) before use; see Finder.
    """
    base = LEGAL.sub(" ", company.lower())
    words = re.findall(r"[a-z0-9]+", base)
    if not words:
        return []
    slugs = ["".join(words), "-".join(words)]
    if len(words) > 1:
        slugs.append(words[0])
    seen = []
    for slug in slugs:
        for tld in tlds:
            candidate = f"{slug}.{tld}"
            if candidate not in seen and len(slug) >= 3:
                seen.append(candidate)
    return seen
