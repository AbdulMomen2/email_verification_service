"""Probe identity and health: can this host verify mailboxes honestly right now?

A verifier is only as good as its source IP. Without outbound port 25, every check
is UNKNOWN. Without a matching PTR, or on a blocklist (for example the Spamhaus PBL
for home connections), Microsoft and gateways refuse probes. These checks run
before live jobs and are shown on the Probe health page.
"""

import os
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import ip_address

import dns.resolver
import dns.reversename
from dns.exception import DNSException

from oikko_email.verification.address import inspect_address
from oikko_email.verification.smtp_probe import ProbeIdentity

PORT25_TARGET = "gmail-smtp-in.l.google.com"
MYIP_RESOLVERS = ["208.67.222.222", "208.67.220.220"]
DNSBLS = {
    "zen.spamhaus.org": "Spamhaus ZEN",
    "b.barracudacentral.org": "Barracuda",
    "bl.spamcop.net": "SpamCop",
}
LISTED_TEST = "2.0.0.127"  # 127.0.0.2, listed everywhere (RFC 5782)
# Spamhaus ignores public DNS resolvers; its own public mirrors answer a server directly.
DIRECT_MIRRORS = {
    "zen.spamhaus.org": ("a.gns.spamhaus.org", "b.gns.spamhaus.org", "c.gns.spamhaus.org"),
    "dbl.spamhaus.org": ("a.gns.spamhaus.org", "b.gns.spamhaus.org", "c.gns.spamhaus.org"),
}
# Lists of sending domains. A listed HELO or MAIL FROM domain gets our checks refused, and it
# can spread to the parent domain that real campaigns send from.
DOMAIN_LISTS = {"dbl.spamhaus.org": ("Spamhaus DBL", "dbltest.com")}
SPAMHAUS_PBL = {"127.0.0.10", "127.0.0.11"}

Query = Callable[[str, str], list[str]]
Connect = Callable[[str, int, float], str]


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # pass | warn | fail | unknown
    detail: str


@dataclass(frozen=True)
class HealthReport:
    ready: bool
    public_ip: str | None
    checks: tuple[Check, ...] = field(default_factory=tuple)
    healthy: str = "Live probing is healthy"

    @property
    def summary(self) -> str:
        failing = [check.name for check in self.checks if check.status == "fail"]
        if failing:
            return "Live probing is blocked: " + ", ".join(failing)
        warnings = [check.name for check in self.checks if check.status == "warn"]
        if warnings:
            return "Live probing works, with more UNKNOWN results expected: " + ", ".join(warnings)
        return self.healthy


def identity_from_environment() -> ProbeIdentity | None:
    helo = os.getenv("OIKKO_PROBE_HELO", "").strip()
    mail_from = os.getenv("OIKKO_PROBE_MAIL_FROM", "").strip()
    if not helo or not mail_from:
        return None
    return ProbeIdentity(helo, mail_from)


def default_query(name: str, kind: str, nameservers: list[str] | None = None) -> list[str]:
    resolver = dns.resolver.Resolver(configure=not nameservers)
    if nameservers:
        resolver.nameservers = nameservers
    try:
        return [record.to_text().rstrip(".") for record in resolver.resolve(name, kind, lifetime=5)]
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []


def default_connect(host: str, port: int, timeout: float) -> str:
    with socket.create_connection((host, port), timeout=timeout) as connection:
        connection.settimeout(timeout)
        banner = connection.recv(512).decode("utf-8", "replace").strip()
        try:
            connection.sendall(b"QUIT\r\n")
        except OSError:
            pass
        return banner


