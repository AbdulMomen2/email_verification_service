"""Learn how a domain builds its addresses from the addresses already known (spec 4.4)."""

import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from oikko_email import settings
from oikko_email.finder.names import NeedsLatinName, PersonName, parse_name
from oikko_email.finder.patterns import which_patterns

MONTH_DAYS = 30.44
RECENT = timedelta(days=180)
# A learned share never reaches certainty, so other patterns keep their order behind it.
PRIOR_FLOOR = 0.03


@dataclass(frozen=True)
class Observation:
    """One person's known address on a domain, as the pattern that builds it."""

    pattern: str
    person: str  # distinguishes people; never shown
    source: str = "verified_find"  # a key of [inference.source_weights]
    seen_at: datetime | None = None


class PatternStore(Protocol):
    def observations(self, domain: str) -> list[Observation]: ...
    def record(self, domain: str, email: str, pattern: str, source: str) -> None: ...


class MemoryPatternStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Observation]] = defaultdict(dict)

    def observations(self, domain: str) -> list[Observation]:
        with self._lock:
            return list(self._data.get(domain, {}).values())

    def record(self, domain: str, email: str, pattern: str, source: str) -> None:
        with self._lock:
            self._data[domain][email] = Observation(pattern, email, source, datetime.now(UTC))


@dataclass(frozen=True)
class Learned:
    probabilities: dict[str, float]
    people: int  # people the distribution is based on; 0 means priors only
    top: str | None = None
    top_people: int = 0
    replaced: str | None = None  # INF-6: the pattern a newer one has overtaken


def observe(name: PersonName, email: str, source: str, seen_at=None) -> list[Observation]:
    """INF-1: the patterns that reproduce this address for this person."""
    patterns = which_patterns(name, email.rsplit("@", 1)[0])
    return [Observation(pattern, email, source, seen_at) for pattern in patterns[:1]]


def observe_labels(labels: Mapping[str, tuple[str, datetime | None]]) -> list[Observation]:
    """Addresses published next to a name: email → (name, when seen)."""
    found = []
    for email, (label, seen_at) in labels.items():
        try:
            name = parse_name(label)
        except NeedsLatinName:
            continue
        if name is not None and name.last:
            found += observe(name, email, "company_site", seen_at)
    return found


def learn(
    observations: Iterable[Observation], prior: Mapping[str, float], now: datetime | None = None
) -> Learned:
    """INF-2 to INF-4: a probability per pattern. Old and weak sightings count less; below
    `min_people` people the result leans on the prior."""
    now = now or datetime.now(UTC)
    config = settings.get("inference")
    latest: dict[str, Observation] = {}
    for item in observations:
        known = latest.get(item.person)
        if item.pattern in prior and (known is None or _age(known, now) > _age(item, now)):
            latest[item.person] = item
    if not latest:
        return Learned(dict(prior), 0)

    half_life = config["recency_half_life_months"] * MONTH_DAYS
    weights: dict[str, float] = defaultdict(float)
    recent: dict[str, int] = defaultdict(int)
    people: dict[str, int] = defaultdict(int)
    for item in latest.values():
        age = _age(item, now)
        source = config["source_weights"].get(item.source, 0.5)
        weights[item.pattern] += source * 0.5 ** (age / half_life)
        people[item.pattern] += 1
        recent[item.pattern] += age <= RECENT.days
    total = sum(weights.values())
    observed = {pattern: weight / total for pattern, weight in weights.items()}
    k = config["prior_strength_k"] if len(latest) < config["min_people"] else 0
    n = min(total, len(latest))
    mixed = {
        pattern: (n * observed.get(pattern, 0.0) + k * share) / (n + k)
        for pattern, share in prior.items()
    }
    replaced = None
    newest = max(recent, key=recent.get)
    oldest = max(people, key=people.get)
    if newest != oldest and recent[newest] >= config["min_people"] > recent[oldest]:
        # The company moved to another format: trust it, and doubt the old one.
        replaced = oldest
        mixed[oldest] /= 2
        mixed[newest] = max(mixed[newest], max(mixed.values()))
    mixed = {p: (1 - PRIOR_FLOOR) * v + PRIOR_FLOOR * prior[p] for p, v in mixed.items()}
    scale = sum(mixed.values())
    top = max(observed, key=lambda pattern: mixed[pattern])
    return Learned(
        {pattern: value / scale for pattern, value in mixed.items()},
        len(latest),
        top,
        people[top],
        replaced,
    )


def _age(item: Observation, now: datetime) -> float:
    return max(0.0, (now - item.seen_at).total_seconds() / 86400) if item.seen_at else 0.0
