"""Email local-part patterns and their ranking.

Priors reflect the published frequency of B2B address formats (first.last and
first-initial+last are the most common, followed by first only and firstlast).
The list follows the 35-pattern sets used by open-source finders. Learned domain
patterns always outrank priors.
"""

from collections.abc import Callable
from dataclasses import dataclass

from oikko_email.finder.names import PersonName


@dataclass(frozen=True)
class Pattern:
    name: str
    build: Callable[[str, str, str], str]  # (first, surname, middle) -> local part
    prior: float


def _pattern(name: str, prior: float, build: Callable[[str, str, str], str]) -> Pattern:
    return Pattern(name, build, prior)


PATTERNS: tuple[Pattern, ...] = (
    _pattern("first.last", 0.28, lambda f, s, m: f"{f}.{s}"),
    _pattern("flast", 0.18, lambda f, s, m: f"{f[0]}{s}"),
    _pattern("first", 0.12, lambda f, s, m: f),
    _pattern("firstlast", 0.08, lambda f, s, m: f"{f}{s}"),
    _pattern("f.last", 0.05, lambda f, s, m: f"{f[0]}.{s}"),
    _pattern("firstl", 0.04, lambda f, s, m: f"{f}{s[0]}"),
    _pattern("first_last", 0.04, lambda f, s, m: f"{f}_{s}"),
    _pattern("last", 0.03, lambda f, s, m: s),
    _pattern("lastf", 0.025, lambda f, s, m: f"{s}{f[0]}"),
    _pattern("last.first", 0.02, lambda f, s, m: f"{s}.{f}"),
    _pattern("first.l", 0.02, lambda f, s, m: f"{f}.{s[0]}"),
    _pattern("first-last", 0.015, lambda f, s, m: f"{f}-{s}"),
    _pattern("lastfirst", 0.012, lambda f, s, m: f"{s}{f}"),
    _pattern("last_first", 0.01, lambda f, s, m: f"{s}_{f}"),
    _pattern("f_last", 0.01, lambda f, s, m: f"{f[0]}_{s}"),
    _pattern("last.f", 0.008, lambda f, s, m: f"{s}.{f[0]}"),
    _pattern("fl", 0.006, lambda f, s, m: f"{f[0]}{s[0]}"),
    _pattern("fmlast", 0.006, lambda f, s, m: f"{f[0]}{m[:1]}{s}" if m else ""),
    _pattern("first.m.last", 0.005, lambda f, s, m: f"{f}.{m[:1]}.{s}" if m else ""),
    _pattern("firstm.last", 0.003, lambda f, s, m: f"{f}{m[:1]}.{s}" if m else ""),
    _pattern("f.m.last", 0.003, lambda f, s, m: f"{f[0]}.{m[:1]}.{s}" if m else ""),
    _pattern("first.middle.last", 0.002, lambda f, s, m: f"{f}.{m}.{s}" if m else ""),
    _pattern("last-first", 0.004, lambda f, s, m: f"{s}-{f}"),
    _pattern("first_l", 0.004, lambda f, s, m: f"{f}_{s[0]}"),
    _pattern("f-last", 0.004, lambda f, s, m: f"{f[0]}-{s}"),
    _pattern("first-l", 0.003, lambda f, s, m: f"{f}-{s[0]}"),
    _pattern("l.first", 0.002, lambda f, s, m: f"{s[0]}.{f}"),
    _pattern("lfirst", 0.002, lambda f, s, m: f"{s[0]}{f}"),
    _pattern("first3last", 0.002, lambda f, s, m: f"{f[:3]}{s}" if len(f) > 3 else ""),
    _pattern("flast4", 0.002, lambda f, s, m: f"{f[0]}{s[:4]}" if len(s) > 4 else ""),
    _pattern("first.la", 0.001, lambda f, s, m: f"{f}.{s[:2]}"),
    _pattern("firstla", 0.001, lambda f, s, m: f"{f}{s[:2]}"),
    _pattern("first1", 0.001, lambda f, s, m: f"{f}1"),
    _pattern("flast1", 0.001, lambda f, s, m: f"{f[0]}{s}1"),
    _pattern("first.last1", 0.001, lambda f, s, m: f"{f}.{s}1"),
)
BY_NAME = {pattern.name: pattern for pattern in PATTERNS}


@dataclass(frozen=True)
class Candidate:
    email: str
    pattern: str
    score: float
    source: str  # published | learned_pattern | list_pattern | prior
    variant: str = "primary"  # primary | spelling | nickname
    probability: float = 0.0  # P(pattern | domain or prior), 0..1


def local_parts(name: PersonName, pattern: Pattern) -> list[tuple[str, str]]:
    """Local parts for a pattern across name spellings, primary spelling first."""
    out = [(pattern.build(name.first, name.last, name.middle), "primary")]
    for first in name.first_variants[1:]:
        out.append((pattern.build(first, name.last, name.middle), "spelling"))
    for last in name.last_variants[1:]:
        out.append((pattern.build(name.first, last, name.middle), "spelling"))
    for nick in name.nicknames:
        out.append((pattern.build(nick, name.last, name.middle), "nickname"))
    return [(local.strip(".-_"), kind) for local, kind in out if local]


def which_patterns(name: PersonName, local: str) -> list[str]:
    """Patterns (any spelling) that produce this local part for this person."""
    local = local.lower()
    return [
        pattern.name
        for pattern in PATTERNS
        if any(candidate == local for candidate, _ in local_parts(name, pattern))
    ]


def rank_candidates(
    name: PersonName,
    domain: str,
    learned: dict[str, float] | None = None,
    published: set[str] | None = None,
    limit: int = 12,
) -> list[Candidate]:
    """Rank candidates: published exact address, then learned patterns, then priors."""
    learned = learned or {}
    published = {email.lower() for email in published or ()}
    scored: dict[str, Candidate] = {}
    penalty = {"primary": 1.0, "spelling": 0.6, "nickname": 0.45}
    for pattern in PATTERNS:
        weight = learned.get(pattern.name)
        base = 1.0 + weight if weight else pattern.prior
        source = "learned_pattern" if weight else "prior"
        for local, kind in local_parts(name, pattern):
            email = f"{local}@{domain}"
            score = base * penalty[kind]
            if email in published:
                score, source_used = 10.0, "published"
            else:
                source_used = source
            current = scored.get(email)
            if current is None or current.score < score:
                probability = min(1.0, 0.8 + 0.05 * weight) if weight else pattern.prior
                scored[email] = Candidate(
                    email, pattern.name, score, source_used, kind, probability
                )
    ranked = sorted(scored.values(), key=lambda candidate: candidate.score, reverse=True)
    return ranked[:limit]
