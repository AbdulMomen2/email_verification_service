"""Bounded, DNS-only mail routing evidence."""

import os
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from ipaddress import ip_address, ip_network
from threading import Lock
from time import monotonic

from dns.exception import DNSException, Timeout
from dns.resolver import NXDOMAIN, LRUCache, NoAnswer, NoNameservers, Resolver


class RoutingStatus(StrEnum):
    MX_PRESENT = "MX_PRESENT"
    IMPLICIT_MX = "IMPLICIT_MX"
    DOMAIN_NOT_FOUND = "DOMAIN_NOT_FOUND"
    NO_MAIL_SERVER = "NO_MAIL_SERVER"
    NULL_MX = "NULL_MX"
    MALFORMED_MX = "MALFORMED_MX"
    MX_NO_ADDRESS = "MX_NO_ADDRESS"
    DESTINATION_BLOCKED = "DNS_DESTINATION_BLOCKED"
    TIMEOUT = "DNS_TIMEOUT"
    TEMPORARY_FAILURE = "DNS_TEMPORARY_FAILURE"
    BUDGET_EXHAUSTED = "DNS_BUDGET_EXHAUSTED"


RETRYABLE_ROUTING = frozenset(
    {
        RoutingStatus.TIMEOUT,
        RoutingStatus.TEMPORARY_FAILURE,
        RoutingStatus.BUDGET_EXHAUSTED,
    }
)


@dataclass(frozen=True)
class MailRoute:
    exchange: str
    preference: int
    addresses: tuple[str, ...]


@dataclass(frozen=True)
class RoutingEvidence:
    status: RoutingStatus
    routes: tuple[MailRoute, ...] = ()
    blocked_addresses: int = 0
    mx_truncated: bool = False
    # Telemetry: why a lookup failed, how long it took, and which resolvers answered.
    error_subtype: str | None = field(default=None, compare=False)
    elapsed_ms: int = field(default=0, compare=False)
    resolver: str | None = field(default=None, compare=False)


def error_subtype(error: BaseException) -> str:
    if isinstance(error, Timeout):
        return "TIMEOUT"
    if isinstance(error, NoNameservers):
        text = str(error)
        for code in ("SERVFAIL", "REFUSED"):
            if code in text:
                return code
        return "NO_NAMESERVERS"
    return "OTHER"


RoutingLookup = Callable[[str], RoutingEvidence | str | None]


def is_public_destination(value: str) -> bool:
    address = ip_address(value)
    if address.version == 6 and (
        address.ipv4_mapped is not None
        or address.sixtofour is not None
        or address.teredo is not None
        or address in NAT64
        or address in LOCAL_NAT64
    ):
        return False
    return address.is_global and not address.is_multicast and not address.is_reserved


NAT64 = ip_network("64:ff9b::/96")
LOCAL_NAT64 = ip_network("64:ff9b:1::/48")


def lookup_routing(domain: str, resolver: Resolver, *, budget: float = 3) -> RoutingEvidence:
    started = monotonic()
    evidence = _lookup_routing(domain, resolver, budget)
    return replace(
        evidence,
        elapsed_ms=int((monotonic() - started) * 1000),
        resolver=_describe(resolver),
    )


def _describe(resolver: Resolver) -> str | None:
    servers = getattr(resolver, "nameservers", None)
    if not isinstance(servers, list | tuple):
        return None
    return ",".join(str(server) for server in servers[:3]) or None


