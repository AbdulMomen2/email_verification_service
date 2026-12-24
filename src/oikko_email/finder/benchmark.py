"""Find rate and probe count on labelled people.

Input CSV: `full_name,domain,mailbox` (the real local part, empty when the person has no
mailbox), optionally `company_size,title,country,alias,group`. The mail servers are
simulated: they accept exactly the listed mailboxes, so a run measures the finder's
choice and order of candidates and contacts nobody.
"""

import csv
from collections import Counter, defaultdict
from pathlib import Path

from oikko_email.finder.engine import Finder, PersonQuery
from oikko_email.verification.engine import DomainFacts, VerifierResult
from oikko_email.verification.verdict import Status


class ListedMailboxes:
    """An `EmailVerifier` whose servers are honest and know only the listed mailboxes."""

    def __init__(self, mailboxes: set[str]) -> None:
        self.mailboxes = mailboxes
        self.probes = 0

    def domain_facts(self, domain: str, probe: bool = True) -> DomainFacts:
        return DomainFacts(
            domain,
            "MX_PRESENT",
            (f"mx.{domain}",),
            "self_hosted",
            probe_supported=True,
            catch_all=False,
            accepts_mail=True,
        )

    def verify_many(self, raws) -> list[VerifierResult]:
        self.probes += len(raws)
        results = []
        for raw in raws:
            found = raw in self.mailboxes
            results.append(
                VerifierResult(
                    email=raw,
                    normalized=raw,
                    mail_domain=raw.rsplit("@", 1)[-1],
                    status=Status.VALID if found else Status.INVALID,
                    sub_status="smtp_accepted" if found else "mailbox_not_found",
                    confidence=95 if found else 0,
                    reasons=(),
                    smtp_code=250 if found else 550,
                )
            )
        return results


def run_finder_benchmark(path: Path, **options) -> dict:
    with path.open(encoding="utf-8-sig", newline="") as source:
        people = list(csv.DictReader(source))
    if not people or not {"full_name", "domain", "mailbox"} <= set(people[0]):
        raise ValueError("Finder benchmark CSV needs full_name, domain and mailbox columns")
    truth = [f"{p['mailbox']}@{p['domain']}" if p["mailbox"] else None for p in people]
    verifier = ListedMailboxes({email for email in truth if email})
    finder = Finder(verifier, **options)
    groups: dict[str, Counter] = defaultdict(Counter)
    missed, wrong = [], []
    for person, expected in zip(people, truth, strict=True):
        extra = {
            key: person[key] for key in ("company_size", "title", "country") if person.get(key)
        }
        result = finder.find(
            PersonQuery(
                full_name=person["full_name"],
                domain=person["domain"],
                alias=person.get("alias") or "",
                extra=extra,
            )
        )
        found = result.email if result.status == Status.VALID.value else None
        group = groups[person.get("group") or "all"]
        group["people"] += 1
        group["right"] += found == expected
        if found and found != expected:
            wrong.append(person["full_name"])
        elif expected and not found:
            missed.append(person["full_name"])
    reachable = sum(email is not None for email in truth)
    found = reachable - len(missed) - sum(1 for _ in wrong)
    return {
        "people": len(people),
        "with_mailbox": reachable,
        "found": found,
        "find_rate": round(found / reachable, 3) if reachable else None,
        "wrong_person": wrong,
        "probes": verifier.probes,
        "probes_per_person": round(verifier.probes / len(people), 2),
        "by_group": {name: f"{c['right']}/{c['people']}" for name, c in sorted(groups.items())},
        "missed": missed,
    }
