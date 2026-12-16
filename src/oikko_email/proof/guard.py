"""Hard limits around the SMTP prober, and a journal of every reply.

The limits hold whatever the finder or verifier asks for: which companies may be
contacted, how many recipients per company and in total, and when a run must stop.
"""

import json
import re
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.routing import RoutingEvidence, RoutingStatus

REFUSED = frozenset(
    {
        MailboxEvidence.POLICY_BLOCKED,
        MailboxEvidence.INFRA_ERROR,
        MailboxEvidence.RATE_LIMITED,
    }
)


# A server naming the blocklist that has our address.
LISTED = re.compile(r"spamhaus|barracuda|spamcop|sorbs|\brbl\b|dnsbl|block ?list|blacklist", re.I)


class LimitReached(Exception):
    """This company has used up its recipient checks."""


class RunStopped(Exception):
    """A stop rule fired: nothing more may be sent to any server."""


class Guard:
    def __init__(
        self,
        prober,
        domains: set[str],
        journal: Path,
        *,
        per_domain: int = 8,
        total: int = 700,
        refusal_sample: int = 20,
        refusal_share: float = 0.2,
        accept_listed: bool = False,
    ) -> None:
        self.prober = prober
        self.domains = domains
        self.journal = journal
        self.per_domain = per_domain
        self.total = total
        self.refusal_sample = refusal_sample
        self.refusal_share = refusal_share
        self.accept_listed = accept_listed
        self.stopped: str | None = None
        self.used: Counter = Counter()
        self.refused: dict[str, bool] = {}
        self._lock = threading.Lock()
        if journal.exists():  # limits survive a restart
            for line in journal.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                self.used[entry["domain"]] += entry["asked"]
                self.refused[entry["domain"]] = entry["refused"]

    @property
    def max_rcpt(self) -> int:
        return self.prober.max_rcpt

    def __getattr__(self, name: str):
        return getattr(self.prober, name)

    def stop(self, reason: str) -> None:
        self.stopped = self.stopped or reason

    def probe_domain(self, domain: str, routes, addresses, *, known_catch_all=None):
        asked = len(set(addresses[: self.max_rcpt])) + (known_catch_all is None)
        with self._lock:
            if self.stopped:
                raise RunStopped(self.stopped)
            if domain not in self.domains:
                raise LimitReached(f"{domain} is not in the list")
            if self.used[domain] + asked > self.per_domain:
                raise LimitReached(f"{domain}: {self.per_domain} checks per company")
            if sum(self.used.values()) + asked > self.total:
                self.stop(f"limit of {self.total} checks reached")
                raise RunStopped(self.stopped)
            self.used[domain] += asked  # counted before sending: a crash cannot ask twice
        result = self.prober.probe_domain(
            domain, routes, addresses, known_catch_all=known_catch_all
        )
        self._write(domain, asked, result)
        return result

    def _write(self, domain: str, asked: int, result) -> None:
        facts = set(result.evidence.values())
        if result.control:
            facts.add(result.control.evidence)
        # Turned away before any recipient: at the greeting or at MAIL FROM.
        early = (result.error or "").startswith(("banner", "MAIL FROM"))
        refused = early or bool(facts & REFUSED)
        texts = [result.banner if early else "", result.error or ""]
        texts += [reply.reply for reply in result.replies.values()]
        texts += [result.control.reply] if result.control else []
        listed = refused and any(LISTED.search(text) for text in texts)
        entry = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "domain": domain,
            "asked": asked,
            "refused": refused,
            "listed": listed,
            "mx": result.mx_host,
            "banner": result.banner,
            "tls": result.tls,
            "catch_all": result.catch_all,
            "control": [result.control.code, result.control.reply] if result.control else None,
            "replies": {a: [r.code, r.reply] for a, r in result.replies.items()},
            "evidence": {a: fact.value for a, fact in result.evidence.items()},
            "error": result.error,
            "ms": result.elapsed_ms,
        }
        with self._lock:
            with self.journal.open("a", encoding="utf-8") as out:
                out.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self.refused[domain] = self.refused.get(domain, False) or refused
            if listed and not self.accept_listed:
                self.stop(f"{domain} says our address is on a blocklist")
            companies = len(self.refused)
            share = sum(self.refused.values()) / companies
            if (
                companies >= self.refusal_sample
                and share > self.refusal_share
                and not self.accept_listed
            ):
                self.stop(f"{share:.0%} of {companies} companies refused our checks")


def only(domains: set[str], lookup):
    """DNS for the listed companies. Others look unreachable, so nothing is sent there."""

    def routing(domain: str) -> RoutingEvidence:
        if domain not in domains:
            return RoutingEvidence(RoutingStatus.TEMPORARY_FAILURE, error_subtype="NOT_LISTED")
        return lookup(domain)

    return routing
