"""Email local-part patterns, their priors, and the ranking of candidates (spec 4.3, 4.6)."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from oikko_email import settings
from oikko_email.finder.names import PersonName, Variant, country_code

Build = Callable[[str, str, str], str]  # (first, surname, middle) -> local part

# Pattern and its relative frequency. The three common ones take their share from the
# company-size table; the rest divide "other" in proportion to these numbers.
_PATTERNS: tuple[tuple[str, float, Build], ...] = (
    ("first.last", 0.28, lambda f, s, m: f"{f}.{s}"),
    ("flast", 0.18, lambda f, s, m: f"{f[0]}{s}"),
    ("first", 0.12, lambda f, s, m: f),
    ("firstlast", 0.08, lambda f, s, m: f"{f}{s}"),
    ("f.last", 0.05, lambda f, s, m: f"{f[0]}.{s}"),
    ("firstl", 0.04, lambda f, s, m: f"{f}{s[0]}"),
    ("first_last", 0.04, lambda f, s, m: f"{f}_{s}"),
    ("last", 0.03, lambda f, s, m: s),
    ("lastf", 0.025, lambda f, s, m: f"{s}{f[0]}"),
    ("last.first", 0.02, lambda f, s, m: f"{s}.{f}"),
    ("first.l", 0.02, lambda f, s, m: f"{f}.{s[0]}"),
    ("first-last", 0.015, lambda f, s, m: f"{f}-{s}"),
    ("lastfirst", 0.012, lambda f, s, m: f"{s}{f}"),
    ("last_first", 0.01, lambda f, s, m: f"{s}_{f}"),
    ("f_last", 0.01, lambda f, s, m: f"{f[0]}_{s}"),
    ("last.f", 0.008, lambda f, s, m: f"{s}.{f[0]}"),
    ("fl", 0.006, lambda f, s, m: f"{f[0]}{s[0]}"),
    ("fmlast", 0.006, lambda f, s, m: f"{f[0]}{m[:1]}{s}" if m else ""),
    ("first.m.last", 0.005, lambda f, s, m: f"{f}.{m[:1]}.{s}" if m else ""),
    ("last-first", 0.004, lambda f, s, m: f"{s}-{f}"),
    ("first_l", 0.004, lambda f, s, m: f"{f}_{s[0]}"),
    ("f-last", 0.004, lambda f, s, m: f"{f[0]}-{s}"),
    ("firstmiddlelast", 0.003, lambda f, s, m: f"{f}{m}{s}" if m else ""),
    ("firstm.last", 0.003, lambda f, s, m: f"{f}{m[:1]}.{s}" if m else ""),
    ("f.m.last", 0.003, lambda f, s, m: f"{f[0]}.{m[:1]}.{s}" if m else ""),
    ("first-l", 0.003, lambda f, s, m: f"{f}-{s[0]}"),
    ("first.middle.last", 0.002, lambda f, s, m: f"{f}.{m}.{s}" if m else ""),
    ("l.first", 0.002, lambda f, s, m: f"{s[0]}.{f}"),
    ("lfirst", 0.002, lambda f, s, m: f"{s[0]}{f}"),
    ("first3last", 0.002, lambda f, s, m: f"{f[:3]}{s}" if len(f) > 3 else ""),
    ("flast4", 0.002, lambda f, s, m: f"{f[0]}{s[:4]}" if len(s) > 4 else ""),
    ("first.la", 0.001, lambda f, s, m: f"{f}.{s[:2]}"),
    ("firstla", 0.001, lambda f, s, m: f"{f}{s[:2]}"),
    ("first1", 0.001, lambda f, s, m: f"{f}1"),
    ("flast1", 0.001, lambda f, s, m: f"{f[0]}{s}1"),
    ("first.last1", 0.001, lambda f, s, m: f"{f}.{s}1"),
)
BUILD = {name: build for name, _, build in _PATTERNS}
COMMON = ("first", "flast", "first.last")
DEFAULT_BAND = "51-200"


@dataclass(frozen=True)
class Candidate:
    email: str
    pattern: str
    score: float
    source: str  # published | learned_pattern | prior
    variant: str = "primary"  # which reading of the name; see `names.Variant.kind`
    probability: float = 0.0  # P(pattern | domain or prior), 0..1
    evidence: float = 0.0  # strength of sightings of this exact address, 0..1


def size_band(size: str | None) -> str:
    """'201-500 employees', '350' or '10k+' → the band of the prior table."""
    text = re.sub(r"(?<=\d)[,\s](?=\d{3}\b)", "", (size or "").lower())
    numbers = [
        float(number) * (1000 if thousand else 1)
        for number, thousand in re.findall(r"(\d+(?:\.\d+)?)\s*(k?)", text)
    ]
    if not numbers:
        return DEFAULT_BAND
    people = sum(numbers[:2]) / len(numbers[:2])
    for band in settings.get("finder.size_priors"):
        upper = re.search(r"-(\d+)$", band)
        if upper is None or people <= int(upper[1]):
            return band
    return DEFAULT_BAND


def priors(
    size: str | None = None, industry: str | None = None, country: str | None = None
) -> dict[str, float]:
    """Share of each pattern before anything is known about the domain (PAT-2, PAT-3)."""
    table = settings.get("finder.size_priors")
    *common, other = table[size if size in table else size_band(size)]
    weights = dict(zip(COMMON, common, strict=True))
    rest = {name: share for name, share, _ in _PATTERNS if name not in weights}
    total = sum(rest.values())
    weights |= {name: other * share / total for name, share in rest.items()}
    for table, key in (
        ("industry_multipliers", (industry or "").strip().lower()),
        ("country_multipliers", country_code(country)),
    ):
        for name, factor in settings.get(f"finder.{table}", {}).get(key, {}).items():
            weights[name] *= factor
    total = sum(weights.values())
    return {name: weight / total for name, weight in weights.items()}


def local_part(variant: Variant, pattern: str) -> str:
    """The local part, or '' when the pattern needs a name part this person lacks."""
    if not variant.last:
        return variant.first if pattern == "first" else ""
    return BUILD[pattern](variant.first, variant.last, variant.middle).strip(".-_")


def which_patterns(name: PersonName, local: str) -> list[str]:
    """Patterns that produce this local part for this person, from the best name reading."""
    local = local.lower()
    for variant in name.variants:
        if found := [pattern for pattern in BUILD if local_part(variant, pattern) == local]:
            return found
    return []


def rank_candidates(
    name: PersonName,
    domain: str,
    probabilities: Mapping[str, float] | None = None,
    sightings: Mapping[str, float] | None = None,
    *,
    learned: bool = False,
    limit: int | None = None,
) -> list[Candidate]:
    """Best addresses first: `w_pattern * P(pattern) + w_evidence * evidence - penalty`.

    `sightings` maps an address to the strength of its evidence; 1.0 means it was published
    next to this person's name, which settles the question."""
    weights = settings.get("ranking")
    probabilities = probabilities or priors()
    sightings = {email.lower(): strength for email, strength in (sightings or {}).items()}
    best: dict[str, Candidate] = {}
    for variant in name.variants:
        for pattern, probability in probabilities.items():
            local = local_part(variant, pattern)
            if not local:
                continue
            email = f"{local}@{domain}"
            evidence = sightings.get(email, 0.0)
            score = weights["w_pattern"] * probability + weights["w_evidence"] * evidence
            score -= variant.penalty
            if evidence >= 1.0:
                score, probability = 1.0, 1.0  # published, so not a guess from a pattern
            if email not in best or best[email].score < score:
                source = "published" if evidence else "learned_pattern" if learned else "prior"
                best[email] = Candidate(
                    email, pattern, round(score, 4), source, variant.kind, probability, evidence
                )
    for email, evidence in sightings.items():
        # Published next to the person's name, whatever its shape.
        if evidence >= 1.0 and email.endswith(f"@{domain}") and email not in best:
            best[email] = Candidate(
                email, "other", 1.0, "published", probability=1.0, evidence=evidence
            )
    ranked = sorted(best.values(), key=lambda candidate: candidate.score, reverse=True)
    return ranked[: limit or weights["top_k"]]
