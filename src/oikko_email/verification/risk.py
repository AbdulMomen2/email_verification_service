"""Local domain intelligence and independently versioned evidence scores."""

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache, lru_cache
from pathlib import Path
from types import MappingProxyType

import idna

from oikko_email.verification.address import Address
from oikko_email.verification.mailbox import MailboxEvidence

MODEL_VERSION = "risk-heuristic-v1"
MAX_FEED_BYTES = 8 * 1024 * 1024
CONFUSABLES = str.maketrans("аесорхуіј", "aecopxyij")


@dataclass(frozen=True)
class Signal:
    code: str
    source: str
    observed_at: str
    confidence: str
    points: int
    detail: str | int | None = None


@dataclass(frozen=True)
class Intelligence:
    trap: str
    signals: tuple[Signal, ...]


@dataclass(frozen=True)
class Observation:
    source: str
    observed_at: datetime
    expires_at: datetime
    registered_at: datetime | None
    parked: bool | None
    toxic: bool | None


@dataclass(frozen=True)
class TrapFeed:
    source: str
    observed_at: datetime
    expires_at: datetime
    digests: frozenset[str]


@dataclass(frozen=True)
class RiskCatalog:
    version: str
    domains: MappingProxyType
    protected_domains: tuple[str, ...]
    traps: TrapFeed | None


EMPTY = RiskCatalog("none", MappingProxyType({}), (), None)


def _domain(value: str) -> str:
    encoded = idna.encode(value.rstrip("."), uts46=True).decode("ascii")
    if "." not in encoded:
        raise ValueError("A domain must contain at least two labels")
    return encoded


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Evidence times require an explicit timezone")
    return parsed.astimezone(UTC)


def _bounds(value: dict) -> tuple[str, datetime, datetime]:
    source = value["source"]
    observed = _time(value["observed_at"])
    expires = _time(value["expires_at"])
    if (
        not isinstance(source, str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", source)
        or observed >= expires
    ):
        raise ValueError("Invalid source identifier or evidence validity window")
    return source, observed, expires


def _flag(value: dict, field: str) -> bool | None:
    result = value.get(field)
    if result is not None and type(result) is not bool:
        raise ValueError("Evidence flags must be true, false, or null")
    return result


@cache
def load_catalog(path: str) -> RiskCatalog:
    try:
        with Path(path).open("rb") as source:
            raw = source.read(MAX_FEED_BYTES + 1)
        if len(raw) > MAX_FEED_BYTES:
            raise ValueError
        payload = json.loads(raw)
        version = payload["version"]
        if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", version):
            raise ValueError
        observations = {}
        for name, value in payload.get("domains", {}).items():
            domain = _domain(name)
            if domain in observations:
                raise ValueError
            vendor, observed, expires = _bounds(value)
            registered = _time(value["registered_at"]) if value.get("registered_at") else None
            if registered and registered > observed:
                raise ValueError
            observations[domain] = Observation(
                vendor, observed, expires, registered, _flag(value, "parked"), _flag(value, "toxic")
            )
        protected = payload.get("protected_domains", [])
        if not isinstance(protected, list) or len(protected) > 128:
            raise ValueError
        protected = tuple(dict.fromkeys(_domain(domain) for domain in protected))
        traps = None
        if "trap_feed" in payload:
            feed = payload["trap_feed"]
            vendor, observed, expires = _bounds(feed)
            hashes = feed["sha256"]
            if not isinstance(hashes, list) or not all(
                isinstance(x, str) and re.fullmatch(r"[a-f0-9]{64}", x) for x in hashes
            ):
                raise ValueError
            traps = TrapFeed(vendor, observed, expires, frozenset(hashes))
        return RiskCatalog(version, MappingProxyType(observations), protected, traps)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, idna.IDNAError):
        raise ValueError("Invalid or unreadable domain intelligence catalog") from None