def check_health(
    identity: ProbeIdentity | None,
    *,
    query: Query | None = None,
    public_ip_query: Callable[[], str | None] | None = None,
    connect: Connect = default_connect,
    direct: Callable[[str], Query | None] | None = None,
) -> HealthReport:
    if query is None:
        query, direct = default_query, direct or mirror_query
    checks: list[Check] = []

    if identity is None:
        checks.append(
            Check(
                "identity",
                "fail",
                "Set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM to a domain you control",
            )
        )
    else:
        parsed = inspect_address(identity.mail_from)
        if parsed.domain is None:
            checks.append(Check("identity", "fail", "OIKKO_PROBE_MAIL_FROM is not a valid address"))
        else:
            checks.append(Check("identity", "pass", f"HELO {identity.helo}, MAIL FROM domain set"))

    try:
        banner = connect(PORT25_TARGET, 25, 8)
        ok = banner.startswith("220")
        checks.append(
            Check(
                "port_25",
                "pass" if ok else "fail",
                "Outbound port 25 reaches public MX" if ok else f"Unexpected banner: {banner[:80]}",
            )
        )
    except OSError as error:
        checks.append(
            Check("port_25", "fail", f"Outbound port 25 is blocked ({type(error).__name__})")
        )

    try:
        public_ip = (public_ip_query or _public_ip)()
    except DNSException:
        public_ip = None
    if public_ip is None:
        checks.append(Check("public_ip", "unknown", "Could not discover the public IP"))
    else:
        checks.append(Check("public_ip", "pass", public_ip))
        checks.extend(_reverse_dns(public_ip, identity, query))
        checks.extend(_blocklists(public_ip, query, direct))
    if identity is not None:
        checks.extend(_domain_blocklists(_identity_domains(identity), query, direct))

    ready = not any(check.status == "fail" for check in checks)
    return HealthReport(ready, public_ip, tuple(checks))


def listed_on(identity: ProbeIdentity | None = None) -> str | None:
    """Why probing should stop: this address, or the HELO or MAIL FROM domain, is on a
    blocklist. None when they are clean."""
    checks = []
    if identity is not None:
        checks += _domain_blocklists(_identity_domains(identity), default_query, mirror_query)
    ip = _public_ip()
    if ip is not None:
        checks += _blocklists(ip, default_query, mirror_query)
    listed = [c.detail for c in checks if c.status in {"fail", "warn"}]
    return listed[0] if listed else None


def sender_domain_listing(identity: ProbeIdentity) -> str | None:
    """The first domain blocklist entry for our HELO or MAIL FROM domain, or None."""
    checks = _domain_blocklists(_identity_domains(identity), default_query, mirror_query)
    listed = [check.detail for check in checks if check.status == "fail"]
    return listed[0] if listed else None


def _identity_domains(identity: ProbeIdentity) -> list[str]:
    domains = [identity.helo.strip().strip("[]").lower()]
    parsed = inspect_address(identity.mail_from)
    if parsed.domain:
        domains.append(parsed.domain.lower())
    # IP literals ("[1.2.3.4]") are not domains.
    return list(dict.fromkeys(d for d in domains if d and not d.replace(".", "").isdigit()
                              and ":" not in d))  # fmt: skip


def _domain_blocklists(
    domains: list[str], query: Query, direct: Callable[[str], Query | None] | None = None
) -> list[Check]:
    checks = []
    for zone, (label, test) in DOMAIN_LISTS.items():
        for domain in domains:
            try:
                answers = query(f"{domain}.{zone}", "A")
                silent = not answers and not query(f"{test}.{zone}", "A")
                refused = any(a.startswith("127.255.255.") for a in answers)
                # Public resolvers often get no answer from this list: always ask its servers.
                if direct and (mirror := direct(zone)):
                    answers = mirror(f"{domain}.{zone}", "A")
                    silent = not answers and not mirror(f"{test}.{zone}", "A")
                    refused = any(a.startswith("127.255.255.") for a in answers)
            except DNSException:
                checks.append(Check(f"dbl:{domain}", "unknown", f"{label} lookup failed"))
                continue
            if silent or refused:
                checks.append(Check(f"dbl:{domain}", "unknown", f"{label} did not answer"))
            elif answers:
                checks.append(
                    Check(f"dbl:{domain}", "fail", f"{domain} is listed on {label}: {answers[0]}")
                )
            else:
                checks.append(Check(f"dbl:{domain}", "pass", f"{domain} not on {label}"))
    return checks


def _public_ip() -> str | None:
    """Ask Google's and OpenDNS's authoritative servers which address the query came from."""
    for name, kind, servers in (
        ("o-o.myaddr.l.google.com", "TXT", ["216.239.32.10"]),
        ("myip.opendns.com", "A", MYIP_RESOLVERS),
    ):
        try:
            answers = default_query(name, kind, servers)
        except DNSException:
            continue
        for answer in answers:
            value = answer.strip('"')
            try:
                ip_address(value)
            except ValueError:
                continue
            return value
    return None


