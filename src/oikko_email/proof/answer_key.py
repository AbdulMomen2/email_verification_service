"""A fixed answer key: confirmed addresses that guard every change to priors and ranking.

Each entry is a person, their company domain, what the finder is told (title, size,
country) and an address confirmed by a mail server, a second opinion that agreed with
another tool, or a delivered email. `check` replays the finder's ranking offline (no mail
server, no second opinion) and reports where the true address lands and how many second
opinions the adaptive rule would spend. Keep the key outside the repository: it holds
real people's addresses.
"""

import json
from collections import Counter
from pathlib import Path
from statistics import mean

from oikko_email import settings
from oikko_email.finder.engine import PersonQuery, _how_many, _size_from_title
from oikko_email.finder.patterns import priors, rank_candidates, size_band

FIELDS = ("full_name", "domain", "email", "title", "company_size", "country", "confirmed_by")


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({k: e.get(k, "") for k in FIELDS}) + "\n" for e in entries))
    path.chmod(0o600)


def _ranked(entry: dict) -> list[str]:
    query = PersonQuery(
        full_name=entry["full_name"],
        domain=entry["domain"],
        extra={k: entry[k] for k in ("title", "company_size", "country") if entry.get(k)},
    )
    name = query.parsed_name()
    if name is None:
        return []
    size = entry.get("company_size") or _size_from_title(entry.get("title"))
    prior = priors(size, None, entry.get("country"))
    limit = settings.get("ranking.top_k_rejected") + settings.get("finder.second_opinion_max")
    candidates = rank_candidates(name, entry["domain"], prior, {}, learned=False, limit=limit)
    first = _how_many(candidates)
    entry["_first"] = first
    entry["_band"] = size if size in settings.get("finder.size_priors") else size_band(size)
    return [candidate.email for candidate in candidates]


def check(entries: list[dict]) -> dict:
    """Where the confirmed address lands in a cold ranking (no company evidence)."""
    ranks: list[int | None] = []
    asked: list[int] = []
    by_band: Counter = Counter()
    hits_by_band: Counter = Counter()
    for entry in entries:
        emails = _ranked(entry)
        rank = (
            emails.index(entry["email"].lower()) + 1 if entry["email"].lower() in emails else None
        )
        ranks.append(rank)
        # Second opinions spent: the adaptive first batch, then up to the maximum.
        first = entry.get("_first", 1)
        asked.append(first if rank and rank <= first else min(len(emails), settings.get(
            "finder.second_opinion_max")))  # fmt: skip
        by_band[entry.get("_band")] += 1
        hits_by_band[entry.get("_band")] += rank == 1
    found = [rank for rank in ranks if rank]
    total = len(entries) or 1
    return {
        "entries": len(entries),
        "top1": round(sum(rank == 1 for rank in found) / total, 3),
        "top3": round(sum(rank <= 3 for rank in found) / total, 3),
        "within_reach": round(len(found) / total, 3),
        "mean_rank": round(mean(found), 2) if found else None,
        "second_opinions_per_lead": round(mean(asked), 2) if asked else 0,
        "top1_by_band": {band: f"{hits_by_band[band]}/{n}" for band, n in by_band.items()},
    }