def _lookup_routing(domain: str, resolver: Resolver, budget: float) -> RoutingEvidence:
    deadline = monotonic() + budget

    def query(name: str, kind: str):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise Timeout
        return resolver.resolve(name, kind, search=False, lifetime=remaining)

    def addresses(name: str) -> tuple[tuple[str, ...], int, RoutingStatus | None]:
        allowed = set()
        blocked = set()
        failure = None
        for kind in ("A", "AAAA"):
            try:
                for record in query(name, kind):
                    value = record.address
                    (allowed if is_public_destination(value) else blocked).add(value)
            except (NXDOMAIN, NoAnswer):
                continue
            except Timeout:
                failure = RoutingStatus.TIMEOUT
            except DNSException:
                failure = failure or RoutingStatus.TEMPORARY_FAILURE
        return tuple(sorted(allowed)), len(blocked), failure

    try:
        mx = sorted(
            {
                (record.preference, record.exchange.to_text().lower())
                for record in query(domain, "MX")
            }
        )
    except NXDOMAIN:
        return RoutingEvidence(RoutingStatus.DOMAIN_NOT_FOUND)
    except NoAnswer:
        mx = []
    except Timeout:
        return RoutingEvidence(RoutingStatus.TIMEOUT, error_subtype="TIMEOUT")
    except DNSException as error:
        return RoutingEvidence(RoutingStatus.TEMPORARY_FAILURE, error_subtype=error_subtype(error))

    if mx == [(0, ".")]:
        return RoutingEvidence(RoutingStatus.NULL_MX)
    if any(exchange == "." for _, exchange in mx):
        return RoutingEvidence(RoutingStatus.MALFORMED_MX)

    implicit = not mx
    candidates = mx or [(0, domain)]
    routes = []
    blocked = 0
    failure = None
    truncated = len(candidates) > 5
    for preference, exchange in candidates[:5]:
        public, count, error = addresses(exchange)
        blocked += count
        failure = error or failure
        if public:
            routes.append(MailRoute(exchange, preference, public))
    if routes:
        status = RoutingStatus.IMPLICIT_MX if implicit else RoutingStatus.MX_PRESENT
    elif failure:
        status = failure
    elif truncated:
        status = RoutingStatus.BUDGET_EXHAUSTED
    elif blocked:
        status = RoutingStatus.DESTINATION_BLOCKED
    else:
        status = RoutingStatus.NO_MAIL_SERVER if implicit else RoutingStatus.MX_NO_ADDRESS
    return RoutingEvidence(status, tuple(routes), blocked, truncated)


def configured_nameservers() -> list[str]:
    """Explicit resolvers from OIKKO_DNS_RESOLVERS (comma-separated IPs), else the system's."""
    values = [value.strip() for value in os.getenv("OIKKO_DNS_RESOLVERS", "").split(",")]
    servers = [value for value in values if value]
    for server in servers:
        ip_address(server)
    return servers


def _cached_resolver(max_size: int = 16_384) -> Resolver:
    servers = configured_nameservers()
    resolver = Resolver(configure=not servers)
    if servers:
        resolver.nameservers = servers
    resolver.cache = LRUCache(max_size=max_size)
    return resolver


class TenantRoutingCache:
    """Reuse TTL-aware RRsets with bounded tenant isolation and single-flight stripes."""

    def __init__(self, resolver_factory: Callable[[], Resolver] | None = None) -> None:
        self._factory = resolver_factory or (lambda: _cached_resolver(4096))
        self._resolvers: OrderedDict[str, Resolver] = OrderedDict()
        self._gate = Lock()
        self._stripes = tuple(Lock() for _ in range(256))

    def lookup(self, tenant: str, domain: str, budget: float) -> RoutingEvidence:
        deadline = monotonic() + budget
        stripe = self._stripes[hash((tenant, domain)) % len(self._stripes)]
        if not stripe.acquire(timeout=max(0, budget)):
            return RoutingEvidence(RoutingStatus.BUDGET_EXHAUSTED)
        try:
            with self._gate:
                resolver = self._resolvers.get(tenant)
                if resolver is None:
                    resolver = self._factory()
                    self._resolvers[tenant] = resolver
                self._resolvers.move_to_end(tenant)
                if len(self._resolvers) > 16:
                    self._resolvers.popitem(last=False)
            remaining = deadline - monotonic()
            if remaining <= 0:
                return RoutingEvidence(RoutingStatus.BUDGET_EXHAUSTED)
            return lookup_routing(domain, resolver, budget=remaining)
        finally:
            stripe.release()


PROCESS_ROUTING = TenantRoutingCache()


def make_lookup(
    *, job_budget: float | None = None, query_budget: float = 3, tenant: str | None = None
) -> RoutingLookup:
    resolver = _cached_resolver() if tenant is None else None
    deadline = None

    def lookup(domain: str) -> RoutingEvidence:
        nonlocal deadline
        budget = query_budget
        if job_budget is not None:
            if deadline is None:
                deadline = monotonic() + job_budget
            budget = min(budget, deadline - monotonic())
            if budget <= 0:
                return RoutingEvidence(RoutingStatus.BUDGET_EXHAUSTED)
        if resolver is not None:
            return lookup_routing(domain, resolver, budget=budget)
        return PROCESS_ROUTING.lookup(tenant, domain, budget)

    return lookup
