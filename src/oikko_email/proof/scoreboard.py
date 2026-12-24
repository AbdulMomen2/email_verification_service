"""The scoreboard: our finder next to other tools on the same leads, scored the same way.

Every tool's answers become one JSON line per lead: `name`, `domain`, `email` (or null), and
a `verdict` in `VERDICTS`. Truth comes from real sends (Instantly): an address that bounced,
or one that was delivered. The fake emails of a lead file are never truth.

Answer files are kept and reused, so a rerun asks a paid tool nothing it was asked before.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import httpx

from oikko_email.finder.engine import PersonQuery

logger = logging.getLogger(__name__)

VERDICTS = ("valid", "guess", "unknown", "none")
# Instantly lead `status`: -1 is Bounced. Opens and replies prove delivery.
INSTANTLY_BOUNCED = -1


@dataclass(frozen=True)
class Answer:
    name: str
    domain: str
    email: str | None
    verdict: str
    raw: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return lead_key(self.name, self.domain)


def lead_key(name: str, domain: str) -> tuple[str, str]:
    return " ".join(name.lower().split()), domain.lower().strip()


def person_name(person: PersonQuery) -> str:
    return person.full_name or f"{person.first_name} {person.last_name}".strip()


def read_answers(path: Path) -> list[Answer]:
    if not path.exists():
        return []
    return [Answer(**json.loads(line)) for line in path.read_text().splitlines() if line]


def write_answer(path: Path, answer: Answer) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(answer.__dict__) + "\n")
    path.chmod(0o600)


# ----- our answers --------------------------------------------------------------------


def ours_verdict(result: dict) -> str:
    status = result.get("status")
    if not result.get("email") or status in {None, "not_found", "invalid", "do_not_mail"}:
        return "none"
    if status == "valid":
        return "valid"
    if status in {"risky", "accept_all"}:
        return "guess"
    return "unknown"


def ours_from_proof(people: list[PersonQuery], finder_log: Path) -> list[Answer]:
    """Our finder's answers from a proof run, whose keys are row numbers of `people`."""
    latest = {}
    for line in finder_log.read_text().splitlines():
        entry = json.loads(line)
        latest[entry["key"]] = entry  # a retry's answer replaces the first one
    answers = []
    for key, entry in latest.items():
        person = people[int(key)]
        result = entry.get("result") or {}
        answers.append(
            Answer(
                person_name(person),
                entry.get("company") or person.domain,
                result.get("email"),
                ours_verdict(result),
                str(result.get("sub_status") or entry.get("skipped") or ""),
            )
        )
    return answers


# ----- other tools --------------------------------------------------------------------


def hunter_answer(person: PersonQuery, payload: dict) -> Answer:
    data = payload.get("data") or {}
    email = data.get("email")
    status = (data.get("verification") or {}).get("status") or ""
    verdict = {"valid": "valid", "accept_all": "guess"}.get(status, "unknown")
    return Answer(person_name(person), person.domain, email, verdict if email else "none", status)


def anymailfinder_answer(person: PersonQuery, payload: dict) -> Answer:
    status = payload.get("email_status") or ""
    email = payload.get("valid_email") or payload.get("email")
    verdict = {"valid": "valid", "risky": "guess"}.get(status, "none")
    return Answer(person_name(person), person.domain, email if verdict != "none" else None,
                  verdict, status)  # fmt: skip


def hunter_lookup(client: httpx.Client, key: str) -> Callable[[PersonQuery], Answer]:
    def lookup(person: PersonQuery) -> Answer:
        response = client.get(
            "https://api.hunter.io/v2/email-finder",
            params={"domain": person.domain, "full_name": person_name(person)},
            headers={"X-API-KEY": key},
            timeout=30,
        )
        if response.status_code == 404:
            return Answer(person_name(person), person.domain, None, "none", "not_found")
        response.raise_for_status()
        return hunter_answer(person, response.json())

    return lookup


def anymailfinder_lookup(client: httpx.Client, key: str) -> Callable[[PersonQuery], Answer]:
    def lookup(person: PersonQuery) -> Answer:
        response = client.post(
            "https://api.anymailfinder.com/v5.1/find-email/person",
            json={"domain": person.domain, "full_name": person_name(person)},
            headers={"Authorization": key},
            timeout=180,  # the documented recommendation: searches run live
        )
        response.raise_for_status()
        return anymailfinder_answer(person, response.json())

    return lookup


TOOLS = {"hunter": hunter_lookup, "anymailfinder": anymailfinder_lookup}


