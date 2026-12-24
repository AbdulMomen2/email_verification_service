"""The verifier waterfall: cache, local checks, DNS, provider, SMTP probe, verdict.

Cheap checks run first, so only routable, plausible addresses reach the network.
Addresses are grouped by domain so one SMTP session (and one catch-all control)
covers many recipients. Every step is recorded so users, the API and MCP clients
can see why a verdict was reached.
"""

import logging
import threading
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol

from oikko_email import settings
from oikko_email.verification.address import Address, inspect_address
from oikko_email.verification.domain_signals import assess_domain
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.pacing import CircuitOpen, Deferred, Pacer
from oikko_email.verification.providers import Kind, Provider, fingerprint, is_free_mail, is_role
from oikko_email.verification.retry import first_delay_s
from oikko_email.verification.routing import RoutingEvidence, RoutingLookup, make_lookup
from oikko_email.verification.smtp_probe import DomainProbe, SmtpProber, refusal
from oikko_email.verification.verdict import (
    VERDICT_VERSION,
    CatchAllEvidence,
    Facts,
    Outcome,
    Status,
    Step,
    catch_all_verdict,
    decide_verdict,
)

logger = logging.getLogger(__name__)
ROUTABLE = frozenset({"MX_PRESENT", "IMPLICIT_MX"})
DAY = 86_400
REFUSALS = frozenset(
    {
        MailboxEvidence.POLICY_BLOCKED,
        MailboxEvidence.TEMPORARY_FAILURE,
        MailboxEvidence.RATE_LIMITED,
        MailboxEvidence.INFRA_ERROR,
    }
)


def ttl_seconds(status: Status, sub_status: str = "") -> int | None:
    """Spec 5.14: how long a verdict is reused. UNKNOWN is never cached."""
    if sub_status == "mailbox_full":
        return first_delay_s(sub_status)  # expires before its one retry (spec 5.4)
    days = settings.get("cache_ttl_days", {}).get(status.value)
    return int(days * DAY) if days else None


@dataclass(frozen=True)
class VerifierResult:
    """The verifier's answer for one address (spec 2.2 response shape)."""

    email: str
    normalized: str | None
    mail_domain: str | None
    status: Status
    sub_status: str
    confidence: int | None
    reasons: tuple[str, ...]
    did_you_mean: str | None = None
    free_provider: bool = False
    role: bool = False
    disposable: bool = False
    mx_found: bool = False
    mx_host: str | None = None
    provider_class: str | None = None
    gateway_type: str | None = None
    is_catch_all: bool | None = None
    smtp_code: int | None = None
    enhanced_code: str | None = None
    smtp_reply: str | None = None
    retry_after_seconds: int | None = None
    from_cache: bool = False
    final: bool = True
    billable: bool = False
    verified_at: str = ""
    request_id: str | None = None
    verdict_version: str = VERDICT_VERSION
    steps: tuple[Step, ...] = ()
    # Internal: not our turn at this mail server yet, so nobody was asked.
    deferred_s: float | None = None

    def to_dict(self) -> dict:
        payload = asdict(self)
        del payload["deferred_s"]
        payload["status"] = self.status.value
        payload["reasons"] = list(self.reasons)
        payload["steps"] = [{**asdict(step), "outcome": step.outcome.value} for step in self.steps]
        return payload


def result_from_dict(payload: dict) -> VerifierResult:
    values = dict(payload)
    values = {key: value for key, value in values.items() if key in RESULT_FIELDS}
    values["status"] = Status(values["status"])
    values["reasons"] = tuple(values.get("reasons", ()))
    values["steps"] = tuple(
        Step(step["name"], Outcome(step["outcome"]), step.get("detail", ""), step.get("ms", 0))
        for step in values.get("steps", ())
    )
    return VerifierResult(**values)


RESULT_FIELDS = frozenset(VerifierResult.__dataclass_fields__)


class VerificationCache(Protocol):
    def get(self, address: str) -> dict | None: ...
    def put(self, address: str, value: dict, ttl_s: int) -> None: ...
    def get_domain(self, domain: str) -> dict | None: ...
    def put_domain(self, domain: str, value: dict, ttl_s: int) -> None: ...
    def bounced(self, address: str) -> bool: ...


