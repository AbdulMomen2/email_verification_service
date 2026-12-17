"""The simulated world: companies, people and clients' lists, all computed from numbers, so
every process agrees on the truth without sharing anything."""

import re
from hashlib import blake2b

from oikko_email.verification.routing import MailRoute, RoutingEvidence, RoutingStatus

ZONE = "oikko-load.com"
DOMAIN = re.compile(r"c(\d+)\.oikko-load\.com")
# Share of companies, in percent.
KINDS = (
    ("honest", 60), ("accept_all", 15), ("greylist", 8), ("slow", 5), ("refuse", 5), ("dead", 7),
)  # fmt: skip
FIRST = (
    "Anna Boris Clara David Elena Felix Grace Henry Irene Jacob Karen Lucas Maria Oscar Paula"
    " Peter Robert Sarah Tomas Victor Walter Xenia Yvonne Zelda Martin Monica Nadia Oliver"
).split()
NAMES = {name.lower() for name in FIRST}  # nicknames have no mailbox here
SYLLABLE = "ba ce di fo gu ka le mi no pu ra se ti vo zu har len mor ton vel".split()
PERSON = re.compile(r"([a-z]{4,})\.([a-z]{6,})")


def number(text: str) -> int:
    return int.from_bytes(blake2b(text.encode(), digest_size=6).digest())


def company(index: int) -> str:
    return f"c{index}.{ZONE}"


def kind(domain: str) -> str:
    point = number("kind:" + domain) % 100
    for name, share in KINDS:
        if point < share:
            return name
        point -= share
    raise AssertionError


def provider(domain: str) -> str:
    point = number("mx:" + domain) % 10
    return "google" if point < 3 else "microsoft365" if point < 7 else "other"


def person(domain: str, index: int) -> tuple[str, str]:
    seed = number(f"{domain}/{index}")
    last = "".join(SYLLABLE[(seed >> shift) % len(SYLLABLE)] for shift in (8, 14, 20, 26))
    return FIRST[seed % len(FIRST)], last.capitalize()


def address(domain: str, index: int) -> str:
    first, last = person(domain, index)
    return f"{first}.{last}@{domain}".lower()


def exists(email: str) -> bool:
    local, _, domain = email.partition("@")
    match = PERSON.fullmatch(local)
    return bool(match) and match[1] in NAMES and number("person:" + email) % 100 < 75


def truth(email: str) -> str:
    """valid, invalid, accept_all or refused."""
    what = kind(email.partition("@")[2])
    if what == "accept_all":
        return "accept_all"
    if what == "refuse":
        return "refused"
    return "valid" if what != "dead" and exists(email) else "invalid"


def routing(domain: str) -> RoutingEvidence:
    if not DOMAIN.fullmatch(domain) or kind(domain) == "dead":
        return RoutingEvidence(RoutingStatus.DOMAIN_NOT_FOUND)
    host = {
        "google": "aspmx.l.google.com",
        "microsoft365": f"{domain.replace('.', '-')}.mail.protection.outlook.com",
    }.get(provider(domain), f"mx.{domain}")
    return RoutingEvidence(RoutingStatus.MX_PRESENT, (MailRoute(host, 10, ("127.0.0.1",)),))


COLUMNS = "Full Name,Email,Company Domain,Ref"


def lead(tenant: str, row: int, companies: int, *, only: str | None = None) -> str:
    """One CSV row. `Ref` names its owner, so a row in the wrong place is noticed."""
    seed = number(f"{tenant}#{row}")
    point, ref = seed % 100, f"{tenant}:{row}"
    if point >= 95 and row and only is None:  # the row before once more
        previous = lead(tenant, row - 1, companies).rsplit(",", 1)[0]
        return f"{previous},{ref}"
    if point >= 91 and only is None:
        return f",broken{row},,{ref}"
    # Large companies turn up in many lists, small ones in few.
    domain = company(int(companies * ((seed >> 8) % 10_000 / 10_000) ** 2))
    if only:
        step = 0
        while kind(domain) != only:
            step += 1
            domain = company((seed + step) % companies)
    index = (seed >> 24) % 12
    first, last = person(domain, index)
    if point < 60 or only:
        return f",{address(domain, index)},,{ref}"
    if point < 80:
        return f"{first} {last},,{domain},{ref}"
    return f"{first} {last},old{index}@{domain},{domain},{ref}"


def csv_of(tenant: str, rows: int, companies: int, **options) -> bytes:
    lines = [COLUMNS, *(lead(tenant, row, companies, **options) for row in range(rows))]
    return ("\n".join(lines) + "\n").encode()