def configured_catalog() -> RiskCatalog:
    path = os.getenv("OIKKO_RISK_CATALOG")
    return load_catalog(path) if path else EMPTY


@lru_cache(maxsize=8192)
def _skeleton(domain: str) -> str:
    return idna.decode(domain).casefold().translate(CONFUSABLES)


def _one_edit(left: str, right: str) -> bool:
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        positions = [i for i, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        if len(positions) == 1:
            return True
        if len(positions) == 2:
            first, second = positions
            return (
                second == first + 1
                and left[first] == right[second]
                and left[second] == right[first]
            )
        return False
    shorter, longer = sorted((left, right), key=len)
    index = next((i for i in range(len(shorter)) if shorter[i] != longer[i]), len(shorter))
    return shorter[index:] == longer[index + 1 :]


def _lookalike(domain: str, protected: tuple[str, ...]) -> tuple[str, str] | None:
    if any(domain == name or domain.endswith("." + name) for name in protected):
        return None
    candidate, _, suffix = _skeleton(domain).partition(".")
    for name in protected:
        label, _, expected_suffix = _skeleton(name).partition(".")
        if suffix == expected_suffix and candidate == label:
            return name, "HIGH"
        if suffix == expected_suffix and min(len(label), len(candidate)) >= 5:
            if _one_edit(candidate, label):
                return name, "LOW"
    return None


def assess_intelligence(address: Address, now: datetime, catalog: RiskCatalog) -> Intelligence:
    signals = []
    trap_status = "UNKNOWN"
    traps = catalog.traps
    if address.normalized and traps and traps.observed_at <= now < traps.expires_at:
        digest = hashlib.sha256(address.normalized.encode()).hexdigest()
        if digest in traps.digests:
            trap_status = "MATCHED_FEED"
            signals.append(
                Signal(
                    "SPAM_TRAP_FEED_MATCH", traps.source, traps.observed_at.isoformat(), "HIGH", 100
                )
            )
        else:
            trap_status = "NO_FEED_MATCH"
    if domain := address.domain:
        observation = catalog.domains.get(domain)
        if observation and observation.observed_at <= now < observation.expires_at:
            stamp = observation.observed_at.isoformat()
            if observation.toxic:
                signals.append(
                    Signal("TOXIC_DOMAIN_FEED_MATCH", observation.source, stamp, "HIGH", 100)
                )
            if observation.parked:
                signals.append(
                    Signal("PARKED_DOMAIN_OBSERVED", observation.source, stamp, "MEDIUM", 30)
                )
            if observation.registered_at:
                age = (now - observation.registered_at) // timedelta(days=1)
                points = 15 if age < 30 else 0
                signals.append(
                    Signal("DOMAIN_AGE_DAYS", observation.source, stamp, "MEDIUM", points, age)
                )
        match = _lookalike(domain, catalog.protected_domains)
        if match:
            related, confidence = match
            signals.append(
                Signal(
                    "PROTECTED_DOMAIN_LOOKALIKE",
                    f"policy:{catalog.version}",
                    now.isoformat(),
                    confidence,
                    30 if confidence == "HIGH" else 15,
                    related,
                )
            )
    return Intelligence(trap_status, tuple(signals))


MAILBOX_CONFIDENCE = {
    MailboxEvidence.ACCEPTED: 85,
    MailboxEvidence.NOT_FOUND: 0,
    MailboxEvidence.ACCEPTED_UNCONFIRMED: 40,
    MailboxEvidence.CATCH_ALL: 30,
}


def sender_risk_score(intelligence: Intelligence, codes: tuple[str, ...]) -> int | None:
    contributions = [signal.points for signal in intelligence.signals]
    if "DISPOSABLE_DOMAIN" in codes:
        contributions.append(50)
    if "SYSTEM_ROLE_ADDRESS" in codes:
        contributions.append(25)
    if "MAILBOX_NOT_FOUND" in codes:
        contributions.append(60)
    return min(100, sum(contributions)) if contributions else None