class MemoryCache:
    """Thread-safe TTL cache for single-process use, tests and the CLI."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._addresses: dict[str, tuple[float, dict]] = {}
        self._domains: dict[str, tuple[float, dict]] = {}
        self.bounces: set[str] = set()

    def _read(self, table: dict, key: str) -> dict | None:
        with self._lock:
            item = table.get(key)
            if item is None or item[0] <= self._clock():
                table.pop(key, None)
                return None
            return item[1]

    def get(self, address: str) -> dict | None:
        return self._read(self._addresses, address)

    def put(self, address: str, value: dict, ttl_s: int) -> None:
        with self._lock:
            self._addresses[address] = (self._clock() + ttl_s, value)

    def get_domain(self, domain: str) -> dict | None:
        return self._read(self._domains, domain)

    def put_domain(self, domain: str, value: dict, ttl_s: int) -> None:
        with self._lock:
            self._domains[domain] = (self._clock() + ttl_s, value)

    def bounced(self, address: str) -> bool:
        return address in self.bounces


@dataclass
class _Work:
    raw: str
    address: Address
    steps: list[Step] = field(default_factory=list)
    signal_facts: dict = field(default_factory=dict)
    routing: RoutingEvidence | str | None = None
    provider: Provider | None = None
    mailbox: MailboxEvidence = MailboxEvidence.UNCHECKED
    probe: DomainProbe | None = None
    result: VerifierResult | None = None
    suppressed: bool = False
    untrusted: bool = False
    greylister: bool = False  # the domain greylisted us before this check (RETRY-1)
    deferred_s: float | None = None  # not our turn at this mail server; nobody was asked
    recheck: bool = False  # a cached verdict existed but the caller wanted a fresh one
    max_age_days: float | None = None


@dataclass(frozen=True)
class DomainFacts:
    """Domain intelligence (spec DOM-7), used by the finder and `/domains/{d}`."""

    domain: str
    routing: str | None
    mx_hosts: tuple[str, ...]
    provider: str
    probe_supported: bool
    catch_all: bool | None
    steps: tuple[Step, ...] = ()
    gateway_type: str | None = None
    accepts_mail: bool = False
    null_mx: bool = False
    greylists: bool = False
    tarpit_ms: int | None = None
    catch_all_checked_at: str | None = None


def _ms(started: float) -> int:
    return int((monotonic() - started) * 1000)


def _routing_status(routing: RoutingEvidence | str | None) -> str | None:
    if isinstance(routing, RoutingEvidence):
        return routing.status.value
    return routing


def _mx_hosts(routing: RoutingEvidence | str | None) -> tuple[str, ...]:
    if isinstance(routing, RoutingEvidence):
        return tuple(route.exchange.rstrip(".") for route in routing.routes)
    return ()


class Verifier:
    """Verify addresses. `prober=None` runs every check except the SMTP probe.

    Optional hooks keep the engine free of storage:
    - `suppressed(address)`: True for addresses on the global suppression list (R9).
    - `catch_all_evidence(address)`: non-SMTP evidence for accept-all scoring (CA-2).
    - `untrusted_providers()`: providers whose canaries drifted (PROV-2).
    - `history(attempts)`: receives one dict per probed address (SMTP-6, RETRY-2).
    - `observe(provider, probe, asked)`: receives every finished session.
    - `measured(score)`: (percent delivered, sends behind it) for an accept-all score, or None.
    """

    def __init__(
        self,
        *,
        routing: RoutingLookup | None = None,
        prober: SmtpProber | None = None,
        pacer: Pacer | None = None,
        cache: VerificationCache | None = None,
        catch_all_evidence: Callable[[str], CatchAllEvidence] | None = None,
        suppressed: Callable[[str], bool] | None = None,
        untrusted_providers: Callable[[], set[str]] | None = None,
        history: Callable[[list[dict]], None] | None = None,
        domain_workers: int = 8,
        dns_workers: int = 16,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        max_wait_s: float | None = None,
        observe: Callable[[str, DomainProbe, int], None] | None = None,
        measured: Callable[[int], tuple[int, int] | None] | None = None,
    ) -> None:
        """With `max_wait_s`, a turn further away than that is not waited for: the result
        carries `deferred_s`, and `domain_facts` raises `Deferred`."""
        self.routing = routing if routing is not None else make_lookup()
        self.prober = prober
        self.pacer = pacer or Pacer()
        self.cache = cache if cache is not None else MemoryCache()
        self.catch_all_evidence = catch_all_evidence
        self.suppressed = suppressed
        self.untrusted_providers = untrusted_providers
        self.history = history
        self.domain_workers = domain_workers
        self.dns_workers = dns_workers
        self.now = now
        self.max_wait_s = max_wait_s
        self.observe = observe
        self.measured = measured
        self._routing_lock = threading.Lock()
        self._routing_cache: dict[str, RoutingEvidence | str | None] = {}

    # ----- public API ---------------------------------------------------------

    def verify_one(self, raw: str, *, max_age_days: float | None = None) -> VerifierResult:
        return self.verify_many([raw], max_age_days=max_age_days)[0]

    def verify_many(
        self, raws: Sequence[str] | Iterable[str], *, max_age_days: float | None = None
    ) -> list[VerifierResult]:
        """`max_age_days` forces a re-check of cached verdicts older than that (CACHE-2)."""
        work = [self._local(raw, max_age_days) for raw in raws]
        pending = [item for item in work if item.result is None]
        self._resolve(pending)
        probing = [item for item in pending if item.result is None]
        by_domain: dict[str, list[_Work]] = defaultdict(list)
        for item in probing:
            by_domain[item.address.domain].append(item)
        if by_domain:
            with ThreadPoolExecutor(max(1, min(self.domain_workers, len(by_domain)))) as pool:
                list(pool.map(lambda pair: self._probe_domain(*pair), by_domain.items()))
        return [item.result or self._finish(item) for item in work]

    def quick(self, raw: str, *, max_age_days: float | None = None) -> VerifierResult | None:
        """The answer when it needs no network (cache, syntax, suppression), else None."""
        return self._local(raw, max_age_days).result

    def screen(
        self, raws: Sequence[str], *, max_age_days: float | None = None
    ) -> list[VerifierResult | None]:
        """Every answer that needs no mail server (cache, syntax, suppression, DNS), in bulk.
        None where a mail server has to be asked."""
        work = [self._local(raw, max_age_days) for raw in raws]
        self._resolve([item for item in work if item.result is None])
        return [item.result for item in work]

    def domain_facts(self, domain: str, probe: bool = True) -> DomainFacts:
        """Routing, provider, gateway and catch-all state of a domain (spec DOM-7).

        With `probe=False` an unknown catch-all state stays unknown: the caller's first
        session asks the test address alongside its own recipients, saving a session."""
        steps: list[Step] = []
        started = monotonic()
        routing = self._lookup(domain)
        status = _routing_status(routing)
        hosts = _mx_hosts(routing)
        steps.append(
            Step(
                "dns",
                Outcome.PASS if status in ROUTABLE else Outcome.FAIL,
                f"{status}: {', '.join(hosts[:2])}" if hosts else str(status),
                _ms(started),
            )
        )
        provider = fingerprint(domain, hosts)
        gateway = provider.name if provider.kind == Kind.GATEWAY else None
        steps.append(Step("provider", Outcome.INFO, provider.name))
        cached = self.cache.get_domain(domain) or {}
        catch_all = cached.get("catch_all")
        checked_at = cached.get("catch_all_checked_at")
        if (
            catch_all is None
            and probe
            and self.prober
            and provider.probe
            and status in ROUTABLE
            and isinstance(routing, RoutingEvidence)
        ):
            probe = self._session(domain, routing, provider, [], known_catch_all=None)
            catch_all = probe.catch_all if probe else None
            checked_at = self.now().isoformat(timespec="seconds") if probe else None
            if probe and probe.control:
                steps.append(
                    Step(
                        "catch_all_control",
                        Outcome.WARN if catch_all else Outcome.PASS,
                        f"{probe.control.code} {probe.control.reply[:80]}",
                        probe.elapsed_ms,
                    )
                )
            cached = self.cache.get_domain(domain) or cached
        return DomainFacts(
            domain,
            status,
            hosts,
            provider.name,
            provider.probe,
            catch_all,
            tuple(steps),
            gateway_type=gateway,
            accepts_mail=status in ROUTABLE,
            null_mx=status == "NULL_MX",
            greylists=bool(cached.get("greylists")),
            tarpit_ms=cached.get("tarpit_ms"),
            catch_all_checked_at=checked_at,
        )

    # ----- stages ---------------------------------------------------------------

    def _local(self, raw: str, max_age_days: float | None = None) -> _Work:
        started = monotonic()
        address = inspect_address(raw, allow_quoted=False)
        if address.normalized:
            # Lowercase for matching (spec CHK-1); the caller's original stays in `email`.
            address = replace(address, normalized=address.normalized.lower())
        item = _Work(raw, address, max_age_days=max_age_days)
        if address.reason != "SYNTAX_OK":
            item.steps.append(Step("syntax", Outcome.FAIL, address.reason, _ms(started)))
            item.result = self._finish(item)
            return item
        item.steps.append(Step("syntax", Outcome.PASS, "RFC 5321/6531 syntax", _ms(started)))
        if self.suppressed and self.suppressed(address.normalized):
            item.suppressed = True
            item.steps.append(Step("suppression", Outcome.FAIL, "on the suppression list"))
            item.result = self._finish(item)
            return item
        cached = self.cache.get(address.normalized)
        if cached and cached.get("sub_status") == "smtp_accepted" and self.untrusted_providers:
            if cached.get("provider_class") in self.untrusted_providers():
                cached = None  # its yes means nothing until a canary run is clean again
        if cached and not _too_old(cached, max_age_days, self.now()):
            result = replace(_restore(cached), email=raw, from_cache=True, billable=False)
            result = self._rescore_catch_all(result, address.normalized)
            item.result = replace(
                result, steps=(Step("cache", Outcome.INFO, f"from {result.verified_at}"),)
            )
            return item
        item.recheck = cached is not None
        signal = assess_domain(address)
        local = address.normalized.rsplit("@", 1)[0]
        item.signal_facts = {
            "disposable": signal.category == "DISPOSABLE",
            "free_provider": signal.category == "FREE_PROVIDER" or is_free_mail(address.domain),
            "role": is_role(local),
            "did_you_mean": signal.did_you_mean,
        }
        flags = [
            name for name in ("disposable", "free_provider", "role") if item.signal_facts[name]
        ]
        detail = ", ".join(flags) or "no risk flags"
        if signal.did_you_mean:
            detail = f"possible typo, did you mean {signal.did_you_mean}"
        outcome = Outcome.FAIL if signal.did_you_mean else Outcome.WARN if flags else Outcome.PASS
        item.steps.append(Step("domain_signals", outcome, detail))
        if signal.did_you_mean or signal.category == "PRIVACY_RELAY":
            item.result = self._finish(item)
        return item

    def _lookup(self, domain: str) -> RoutingEvidence | str | None:
        with self._routing_lock:
            if domain in self._routing_cache:
                return self._routing_cache[domain]
        value = self.routing(domain) if self.routing else None
        with self._routing_lock:
            if len(self._routing_cache) >= 50_000:
                self._routing_cache.clear()
            self._routing_cache[domain] = value
        return value

    def _resolve(self, items: list[_Work]) -> None:
        domains = sorted({item.address.domain for item in items})
        timings: dict[str, int] = {}

        def resolve(domain: str) -> None:
            started = monotonic()
            self._lookup(domain)
            timings[domain] = _ms(started)

        if domains:
            with ThreadPoolExecutor(max(1, min(self.dns_workers, len(domains)))) as pool:
                list(pool.map(resolve, domains))
        untrusted = self.untrusted_providers() if self.untrusted_providers else set()
        accepting = self._accepting(domains) if self.prober else {}
        for item in items:
            domain = item.address.domain
            item.routing = self._lookup(domain)
            status = _routing_status(item.routing)
            hosts = _mx_hosts(item.routing)
            subtype = getattr(item.routing, "error_subtype", None)
            detail = f"{status}" + (f": {', '.join(hosts[:2])}" if hosts else "")
            detail += f" ({subtype})" if subtype else ""
            outcome = Outcome.PASS if status in ROUTABLE else Outcome.FAIL
            if status is None or (status or "").startswith("DNS_"):
                outcome = Outcome.WARN
            item.steps.append(Step("dns", outcome, detail, timings.get(domain, 0)))
            if status not in ROUTABLE:
                item.result = self._finish(item)
                continue
            item.provider = fingerprint(domain, hosts)
            item.untrusted = item.provider.name in untrusted
            note = f" ({item.provider.note})" if item.provider.note else ""
            if item.untrusted:
                note += " (canary drift: accepts are not trusted)"
            item.steps.append(Step("provider", Outcome.INFO, item.provider.name + note))
            if item.signal_facts.get("disposable"):
                item.steps.append(Step("smtp", Outcome.SKIP, "disposable domain"))
                item.result = self._finish(item)
            elif not item.provider.probe:
                item.steps.append(Step("smtp", Outcome.SKIP, "provider accepts every recipient"))
                item.result = self._finish(item)
            elif self.prober is None:
                item.steps.append(Step("smtp", Outcome.SKIP, "live probing is off"))
                item.result = self._finish(item)
            elif domain in accepting and not _too_old(
                {"verified_at": accepting[domain]}, item.max_age_days, self.now()
            ):
                self._accepts_all(item)

    def _accepting(self, domains: list[str]) -> dict[str, str]:
        """Domains known to accept every address, and when that was seen."""
        facts = ((domain, self.cache.get_domain(domain) or {}) for domain in domains)
        return {d: f.get("catch_all_checked_at", "") for d, f in facts if f.get("catch_all")}

    def _apply(self, probe: DomainProbe, chunk: list[_Work]) -> None:
        for item in chunk:
            item.probe = probe
            item.mailbox = probe.evidence.get(item.address.normalized, MailboxEvidence.TIMEOUT)
            item.steps.extend(_probe_steps(probe, item.address.normalized))
            item.result = self._finish(item)
        self._record_history(probe, chunk)

    def _answered_meanwhile(self, item: _Work) -> bool:
        if item.recheck or item.max_age_days is not None:
            return False
        again = self._local(item.raw)
        if again.result is not None:
            item.result = again.result
        return again.result is not None

    def _accepts_all(self, item: _Work) -> None:
        """The server says yes to everyone, so asking about one person tells nothing."""
        item.mailbox = MailboxEvidence.CATCH_ALL
        item.steps.append(
            Step("catch_all_control", Outcome.WARN, "cached: accept-all domain, not asked again")
        )
        item.result = self._finish(item)

    def _probe_domain(self, domain: str, items: list[_Work]) -> None:
        routing = items[0].routing
        provider = items[0].provider
        facts = self.cache.get_domain(domain) or {}
        known = facts.get("catch_all")
        for item in items:
            item.greylister = bool(facts.get("greylists"))
        limit = settings.get("smtp.max_rcpt_by_provider", {}).get(getattr(provider, "name", None))
        size = min(self.prober.max_rcpt, limit or self.prober.max_rcpt)
        for start in range(0, len(items), size):
            chunk = items[start : start + size]
            if known and start:  # the first session showed that it accepts everyone
                for item in chunk:
                    self._accepts_all(item)
                continue
            addresses = [item.address.normalized for item in chunk]
            try:
                probe = self._session(
                    domain,
                    routing,
                    provider,
                    addresses,
                    known_catch_all=known,
                    answered=lambda items=chunk: all(self._answered_meanwhile(i) for i in items),
                    done=lambda probe, items=chunk: self._apply(probe, items),
                )
            except Deferred as wait:
                for item in items[start:]:
                    item.mailbox = MailboxEvidence.RATE_LIMITED
                    item.deferred_s = wait.seconds
                    item.result = replace(self._finish(item), deferred_s=wait.seconds)
                return
            if probe is None and not all(item.result for item in chunk):
                for item in chunk:
                    item.mailbox = MailboxEvidence.RATE_LIMITED
                    item.steps.append(
                        Step("smtp", Outcome.WARN, "paused: this domain refused recent probes")
                    )
                    item.result = self._finish(item)
                continue
            if probe is not None and probe.catch_all is not None:
                known = probe.catch_all

    def _session(
        self,
        domain: str,
        routing: RoutingEvidence,
        provider: Provider,
        addresses: list[str],
        *,
        known_catch_all: bool | None,
        answered: Callable[[], bool] | None = None,
        done: Callable[[DomainProbe], None] | None = None,
    ) -> DomainProbe | None:
        """One session, with everything it taught saved before the next one at this company
        may start. `answered` is asked when it is our turn: someone else may have had the
        same question while we waited. `done` receives the probe."""
        try:
            checks = len(addresses) + (known_catch_all is None)
            with self.pacer.slot(domain, provider.name, self.max_wait_s, checks) as address:
                if answered and answered():
                    return None
                prober = self.prober.through(address) if address else self.prober
                facts = self.cache.get_domain(domain) or {} if known_catch_all is None else {}
                probe = prober.probe_domain(
                    domain,
                    routing.routes,
                    addresses,
                    known_catch_all=known_catch_all,
                    # Greylisting servers remember who asked about whom: ask the same again.
                    control=facts.get("control_address"),
                )
                self._learn(domain, routing, provider, probe)
                self._observed(provider, probe, checks)
                if done:
                    done(probe)
        except CircuitOpen:
            return None
        return probe

    def _observed(self, provider: Provider, probe: DomainProbe, asked: int) -> None:
        if self.observe is None:
            return
        try:
            self.observe(provider.name, probe, asked)
        except Exception:  # statistics must never break verification
            logger.exception("provider_statistics_failed")

    def with_measured(self, score: int | None, reasons: list[str]) -> int | None:
        """An accept-all score is an estimate until enough real sends back it."""
        if score is None or not any(r.startswith("catch_all_score:") for r in reasons):
            return score
        found = self.measured(score) if self.measured else None
        reasons.append(f"measured_on:{found[1]}" if found else "score_is_an_estimate")
        return found[0] if found else score

    def _learn(
        self, domain: str, routing: RoutingEvidence, provider: Provider, probe: DomainProbe
    ) -> None:
        """Tell the pacer how it went, and keep what it showed about the domain."""
        values = list(probe.evidence.values())
        refused = bool(values) and all(value in REFUSALS for value in values)
        rate_limited = any(value == MailboxEvidence.RATE_LIMITED for value in values)
        if probe.control and probe.control.evidence == MailboxEvidence.RATE_LIMITED:
            rate_limited = True
        blocked, listed = refusal(probe)
        self.pacer.record(
            domain,
            provider.name,
            refused or (probe.error is not None and not probe.replies),
            rate_limited=rate_limited,
            blocked=blocked,
            listed=listed,
            timed_out=MailboxEvidence.TIMEOUT in values and not probe.replies,
        )
        facts = dict(self.cache.get_domain(domain) or {})
        changed = False
        if probe.catch_all is not None:
            facts["catch_all"] = probe.catch_all
            facts["catch_all_checked_at"] = self.now().isoformat(timespec="seconds")
            changed = True
            facts.pop("control_address", None)
        elif probe.control_address:
            facts["control_address"] = probe.control_address
            changed = True
        greylisted = {*values, probe.control.evidence if probe.control else None}
        if MailboxEvidence.GREYLISTED in greylisted:
            facts["greylists"] = True  # RETRY-1: expect a retry next time
            changed = True
        if probe.tarpit:
            facts["tarpit_ms"] = probe.slowest_ms
            changed = True
        if changed:
            facts.update(
                provider_class=provider.name,
                mx_hosts=list(_mx_hosts(routing)),
                gateway_type=provider.name if provider.kind == Kind.GATEWAY else None,
            )
            ttl = int(settings.get("cache_ttl_days.catch_all", 14) * DAY)
            self.cache.put_domain(domain, facts, ttl)

    def _record_history(self, probe: DomainProbe, chunk: list[_Work]) -> None:
        if self.history is None:
            return
        attempts = []
        for item in chunk:
            reply = probe.replies.get(item.address.normalized)
            result = item.result
            attempts.append(
                {
                    "email": item.address.normalized,
                    "status": result.status.value,
                    "sub_status": result.sub_status,
                    "smtp_code": reply.code if reply else None,
                    "enhanced_code": reply.enhanced if reply else None,
                    "reply_text": (reply.reply if reply else probe.error or "")[:512],
                    "mx_used": probe.mx_host,
                    "probe_ip": probe.probe_ip,
                    "latency_ms": reply.latency_ms if reply else probe.elapsed_ms,
                    "confidence": result.confidence,
                    "reasons": list(result.reasons),
                    "provider_class": result.provider_class,
                }
            )
        try:
            self.history(attempts)
        except Exception:  # history must never break verification
            logger.exception("attempt_history_failed attempts=%d", len(attempts))

    def _rescore_catch_all(self, result: VerifierResult, address: str) -> VerifierResult:
        """A saved accept-all answer keeps its mail-server fact, but its score follows the
        evidence as it stands now: a page may have published the address since."""
        if not result.sub_status.startswith("catch_all_") or not self.catch_all_evidence:
            return result
        evidence = replace(self.catch_all_evidence(address), bounced=self.cache.bounced(address))
        verdict = catch_all_verdict(evidence, "random_address_accepted")
        scored = ("random_address_accepted", "catch_all_score:", "pattern_probability:",
                  "evidence_score:", "delivered_recently:", "employment_fresh", "bounced_recently",
                  "measured_on:", "score_is_an_estimate")  # fmt: skip
        reasons = list(verdict.reasons)
        confidence = self.with_measured(verdict.confidence, reasons)
        kept = [reason for reason in result.reasons if not reason.startswith(scored)]
        return replace(
            result,
            status=verdict.status,
            sub_status=verdict.sub_status,
            confidence=confidence,
            reasons=(*reasons[:-1], *kept, reasons[-1]),
        )

    def _finish(self, item: _Work) -> VerifierResult:
        address = item.address
        facts = item.signal_facts
        status = _routing_status(item.routing)
        evidence = CatchAllEvidence()
        accept_all_path = item.mailbox == MailboxEvidence.CATCH_ALL or bool(
            item.provider and not item.provider.probe
        )
        if address.normalized and not item.suppressed:
            bounced = self.cache.bounced(address.normalized)
            if accept_all_path and self.catch_all_evidence:
                evidence = self.catch_all_evidence(address.normalized)
            evidence = replace(evidence, bounced=bounced or evidence.bounced)
        verdict = decide_verdict(
            Facts(
                syntax=address.reason,
                routing=status,
                mailbox=item.mailbox,
                disposable=facts.get("disposable", False),
                role=facts.get("role", False),
                free_provider=facts.get("free_provider", False),
                did_you_mean=facts.get("did_you_mean"),
                provider_accepts_all=bool(item.provider and not item.provider.probe),
                suppressed=item.suppressed,
                untrusted_provider=item.untrusted,
                catch_all=evidence,
            )
        )
        outcome = {
            Status.VALID: Outcome.PASS,
            Status.INVALID: Outcome.FAIL,
            Status.DO_NOT_MAIL: Outcome.FAIL,
        }.get(verdict.status, Outcome.WARN)
        shown = "" if verdict.confidence is None else f" · confidence {verdict.confidence}"
        steps = (
            *item.steps,
            Step("verdict", outcome, f"{verdict.status.value} ({verdict.sub_status}){shown}"),
        )
        probe = item.probe
        reply = probe.replies.get(address.normalized) if probe and address.normalized else None
        hosts = _mx_hosts(item.routing)
        reasons = list(verdict.reasons)
        if reply and reply.code:
            reasons.insert(0, f"smtp_{reply.code}")
        if probe and probe.control and probe.catch_all is False:
            reasons.append("random_address_rejected")
        if item.provider:
            reasons.append(f"provider:{item.provider.name}")
        confidence = self.with_measured(verdict.confidence, reasons)
        retry_after = first_delay_s(verdict.sub_status, known_greylister=item.greylister)
        if item.mailbox == MailboxEvidence.RATE_LIMITED:
            retry_after = int(settings.get("pacing.rate_limit_backoff_min") * 60)
        if item.greylister and verdict.sub_status == "greylisted":
            reasons.append("domain_greylists")
        result = VerifierResult(
            email=item.raw,
            normalized=address.normalized,
            mail_domain=address.domain,
            status=verdict.status,
            sub_status=verdict.sub_status,
            confidence=confidence,
            reasons=tuple(dict.fromkeys(reasons)),
            did_you_mean=facts.get("did_you_mean"),
            free_provider=facts.get("free_provider", False),
            role=facts.get("role", False),
            disposable=facts.get("disposable", False),
            mx_found=status in ROUTABLE,
            mx_host=(probe.mx_host if probe and probe.mx_host else hosts[0] if hosts else None),
            provider_class=item.provider.name if item.provider else None,
            gateway_type=(
                item.provider.name if item.provider and item.provider.kind == Kind.GATEWAY else None
            ),
            is_catch_all=(
                probe.catch_all
                if probe
                else True
                if item.mailbox == MailboxEvidence.CATCH_ALL
                else None
            ),
            smtp_code=reply.code if reply else None,
            enhanced_code=reply.enhanced if reply else None,
            smtp_reply=reply.reply if reply else None,
            retry_after_seconds=retry_after,
            final=retry_after is None or verdict.status != Status.UNKNOWN,
            # API-9: re-checking inside the cache TTL is not billed again.
            billable=verdict.status == Status.VALID,
            verified_at=self.now().isoformat(timespec="seconds"),
            steps=steps,
        )
        ttl = ttl_seconds(result.status, result.sub_status)
        if ttl and address.normalized and not item.suppressed:
            self.cache.put(address.normalized, result.to_dict(), ttl)
        return result


def _too_old(cached: dict, max_age_days: float | None, now: datetime) -> bool:
    if max_age_days is None:
        return False
    try:
        verified = datetime.fromisoformat(cached.get("verified_at") or "")
    except ValueError:
        return True
    return (now - verified).total_seconds() > max_age_days * DAY


def _restore(payload: dict) -> VerifierResult:
    return result_from_dict(payload)


def _probe_steps(probe: DomainProbe, address: str) -> list[Step]:
    tls = ", TLS" if probe.tls else ""
    tarpit = f", slow server ({probe.slowest_ms} ms)" if probe.tarpit else ""
    steps = [
        Step(
            "smtp_connect",
            Outcome.PASS if probe.banner.startswith("220") else Outcome.WARN,
            f"{probe.mx_host} [{probe.mx_ip}]{tls}{tarpit}: "
            f"{probe.banner[:60] or probe.error or ''}",
            probe.elapsed_ms,
        )
    ]
    if probe.control is not None:
        steps.append(
            Step(
                "catch_all_control",
                Outcome.WARN if probe.catch_all else Outcome.PASS,
                f"random address → {probe.control.code} "
                + (
                    "accepted (accept-all domain)"
                    if probe.catch_all
                    else "rejected"
                    if probe.catch_all is False
                    else "no clear answer"
                ),
            )
        )
    elif probe.catch_all is not None:
        steps.append(
            Step(
                "catch_all_control",
                Outcome.INFO,
                "cached: " + ("accept-all domain" if probe.catch_all else "rejects unknown users"),
            )
        )
    reply = probe.replies.get(address)
    if reply:
        steps.append(
            Step(
                "rcpt",
                Outcome.INFO,
                f"{reply.code} {reply.reply[:120]} → {probe.evidence.get(address, reply.evidence)}",
                reply.latency_ms,
            )
        )
    elif probe.error:
        steps.append(Step("rcpt", Outcome.WARN, f"no answer: {probe.error}"))
    return steps
