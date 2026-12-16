"""Learn a domain's address pattern from evidence before guessing.

Sources, strongest first: verified finds for the domain (shared pattern store),
known name/email pairs in the same uploaded list, and published emails whose
anchor text or local part matches a person's name.
"""

import threading
from collections import defaultdict
from typing import Protocol

from oikko_email.finder.names import PersonName, parse_name
from oikko_email.finder.patterns import which_patterns


class PatternStore(Protocol):
    def patterns(self, domain: str) -> dict[str, tuple[int, int]]: ...
    def record(self, domain: str, pattern: str, *, verified: bool) -> None: ...


class MemoryPatternStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, list[int]]] = defaultdict(dict)

    def patterns(self, domain: str) -> dict[str, tuple[int, int]]:
        with self._lock:
            return {name: (v[0], v[1]) for name, v in self._data.get(domain, {}).items()}

    def record(self, domain: str, pattern: str, *, verified: bool) -> None:
        with self._lock:
            counts = self._data[domain].setdefault(pattern, [0, 0])
            counts[0 if verified else 1] += 1


def pair_patterns(name: PersonName, email: str) -> list[str]:
    local = email.rsplit("@", 1)[0]
    return which_patterns(name, local)


def learn_weights(
    stored: dict[str, tuple[int, int]],
    list_pairs: list[tuple[PersonName, str]] = (),
    published_named: dict[str, str] | None = None,
) -> tuple[dict[str, float], list[str]]:
    """Return pattern weights (higher = more evidence) and a human-readable trail."""
    weights: dict[str, float] = defaultdict(float)
    notes: list[str] = []
    for pattern, (verified, observed) in stored.items():
        if verified:
            weights[pattern] += 3.0 * verified
            notes.append(f"{pattern}: verified {verified}x on this domain")
        elif observed:
            weights[pattern] += 0.5 * observed
    for name, email in list_pairs:
        matches = pair_patterns(name, email)
        for pattern in matches[:1]:
            weights[pattern] += 2.0
            notes.append(f"{pattern}: seen in your list ({name.display})")
    for email, label in (published_named or {}).items():
        name = parse_name(label)
        if name is None:
            continue
        for pattern in pair_patterns(name, email)[:1]:
            weights[pattern] += 2.5
            notes.append(f"{pattern}: published on the company website")
    return dict(weights), notes
