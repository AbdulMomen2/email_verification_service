"""Shared, configured instances of the verifier and finder for API, MCP and workers.

Modes:
- live: OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM are set → real SMTP probes.
- fixture: OIKKO_PROBE_FIXTURE=1 → the loopback fixture (demos and tests).
- offline: neither → every check except the SMTP probe (results end UNKNOWN).

Live checks with a database share one pacer state across all processes and machines
(`saas/pacing_store.py`); otherwise one in-memory Pacer serves the whole process.
"""

import logging
import os
import threading
from time import monotonic

from oikko_email import settings
from oikko_email.finder.engine import Finder
from oikko_email.finder.learn import MemoryPatternStore
from oikko_email.finder.web_evidence import WebCollector
from oikko_email.verification.engine import MemoryCache, Verifier
from oikko_email.verification.identity import HealthReport, check_health, identity_from_environment
from oikko_email.verification.pacing import Pacer, PacingSettings
from oikko_email.verification.routing import make_lookup
from oikko_email.verification.smtp_fixture import FixtureServer, fixture_lookup
from oikko_email.verification.smtp_probe import ProbeIdentity, SmtpProber

logger = logging.getLogger(__name__)
LISTED_RECHECK_S = 900


def _truthy(name: str, default: str = "") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


class Services:
    def __init__(
        self,
        store=None,
        *,
        identity: ProbeIdentity | None = None,
        fixture: FixtureServer | None = None,
        web: bool = True,
        web_collector: WebCollector | None = None,
        pacer=None,
    ) -> None:
        self.store = store
        self.identity = identity
        self.fixture = fixture
        self.pacer = pacer or self._make_pacer()
        live = identity is not None and fixture is None  # never asks outside services in tests
        from oikko_email.verification.second_opinion import from_environment

        self.second_opinion = from_environment(os.environ) if live else None
        self.web = web_collector if web_collector is not None else (_web(live) if web else None)
        self._memory_caches: dict[str, MemoryCache] = {}
        self._memory_patterns = MemoryPatternStore()
        from oikko_email.finder.segments import MemorySegmentStore

        self._memory_segments = MemorySegmentStore()
        self._lock = threading.Lock()
        self._health: tuple[float, HealthReport] | None = None
        self._routing = fixture_lookup if fixture else make_lookup()
        self._lookups = None
        self._estimator = None
        self._measured: tuple[float, dict] | None = None
        self._untrusted: tuple[float, set[str]] | None = None
        self._listed: tuple[float, str | None] | None = None

    def _make_pacer(self):
        pacing = PacingSettings(global_sessions=int(os.getenv("OIKKO_PROBE_CONCURRENCY", "8")))
        if self.fixture is not None:  # the loopback fixture needs no politeness delays
            return Pacer(pacing, sleeper=lambda _: None)
        if self.store is None or self.identity is None:
            return Pacer(pacing)
        from oikko_email.saas.pacing_store import PostgresPacer, addresses_from_settings

        return PostgresPacer(self.store, addresses_from_settings(self.identity), pacing)

    @classmethod
    def from_environment(cls, store=None) -> "Services":
        fixture = None
        if _truthy("OIKKO_PROBE_FIXTURE"):
            from oikko_email.verification.smtp_fixture import start_fixture

            fixture = start_fixture()
        return cls(
            store,
            identity=identity_from_environment(),
            fixture=fixture,
            web=_truthy("OIKKO_FINDER_WEB", "1") and fixture is None,
        )

    @property
    def mode(self) -> str:
        if self.fixture is not None:
            return "fixture"
        return "live" if self.identity else "offline"

    def _cache(self, tenant: str):
        if self.store is not None:
            from oikko_email.saas.verifier_store import PostgresVerifierCache

            return PostgresVerifierCache(self.store, tenant)
        with self._lock:
            return self._memory_caches.setdefault(tenant, MemoryCache())

    def _prober(self) -> SmtpProber | None:
        if self.fixture is not None:
            return SmtpProber(
                ProbeIdentity("probe.oikko-probe.com", "verify@oikko-probe.com"),
                port=self.fixture.port,
                allow_private=True,
                connect_timeout=2,
            )
        if self.identity is not None and not self.probing_paused():
            return SmtpProber(self.identity)
        return None

    def probing_paused(self) -> str | None:
        """Why mail servers must not be asked now: the operator's switch, or our HELO or
        MAIL FROM domain on a domain blocklist (checked at most every 15 minutes). Probing
        from a listed domain gets refused and can spread the listing to the parent domain."""
        if _truthy("OIKKO_PROBE_PAUSED"):
            return "paused by the operator (OIKKO_PROBE_PAUSED)"
        if self.store is not None:
            from oikko_email.saas.operator_store import PROBING_PAUSED, OperatorStore

            try:
                paused = OperatorStore(self.store).setting(PROBING_PAUSED)
            except Exception:  # before the first migration, or the database is down
                paused = None
            if paused:
                return paused
        if self.identity is None or self.fixture is not None:
            return None
        with self._lock:
            if self._listed and monotonic() - self._listed[0] < LISTED_RECHECK_S:
                return self._listed[1]
        from oikko_email.verification.identity import sender_domain_listing

        try:
            reason = sender_domain_listing(self.identity)
        except Exception:  # a failed lookup must not stop the service; ask again soon
            logger.exception("sender_listing_check_failed")
            reason = None
        with self._lock:
            self._listed = (monotonic(), reason)
        if reason:
            logger.warning("probing_paused reason=%s", reason)
        return reason

    def verifier(self, tenant: str, *, patient: bool = True) -> Verifier:
        """`patient=False` for queued work: a long wait for a mail server is handed back."""
        return Verifier(
            # An unpaced sample server has nothing to wait for.
            max_wait_s=None
            if patient or (self.fixture is not None and isinstance(self.pacer, Pacer))
            else settings.get("pacing.max_wait_s", 2),
            routing=self._routing,
            prober=self._prober(),
            pacer=self.pacer,
            cache=self._cache(tenant),
            **self._hooks(tenant),
        )

    def bulk_verifier(self, tenant: str, emails: list[str]) -> Verifier:
        """For `Verifier.screen`: blocked addresses and saved answers are read in one query
        each instead of one per address."""
        if self.store is None:
            return self.verifier(tenant)
        from oikko_email.saas.suppression_store import SuppressionStore, normalize

        wanted = list({address for address in map(normalize, emails) if address})
        cache = self._cache(tenant)
        blocked = SuppressionStore(self.store, tenant).match(wanted)
        hooks = {**self._hooks(tenant), "suppressed": blocked.__contains__}
        return Verifier(
            routing=self._routing,
            prober=self._prober(),
            pacer=self.pacer,
            cache=cache.preloaded(wanted),
            **hooks,
        )

    def _hooks(self, tenant: str) -> dict:
        """Suppression, attempt history and canary trust, when there is a database."""
        if self.store is None:
            return {}
        from oikko_email.saas.evidence_store import published_evidence
        from oikko_email.saas.learning_store import ProviderDays
        from oikko_email.saas.suppression_store import SuppressionStore
        from oikko_email.saas.verification_store import AttemptStore

        return {
            "catch_all_evidence": lambda address: published_evidence(self.store, address),
            "suppressed": SuppressionStore(self.store, tenant).suppressed,
            "history": AttemptStore(self.store, tenant).record,
            "untrusted_providers": self.untrusted_providers,
            "observe": ProviderDays(self.store).add,
            "measured": self.measured,
        }

    def canaries(self):
        """Canary state for this probe identity, or None without a database."""
        if self.store is None:
            return None
        from oikko_email.saas.verification_store import CanaryStore

        return CanaryStore(self.store, self.identity.helo if self.identity else self.mode)

    def canary_verifier(self) -> Verifier:
        """Fresh cache and no hooks: every canary run really asks the server."""
        return Verifier(
            routing=self._routing, prober=self._prober(), pacer=self.pacer, cache=MemoryCache()
        )

    def untrusted_providers(self, max_age_s: float = 60) -> set[str]:
        with self._lock:
            if self._untrusted and monotonic() - self._untrusted[0] < max_age_s:
                return self._untrusted[1]
        from oikko_email.saas.learning_store import ProviderDays

        names = {row["provider"] for row in self.canaries().all() if not row["trusted"]}
        names |= {drift.provider for drift in ProviderDays(self.store).drifted()}
        with self._lock:
            self._untrusted = (monotonic(), names)
        return names

    def measured(self, score: int, max_age_s: float = 600) -> tuple[int, int] | None:
        """(percent delivered, sends behind it) for accept-all scores like this one."""
        with self._lock:
            table = self._measured
        if table is None or monotonic() - table[0] > max_age_s:
            from oikko_email.saas.learning_store import measured_scores

            table = (monotonic(), measured_scores(self.store))
            with self._lock:
                self._measured = table
        return next((v for (low, high), v in table[1].items() if low <= score <= high), None)

    def refresh_trust(self) -> None:
        with self._lock:
            self._untrusted = None

    def estimator(self):
        """When lists will be done; needs the database."""
        from oikko_email.pipeline.estimate import Estimator
        from oikko_email.saas.pacing_store import EgressStore

        with self._lock:
            if self._estimator is None:
                capped = isinstance(self.pacer, Pacer) is False
                addresses = EgressStore(self.store).all if capped else list
                self._estimator = Estimator(self.store, addresses)
            return self._estimator

    def lookups(self):
        """Single lookups with a time budget; needs the database."""
        from oikko_email.pipeline.lookups import Lookups

        with self._lock:
            if self._lookups is None:
                self._lookups = Lookups(self)
            return self._lookups

    def finder(self, tenant: str, *, patient: bool = True) -> Finder:
        if self.store is not None:
            from oikko_email.saas.evidence_store import StoredWeb
            from oikko_email.saas.suppression_store import SuppressionStore
            from oikko_email.saas.verifier_store import PostgresPatternStore, PostgresSegmentStore

            patterns, web = PostgresPatternStore(self.store), None
            segments = PostgresSegmentStore(self.store)
            if self.web is not None:
                web = StoredWeb(self.store, self.web, SuppressionStore(self.store).match)
        else:
            patterns, web, segments = self._memory_patterns, self.web, self._memory_segments
        return Finder(
            self.verifier(tenant, patient=patient),
            patterns=patterns,
            web=web,
            second_opinion=self.second_opinion,
            segments=segments,
        )

    def health(self, max_age_s: float = 60) -> HealthReport:
        if self.fixture is not None:
            from oikko_email.verification.identity import Check

            return HealthReport(
                True,
                None,
                (Check("mode", "pass", "Checks go to the built-in sample mail server"),),
                "Demo mode is ready; no real mail server is contacted",
            )
        with self._lock:
            if self._health and monotonic() - self._health[0] < max_age_s:
                return self._health[1]
        report = check_health(self.identity)
        paused = self.probing_paused()
        if paused:
            from dataclasses import replace

            from oikko_email.verification.identity import Check

            report = replace(
                report, ready=False, checks=(Check("probing", "fail", paused), *report.checks)
            )
        with self._lock:
            self._health = (monotonic(), report)
        return report

    def usage(self):
        if self.store is None:
            return None
        from oikko_email.saas.verifier_store import UsageMeter

        return UsageMeter(self.store)


def _web(live: bool) -> WebCollector:
    from oikko_email.finder.web_archive import ArchiveCollector

    archive = ArchiveCollector() if live and settings.get("finder.web_archive") else None
    return WebCollector(archive=archive)