def fetch(
    people: list[PersonQuery],
    out: Path,
    lookup: Callable[[PersonQuery], Answer],
    *,
    workers: int = 5,
    limit: int | None = None,
) -> Counter:
    """Ask a tool about every lead not in `out` yet. A failed lookup stays to do."""
    done = {answer.key for answer in read_answers(out)}
    todo = [p for p in people if p.domain and lead_key(person_name(p), p.domain) not in done]
    todo = todo[:limit] if limit is not None else todo
    counts: Counter = Counter()

    def one(person: PersonQuery) -> None:
        try:
            answer = lookup(person)
        except httpx.HTTPStatusError as error:
            counts[f"error_{error.response.status_code}"] += 1
            logger.warning("scoreboard_lookup_failed status=%d", error.response.status_code)
            return
        except httpx.HTTPError as error:
            counts["error_network"] += 1
            logger.warning("scoreboard_lookup_failed error=%s", type(error).__name__)
            return
        write_answer(out, answer)
        counts[answer.verdict] += 1

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, todo))
    return counts


# ----- truth from real sends ----------------------------------------------------------


def instantly_outcome(lead: dict) -> str | None:
    """`bounced`; `delivered` (opened, clicked or replied); `sent` (sent, no bounce, no
    sign of a reader: an accept-all server may still drop it); None (never sent)."""
    if lead.get("status") == INSTANTLY_BOUNCED:
        return "bounced"
    engaged = ("email_reply_count", "email_open_count", "email_click_count")
    if any((lead.get(field) or 0) > 0 for field in engaged):
        return "delivered"
    return "sent" if lead.get("timestamp_last_contact") else None


def instantly_leads(
    client: httpx.Client, key: str, pause: Callable[[float], None] = time.sleep
) -> Iterator[dict]:
    cursor = None
    while True:
        body = {"limit": 100, **({"starting_after": cursor} if cursor else {})}
        response = client.post(
            "https://api.instantly.ai/api/v2/leads/list",
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=60,
        )
        if response.status_code == 429:
            pause(float(response.headers.get("Retry-After", 30)))
            continue
        response.raise_for_status()
        page = response.json()
        yield from page.get("items", [])
        cursor = page.get("next_starting_after")
        if not cursor or not page.get("items"):
            return


def collect_truth(leads: Iterable[dict], out: Path) -> Counter:
    """Write `email -> outcome` for every lead that was sent. The same address in several
    campaigns keeps its strongest answer: bounced, then delivered, then sent."""
    rank = {"sent": 0, "delivered": 1, "bounced": 2}
    truth: dict[str, str] = {}
    for lead in leads:
        email = (lead.get("email") or "").strip().lower()
        outcome = instantly_outcome(lead)
        if email and outcome and rank[outcome] >= rank.get(truth.get(email, "sent"), 0):
            truth[email] = outcome
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    out.write_text("".join(json.dumps({"email": e, "outcome": o}) + "\n" for e, o in truth.items()))
    out.chmod(0o600)
    return Counter(truth.values())


def read_truth(path: Path | None) -> dict[str, str]:
    if path is None or not path.exists():
        return {}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line]
    return {row["email"]: row["outcome"] for row in rows}


# ----- the report ---------------------------------------------------------------------


def score(answers: list[Answer], truth: dict[str, str], leads: int) -> dict:
    by_lead = {answer.key: answer for answer in answers}
    verdicts = Counter(answer.verdict for answer in by_lead.values())
    report = {
        "leads": leads,
        "answered": len(by_lead),
        "found": sum(verdicts[v] for v in ("valid", "guess", "unknown")),
        **{verdict: verdicts[verdict] for verdict in VERDICTS},
    }
    for verdict in ("valid", "guess"):
        outcomes = Counter(
            truth[answer.email.lower()]
            for answer in by_lead.values()
            if answer.verdict == verdict and answer.email and answer.email.lower() in truth
        )
        checked = sum(outcomes.values())
        report[f"{verdict}_sent"] = checked
        report[f"{verdict}_bounced"] = outcomes["bounced"]
        report[f"{verdict}_read"] = outcomes["delivered"]
        report[f"{verdict}_bounce_rate"] = (
            round(outcomes["bounced"] / checked, 3) if checked else None
        )
    return report


def agreement(tools: dict[str, list[Answer]]) -> dict:
    """Where two tools both call a lead valid: do they name the same address?"""
    names = sorted(tools)
    valid = {
        name: {a.key: a.email.lower() for a in tools[name] if a.verdict == "valid" and a.email}
        for name in names
    }
    pairs = {}
    for index, first in enumerate(names):
        for second in names[index + 1 :]:
            both = valid[first].keys() & valid[second].keys()
            same = sum(valid[first][key] == valid[second][key] for key in both)
            only = len(valid[first].keys() - valid[second].keys())
            pairs[f"{first}_vs_{second}"] = {
                "both_valid": len(both),
                "same_address": same,
                f"only_{first}_valid": only,
                f"only_{second}_valid": len(valid[second].keys() - valid[first].keys()),
            }
    return pairs
