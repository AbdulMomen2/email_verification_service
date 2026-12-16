"""Run the finder on a list of real people, and the verifier on addresses whose truth is
known, inside the limits of `guard.Guard`.

Only name, title, company, domain, country and profile are read from the input. Any email,
guess or status column is ignored, so it cannot influence the result.
"""

import json
import logging
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from oikko_email.finder.domain import resolve_domain
from oikko_email.finder.engine import PersonQuery, namesakes
from oikko_email.ingest import detect_mapping, read_table, records
from oikko_email.pipeline.services import Services
from oikko_email.proof.guard import Guard, LimitReached, RunStopped, only
from oikko_email.verification.engine import Verifier
from oikko_email.verification.pacing import Pacer, PacingSettings

logger = logging.getLogger(__name__)
TENANT = "proof"
READ = ("full_name", "first_name", "last_name", "company", "domain", "website")
READ_EXTRA = ("title", "country", "linkedin_url")
# Invented, uncommon names: nobody by these names should have a mailbox anywhere.
INVENTED = (
    "quillon.abbershaw", "thessaly.vorncott", "oswin.draymarsh", "perpetua.kilverick",
    "caspian.wrothley", "isolde.marchbanksey", "lorcan.tintagelle", "odalys.fenwhistle",
    "ignatius.plumsteadt", "seraphine.dockrill",
)  # fmt: skip


def read_people(path: Path) -> list[PersonQuery]:
    table = read_table(path.read_bytes(), path.name)
    mapping = detect_mapping(table)
    people = []
    for record in records(table, mapping):
        values = {name: record.values.get(name, "") for name in READ}
        extra = {name: record.values[name] for name in READ_EXTRA if record.values.get(name)}
        people.append(PersonQuery(**values, extra=extra))
    return people


def company_of(query: PersonQuery) -> str | None:
    return resolve_domain(domain=query.domain, website=query.website).domain


class ProofServices(Services):
    """The normal services, with the limits between them and the network."""

    def __init__(self, store, domains: set[str], folder: Path, *, sessions: int = 2, **options):
        limits = {
            key: options.pop(key)
            for key in ("per_domain", "total", "accept_listed")
            if key in options
        }
        super().__init__(store, **options)
        self._routing = only(domains, self._routing)
        real = super()._prober()
        self.guard = Guard(real, domains, folder / "replies.jsonl", **limits) if real else None
        if self.fixture is None:
            self.pacer = Pacer(PacingSettings(global_sessions=sessions))

    def _prober(self):
        return self.guard


