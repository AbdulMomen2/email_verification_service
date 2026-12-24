"""Pattern mixes measured per segment of people, updated by every confirmed address.

A segment is company size band x job role x region (for example "11-50|owner|us"). The
prior for a segment starts from the size table in `defaults.toml` and moves toward what
confirmed addresses in that segment actually use: a Dirichlet mean with the table as the
base, so a segment needs `inference.segment_prior_strength` confirmations before its own
counts outweigh the table. Nothing here is hand-edited; confirmations add to the counts.

Counts are shared across workspaces as pattern totals only, never addresses.
"""

import re
import threading
from collections import defaultdict
from collections.abc import Mapping
from typing import Protocol

from oikko_email import settings

OWNER = re.compile(r"\b(owner|founder|co-?founder|proprietor|principal|partner)\b", re.I)
EXEC = re.compile(r"\b(ceo|coo|cfo|cto|cmo|president|chief|chairman|managing director|md)\b", re.I)
REGIONS = {
    "us": {"us", "usa", "united states", "united states of america"},
    "south_asia": {"bd", "bangladesh", "in", "india", "pk", "pakistan", "lk", "sri lanka", "np"},
    "gulf": {"ae", "uae", "united arab emirates", "sa", "saudi arabia", "qa", "qatar",
             "kw", "kuwait", "om", "oman", "bh", "bahrain"},
    "latam": {"mx", "mexico", "br", "brazil", "ar", "argentina", "co", "colombia", "cl",
              "chile", "pe", "peru"},
    "europe": {"uk", "gb", "united kingdom", "de", "germany", "fr", "france", "es", "spain",
               "it", "italy", "nl", "netherlands", "ie", "ireland", "se", "sweden"},
}  # fmt: skip


def role_of(title: str | None) -> str:
    text = title or ""
    if OWNER.search(text):
        return "owner"
    if EXEC.search(text):
        return "exec"
    return "staff"


def region_of(country: str | None) -> str:
    """The country's region; a 'City, State, Country' location uses its last part."""
    value = (country or "").strip().lower()
    if "," in value:
        value = value.rsplit(",", 1)[1].strip()
    for region, names in REGIONS.items():
        if value in names:
            return region
    return "other" if value else "unknown"


def segment_key(size_band: str, title: str | None, country: str | None) -> str:
    return f"{size_band}|{role_of(title)}|{region_of(country)}"


class SegmentStore(Protocol):
    def counts(self, segment: str) -> dict[str, float]: ...
    def add(self, segment: str, pattern: str, weight: float = 1.0) -> None: ...


class MemorySegmentStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    def counts(self, segment: str) -> dict[str, float]:
        with self._lock:
            return dict(self._counts.get(segment, {}))

    def add(self, segment: str, pattern: str, weight: float = 1.0) -> None:
        with self._lock:
            self._counts[segment][pattern] += weight


def blend(base: Mapping[str, float], counts: Mapping[str, float]) -> dict[str, float]:
    """The Dirichlet mean: the table's prior worth `segment_prior_strength` confirmations,
    plus what the segment's confirmations used. Patterns outside the table are ignored."""
    strength = settings.get("inference.segment_prior_strength")
    seen = {pattern: weight for pattern, weight in counts.items() if pattern in base}
    total = sum(seen.values())
    if total <= 0:
        return dict(base)
    mixed = {
        p: (strength * share + seen.get(p, 0.0)) / (strength + total) for p, share in base.items()
    }
    scale = sum(mixed.values())
    return {pattern: value / scale for pattern, value in mixed.items()}


def weight_of(source: str) -> float:
    """How much one confirmation counts: a delivered email most, a second opinion less."""
    return settings.get("inference.source_weights").get(source, 0.5)