def _reverse_dns(ip: str, identity: ProbeIdentity | None, query: Query) -> list[Check]:
    try:
        names = query(dns.reversename.from_address(ip).to_text(), "PTR")
    except DNSException:
        return [Check("ptr", "unknown", "PTR lookup failed")]
    if not names:
        return [
            Check(
                "ptr",
                "warn",
                "No PTR record; Microsoft and gateways often refuse such hosts",
            )
        ]
    name = names[0]
    try:
        forward = query(name, "AAAA" if ip_address(ip).version == 6 else "A")
    except DNSException:
        forward = []
    checks = [
        Check(
            "ptr",
            "pass" if ip in forward else "warn",
            f"{name} (forward-confirmed)" if ip in forward else f"{name} does not resolve back",
        )
    ]
    if identity and identity.helo.lower() != name.lower():
        checks.append(Check("helo_matches_ptr", "warn", "HELO name differs from the PTR name"))
    return checks


def mirror_query(zone: str) -> Query | None:
    """Ask a list's own public servers, for lists that ignore public resolvers. Its servers
    do not always agree (a new listing spreads slowly), so every server that answers the
    list's test entry is asked and their answers are combined: one listing is enough."""
    test = {"zen.spamhaus.org": LISTED_TEST}.get(zone) or DOMAIN_LISTS.get(zone, ("", ""))[1]
    live = []
    for host in DIRECT_MIRRORS.get(zone, ()):
        try:
            servers = default_query(host, "A")
        except DNSException:
            continue
        for server in servers:
            try:
                if not test or default_query(f"{test}.{zone}", "A", [server]):
                    live.append(server)
            except DNSException:
                continue
    if not live:
        return None

    def ask(name: str, kind: str) -> list[str]:
        answers: list[str] = []
        for server in live:
            try:
                answers += default_query(name, kind, [server])
            except DNSException:
                continue
        return list(dict.fromkeys(answers))

    return ask


def _blocklists(
    ip: str, query: Query, direct: Callable[[str], Query | None] | None = None
) -> list[Check]:
    address = ip_address(ip)
    if address.version != 4:
        return [Check("blocklists", "unknown", "Blocklist checks run for IPv4 only")]
    reversed_ip = ".".join(reversed(ip.split(".")))
    checks = []
    for zone, label in DNSBLS.items():
        try:
            answers, silent = _ask_list(query, reversed_ip, zone)
            refused = any(answer.startswith("127.255.255.") for answer in answers)
            if (silent or refused) and direct and (mirror := direct(zone)):
                answers, silent = _ask_list(mirror, reversed_ip, zone)
        except DNSException:
            checks.append(Check(f"dnsbl:{zone}", "unknown", f"{label} lookup failed"))
            continue
        if silent:
            checks.append(
                Check(f"dnsbl:{zone}", "unknown", f"{label} does not answer this server's DNS")
            )
        elif not answers:
            checks.append(Check(f"dnsbl:{zone}", "pass", f"Not listed on {label}"))
        elif any(answer.startswith("127.255.255.") for answer in answers):
            checks.append(
                Check(f"dnsbl:{zone}", "unknown", f"{label} refused the query (public resolver)")
            )
        elif set(answers) <= SPAMHAUS_PBL:
            checks.append(
                Check(
                    f"dnsbl:{zone}",
                    "warn",
                    "Listed on the Spamhaus PBL (dynamic or residential IP); expect more UNKNOWN",
                )
            )
        else:
            checks.append(Check(f"dnsbl:{zone}", "fail", f"Listed on {label}: {answers[0]}"))
    return checks


def _ask_list(query: Query, reversed_ip: str, zone: str) -> tuple[list[str], bool]:
    """The list's answers, and whether it is silent. "Not found" means clean only if the list
    answers us at all: every list has the test entry, and some ignore DNS servers they do not
    know."""
    answers = query(f"{reversed_ip}.{zone}", "A")
    return answers, not answers and not query(f"{LISTED_TEST}.{zone}", "A")