@dataclass
class Log:
    """Finished work, one JSON line each; a restart skips what is already there."""

    path: Path

    def read(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return {entry["key"]: entry for entry in map(json.loads, lines)}

    def add(self, entry: dict) -> None:
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")


def spread(keys: Iterable, group: Callable) -> list:
    """Round-robin over groups, so the first few items already cover every provider."""
    groups = defaultdict(list)
    for key in keys:
        groups[group(key)].append(key)
    queues = sorted(groups.values(), key=len, reverse=True)
    return [
        queue[i]
        for i in range(max(map(len, queues), default=0))
        for queue in queues
        if i < len(queue)
    ]


class Run:
    def __init__(
        self,
        services: ProofServices,
        people: list[PersonQuery],
        folder: Path,
        *,
        check_ip: Callable[[], str | None] = lambda: None,
        check_every: int = 20,
        workers: int = 2,
    ) -> None:
        self.services = services
        self.people = people
        self.folder = folder
        self.check_ip = check_ip
        self.check_every = check_every
        self.workers = workers
        self.shared = namesakes(people)

    def provider(self, domain: str | None) -> str:
        if domain is None:
            return "none"
        return self._plain_verifier().domain_facts(domain).provider

    def _plain_verifier(self) -> Verifier:
        """DNS only: it has no prober."""
        return Verifier(routing=self.services._routing, prober=None, pacer=self.services.pacer)

    # ----- finder ------------------------------------------------------------

    def find(self, limit: int | None = None, retry: bool = False) -> list[dict]:
        log = Log(self.folder / "finder.jsonl")
        done = log.read()
        waiting = {
            key
            for key, entry in done.items()
            if not entry["result"].get("final", True) or entry.get("skipped")
        }
        order = spread(range(len(self.people)), lambda i: self.provider(company_of(self.people[i])))
        todo = [i for i in order if (str(i) in waiting if retry else str(i) not in done)]
        return self._work(todo[:limit], self._find_one, log)

    def _find_one(self, index: int) -> dict:
        query = self.people[index]
        before = monotonic()
        finder = self.services.finder(TENANT)
        result = finder.find(query, namesake=index in self.shared).to_dict()
        return {"key": str(index), "company": company_of(query), "result": result,
                "seconds": round(monotonic() - before, 1)}  # fmt: skip

    # ----- verifier ----------------------------------------------------------

    def cases(self, own: Iterable[str] = ()) -> list[dict]:
        """Addresses whose truth needs no other tool: published ones, invented ones, and the
        operator's own mailboxes."""
        domains = list(dict.fromkeys(filter(None, map(company_of, self.people))))
        chance = random.Random(2026)
        found = [{"email": email, "truth": "real", "origin": "own mailbox"} for email in own]
        with self.services.store.connect() as connection:
            rows = connection.execute(
                "SELECT domain, min(address) AS address FROM email_evidence"
                " WHERE domain = ANY(%s) AND split_part(address, '@', 2) = domain"
                " AND last_seen_at > now() - interval '30 days' GROUP BY domain",
                (domains,),
            ).fetchall()
        found += [{"email": r["address"], "truth": "real", "origin": "company site"} for r in rows]
        found += [
            {"email": f"{chance.choice(INVENTED)}@{domain}", "truth": "fake", "origin": "invented"}
            for domain in domains
        ]
        return found

    def verify(self, cases: list[dict], limit: int | None = None, retry: bool = False):
        log = Log(self.folder / "verifier.jsonl")
        done = log.read()
        todo = []
        for case in cases:
            entry = done.get(case["email"])
            unfinished = entry and (entry.get("skipped") or not entry["result"].get("final", True))
            if unfinished if retry else entry is None:
                todo.append(case)
        order = spread(todo, lambda case: self.provider(case["email"].rsplit("@", 1)[1]))
        return self._work(order[:limit], self._verify_one, log)

    def _verify_one(self, case: dict) -> dict:
        before = monotonic()
        result = self.services.verifier(TENANT).verify_one(case["email"]).to_dict()
        return {"key": case["email"], **case, "result": result,
                "seconds": round(monotonic() - before, 1)}  # fmt: skip

    # ----- shared ------------------------------------------------------------

    def _work(self, items: list, one: Callable, log: Log) -> list[dict]:
        finished: list[dict] = []
        guard = self.services.guard

        def run(item) -> None:
            if guard and guard.stopped:
                return
            try:
                entry = one(item)
            except LimitReached as limit:
                key = str(item) if isinstance(item, int) else item["email"]
                extra = {} if isinstance(item, int) else item
                entry = {"key": key, **extra, "result": {}, "skipped": str(limit)}
                if isinstance(item, int):
                    entry["company"] = company_of(self.people[item])
            except RunStopped:
                return
            except Exception:  # one bad server must not end the run; the item stays to do
                logger.exception("proof_item_failed")
                return
            log.add(entry)
            finished.append(entry)
            paused = [k for k in self.services.pacer.open_circuits() if k.startswith("provider:")]
            if guard and paused:
                guard.stop(f"{paused[0].split(':')[1]} keeps refusing our checks")

        for start in range(0, len(items), self.check_every):
            if guard and (problem := self.check_ip()):
                guard.stop(problem)
            if guard and guard.stopped:
                break
            with ThreadPoolExecutor(self.workers) as pool:
                list(pool.map(run, items[start : start + self.check_every]))
        return finished


def summary(entries: Iterable[dict]) -> Counter:
    return Counter(entry["result"].get("status", "skipped") for entry in entries)
