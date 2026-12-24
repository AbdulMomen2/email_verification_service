"""Find a person's work email: domain → evidence → ranked candidates → verify.

The finder works on a person only. It reaches the verifier through the
`EmailVerifier` protocol, so it can run in-process or against the HTTP API.

Strategy (as in Anymailfinder, Hunter and the open-source finders):
1. Resolve the company domain (explicit domain, website, or a work email).
2. Ask the verifier for domain facts: MX, provider, catch-all.
3. Learn the domain's pattern from verified finds, the uploaded list, and the
   company website (published addresses); without any, start from the company's size.
4. Verify the top candidates in rank order; stop at the first valid.
5. On accept-all domains no probe can prove a mailbox: return the best candidate
   as catch_all with a confidence that reflects the evidence, never as valid.
"""

import re
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
from time import monotonic
from typing import Protocol

from oikko_email import settings
from oikko_email.finder.domain import DomainResolution, company_domain_guesses, resolve_domain
from oikko_email.finder.learn import (
    MONTH_DAYS,
    MemoryPatternStore,
    Observation,
    PatternStore,
    learn,
    observe,
    observe_labels,
)
from oikko_email.finder.names import NeedsLatinName, PersonName, parse_name
from oikko_email.finder.patterns import Candidate, priors, rank_candidates, size_band
from oikko_email.finder.segments import SegmentStore, blend, segment_key, weight_of
from oikko_email.finder.web_evidence import Sighting, WebCollector, WebEvidence
from oikko_email.verification.engine import DomainFacts, VerifierResult
from oikko_email.verification.pacing import Deferred
from oikko_email.verification.second_opinion import Opinion
from oikko_email.verification.verdict import (
    CatchAllEvidence,
    Outcome,
    Status,
    Step,
    catch_all_band,
    catch_all_score,
)

ROUTABLE = frozenset({"MX_PRESENT", "IMPLICIT_MX"})
GENERIC_WORDS = frozenset({"inc", "llc", "ltd", "corp", "company", "group", "the", "and"})


class EmailVerifier(Protocol):
    def verify_many(self, raws: Sequence[str]) -> list[VerifierResult]: ...
    def domain_facts(self, domain: str, probe: bool = True) -> DomainFacts: ...
    def with_measured(self, score: int | None, reasons: list[str]) -> int | None: ...


@dataclass(frozen=True)
class PersonQuery:
    full_name: str = ""
    first_name: str = ""
    last_name: str = ""
    domain: str = ""
    website: str = ""
    company: str = ""
    email: str = ""  # a known work email at the company (its domain is used)
    middle_name: str = ""
    alias: str = ""  # an informal call name the person also uses (spec NAME-8)
    # Tie-breakers only (spec PER-1): title, country, linkedin_url, phone,
    # company_size, industry. Never used as pattern inputs.
    extra: dict = field(default_factory=dict)

    def parsed_name(self) -> PersonName | None:
        return parse_name(
            self.full_name,
            self.first_name,
            self.last_name,
            middle=self.middle_name,
            alias=self.alias,
            country=self.extra.get("country"),
        )


@dataclass
class FindResult:
    """The finder's answer for one person (spec 2.1 response shape)."""

    status: str  # valid | accept_all | risky | unknown | not_found | do_not_mail
    sub_status: str
    email: str | None = None
    confidence: int | None = None
    reasons: list[str] = field(default_factory=list)
    provider_class: str | None = None
    is_catch_all: bool | None = None
    mail_domain: str | None = None
    candidates_tried: int = 0
    evidence: list[dict] = field(default_factory=list)
    verified_at: str | None = None
    from_cache: bool = False
    final: bool = True
    retry_after_seconds: int | None = None
    billable: bool = False
    pattern: str | None = None
    source: str | None = None
    name: str | None = None
    verification: dict | None = None
    candidates: list[dict] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    request_id: str | None = None

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["steps"] = [{**asdict(step), "outcome": step.outcome.value} for step in self.steps]
        return payload


def not_found(sub_status: str, steps: list[Step], **values) -> FindResult:
    return FindResult(
        Status.NOT_FOUND.value, sub_status, steps=steps, reasons=[sub_status], **values
    )


def _ms(started: float) -> int:
    return int((monotonic() - started) * 1000)


class Finder:
    def __init__(
        self,
        verifier: EmailVerifier,
        *,
        patterns: PatternStore | None = None,
        web: WebCollector | None = None,
        max_checks: int | None = None,
        web_base_url: dict[str, str] | None = None,
        second_opinion=None,
        segments: SegmentStore | None = None,
    ) -> None:
        """`second_opinion`: a `SecondOpinion` asked about catch-all candidates.
        `segments`: pattern totals per segment of people, updated by confirmations."""
        self.second_opinion = second_opinion
        self.segments = segments
        self._current = threading.local()  # the segment of the person being found
        self.verifier = verifier
        self.patterns = patterns or MemoryPatternStore()
        self.web = web
        self.max_checks = max_checks
        self.web_base_url = web_base_url or {}
        self._facts: dict[str, DomainFacts] = {}

    def find(
        self,
        query: PersonQuery,
        *,
        list_pairs: Sequence[tuple[PersonName, str]] = (),
        namesake: bool = False,
    ) -> FindResult:
        """`namesake`: the list has another person with this name at this company."""
        steps: list[Step] = []
        try:
            name = query.parsed_name()
        except NeedsLatinName:
            steps.append(
                Step("name", Outcome.FAIL, "this script leaves vowels out; use the Latin spelling")
            )
            return not_found("latin_name_required", steps)
        if name is None:
            steps.append(Step("name", Outcome.FAIL, "a person's name is required"))
            return not_found("person_required", steps)
        steps.append(Step("name", Outcome.PASS, name.display))

        resolution: DomainResolution = resolve_domain(
            domain=query.domain, website=query.website, email=query.email
        )
        if resolution.domain is None and resolution.status == "domain_unresolved" and query.company:
            resolution = self._guess_domain(query.company, steps)
        if resolution.domain is None:
            steps.append(Step("domain", Outcome.FAIL, resolution.detail))
            sub = {"free_provider_domain": "personal_domain"}.get(
                resolution.status, resolution.status
            )
            return not_found(sub, steps, name=name.display)
        domain = resolution.domain
        steps.append(Step("domain", Outcome.PASS, f"{domain} ({resolution.detail})"))

        started = monotonic()
        facts = self._domain_facts(domain)
        for alternate in resolution.alternates:
            if facts.routing in ROUTABLE:
                break
            steps.extend(facts.steps)
            steps.append(Step("domain", Outcome.INFO, f"{domain} has no mail; trying {alternate}"))
            domain, facts = alternate, self._domain_facts(alternate)
        steps.extend(facts.steps)
        evidence = self._web(domain, steps)
        if moved := self._moved(domain, facts, evidence, steps):
            domain, facts = moved
        if facts.routing not in ROUTABLE:
            steps.append(Step("mail_server", Outcome.FAIL, f"{domain} does not receive email"))
            return not_found("no_mail_host", steps, mail_domain=domain, name=name.display)
        catch_all_note = {True: "accept-all domain", False: "rejects unknown users"}.get(
            facts.catch_all, "catch-all state unknown"
        )
        steps.append(
            Step(
                "mail_server",
                Outcome.WARN if facts.catch_all is not False else Outcome.PASS,
                f"{facts.provider}, {catch_all_note}",
                _ms(started),
            )
        )

        seen = [s for s in evidence.sightings if s.address.endswith("@" + domain)]
        known = self.patterns.observations(domain)
        for other, email in list_pairs:
            if email.endswith("@" + domain):
                known += observe(other, email, "customer_list")
        known += observe_labels({s.address: (s.label, s.last_seen_at) for s in seen if s.label})
        size = query.extra.get("company_size") or _size_from_title(query.extra.get("title"))
        prior = priors(size, query.extra.get("industry"), query.extra.get("country"))
        band = size if size in settings.get("finder.size_priors") else size_band(size)
        self._current.segment = segment_key(
            band, query.extra.get("title"), query.extra.get("country")
        )
        if self.segments is not None:
            prior = blend(prior, self.segments.counts(self._current.segment))
        learned = learn(known, prior)
        if learned.people:
            note = f"{learned.top} fits {learned.top_people} of {learned.people} known addresses"
            if learned.replaced:
                note += f"; it has replaced {learned.replaced}"
        else:
            note = f"no known addresses; using patterns typical for {band} people"
        steps.append(Step("pattern_learning", Outcome.INFO, note))

        strengths = _strengths(name, seen)
        first = self.max_checks or settings.get(
            "ranking.top_k" if learned.people else "ranking.top_k_new_domain"
        )
        # More are ranked than first tried: they are asked only if the server clearly rejects
        # every one of the first, which costs little and finds people with rarer patterns.
        candidates = rank_candidates(
            name,
            domain,
            learned.probabilities,
            strengths,
            learned=learned.people > 0,
            limit=first if self.max_checks else max(first, self._rank_limit()),
        )
        exact = [email for email, strength in strengths.items() if strength >= 1.0]
        if len(exact) > 1 or (namesake and not exact):
            steps.append(
                Step("person", Outcome.FAIL, f"more than one {name.display} at this company")
            )
            return not_found("ambiguous_person", steps, mail_domain=domain, name=name.display)
        if not exact and _frontline(query.extra.get("title")):
            steps.append(
                Step("person", Outcome.FAIL, "this kind of job rarely comes with a mailbox")
            )
            return not_found("no_work_email_likely", steps, mail_domain=domain, name=name.display)
        steps.append(
            Step(
                "candidates",
                Outcome.INFO,
                ", ".join(candidate.email.split("@")[0] for candidate in candidates),
            )
        )

        if facts.catch_all is True or not facts.probe_supported:
            result = self._unprovable(name, domain, candidates, facts, steps, seen)
        else:
            result = self._verify(name, domain, candidates, steps, seen, first)
        result.evidence = _lineage(result, seen, known)
        return result

    def find_many(self, queries: Sequence[PersonQuery]) -> list[FindResult]:
        """Find for many people; list rows with known emails teach each domain's pattern."""
        pairs = known_pairs(queries)
        shared = namesakes(queries)
        return [
            self.find(query, list_pairs=pairs, namesake=index in shared)
            for index, query in enumerate(queries)
        ]

    # ----- internals ------------------------------------------------------------

    def _guess_domain(self, company: str, steps: list[Step]) -> DomainResolution:
        """Company name → domain, accepted only when it receives mail AND its homepage
        names the company. Without website access no guess is made."""
        if self.web is None:
            return DomainResolution(
                None, "none", "domain_unresolved", "no domain; company-name lookup needs web access"
            )
        tokens = [token for token in re.findall(r"[a-z0-9]+", company.lower()) if len(token) > 2]
        tokens = [token for token in tokens if token not in GENERIC_WORDS] or tokens
        for guess in company_domain_guesses(company)[:8]:
            facts = self._domain_facts(guess)
            if facts.routing not in ROUTABLE:
                continue
            evidence = self.web.collect(guess, self.web_base_url.get(guess))
            text = evidence.text.lower()
            if tokens and all(token in text for token in tokens[:3]):
                steps.append(
                    Step(
                        "domain_guess",
                        Outcome.WARN,
                        f"{guess}: receives mail and its site names {company}",
                    )
                )
                return DomainResolution(guess, "company", "ok", "guessed from the company name")
        return DomainResolution(
            None, "none", "domain_unresolved", f"no verified domain found for {company}"
        )

    def _moved(
        self, domain: str, facts: DomainFacts, evidence: WebEvidence, steps: list[Step]
    ) -> tuple[str, DomainFacts] | None:
        """Spec DOM-2: the website forwards to another domain. Use that one when the first
        receives no mail, or when the site publishes addresses only there."""
        target = evidence.redirect_domain
        if target is None:
            return None
        hosts = {address.rsplit("@", 1)[-1] for address in evidence.emails}
        if facts.routing in ROUTABLE and not (target in hosts and domain not in hosts):
            return None
        moved = self._domain_facts(target)
        if moved.routing not in ROUTABLE:
            return None
        steps.append(Step("domain", Outcome.INFO, f"{domain} forwards to {target}; using it"))
        steps.extend(moved.steps)
        return target, moved

    def _domain_facts(self, domain: str) -> DomainFacts:
        if domain not in self._facts:
            # The first candidate session asks the test address too: no session of its own.
            self._facts[domain] = self.verifier.domain_facts(domain, probe=False)
        return self._facts[domain]

    def _web(self, domain: str, steps: list[Step]) -> WebEvidence:
        if self.web is None:
            return WebEvidence(domain)
        started = monotonic()
        evidence = self.web.collect(domain, self.web_base_url.get(domain))
        detail = f"{len(evidence.pages)} pages, {len(evidence.emails)} emails on {domain}"
        if evidence.errors and not evidence.pages:
            detail += f" ({evidence.errors[0]})"
        steps.append(
            Step(
                "website",
                Outcome.PASS if evidence.emails else Outcome.INFO,
                detail,
                _ms(started),
            )
        )
        return evidence

    def _verify(
        self,
        name: PersonName,
        domain: str,
        candidates: list[Candidate],
        steps: list[Step],
        seen: list[Sighting],
        first: int | None = None,
    ) -> FindResult:
        tried: list[dict] = []
        unknown: list[tuple[Candidate, VerifierResult]] = []
        # The top candidate alone first (most finds hit it), then the rest in one SMTP session.
        # The rest go only after every earlier one was rejected (an unknown stops the loop).
        first = min(first or len(candidates), len(candidates))
        probed = min(len(candidates), max(first, settings.get("ranking.top_k_rejected")))
        ranked = candidates  # all of them, for a second opinion on a catch-all server
        rare = candidates[probed:]  # never sent to the server; only a second opinion hears them
        candidates = candidates[:probed]
        bounds = sorted({0, min(1, first), first, len(candidates)})
        for start, end in zip(bounds, bounds[1:], strict=False):
            if start >= first and unknown:
                break  # the extra candidates are only for servers that answered every one
            chunk = candidates[start:end]
            started = monotonic()
            results = self.verifier.verify_many([candidate.email for candidate in chunk])
            _raise_deferred(results)
            if not start and results[0].is_catch_all:
                # The first session's test address was accepted too: nothing here is provable.
                return self._accept_all(
                    name, domain, chunk[0], results[0], "accept-all domain", steps, seen, ranked
                )
            for candidate, result in zip(chunk, results, strict=True):
                if result.status == Status.DO_NOT_MAIL:
                    return _suppressed(name, domain, steps)
                tried.append(_tried(candidate, result))
                if result.status == Status.VALID:
                    steps.append(
                        Step(
                            "verify",
                            Outcome.PASS,
                            f"{candidate.email} accepted after {len(tried)} checks",
                            _ms(started),
                        )
                    )
                    self._confirmed(domain, candidate, "verified_find")
                    return _found(name, domain, candidate, result, tried, steps)
                if result.status in {Status.UNKNOWN, Status.ACCEPT_ALL, Status.RISKY}:
                    unknown.append((candidate, result))
            if len(unknown) == len(tried):
                # Nothing was rejected: the server is not answering usefully. Stop probing.
                break
        if unknown:
            candidate, result = unknown[0]
            steps.append(
                Step(
                    "verify",
                    Outcome.WARN,
                    f"{len(tried)} checked; no definite answer ({result.sub_status})",
                )
            )
            if result.status == Status.UNKNOWN and self.second_opinion is not None:
                # The server would not answer us (blocked, greylisting, timeouts).
                confirmed = self._second_opinion(
                    domain, candidates, result, steps, "server_silent_confirmed"
                )
                if confirmed is not None:
                    candidate, result = confirmed
            return _found(name, domain, candidate, result, tried, steps)
        steps.append(Step("verify", Outcome.FAIL, f"all {len(tried)} candidates were rejected"))
        if rare and self.second_opinion is not None:
            found = self._rare_pattern(name, domain, rare, tried, steps)
            if found is not None:
                return found
        return not_found(
            "all_candidates_rejected",
            steps,
            mail_domain=domain,
            name=name.display,
            candidates=tried,
            candidates_tried=len(tried),
        )

    def _unprovable(
        self,
        name: PersonName,
        domain: str,
        candidates: list[Candidate],
        facts: DomainFacts,
        steps: list[Step],
        seen: list[Sighting],
    ) -> FindResult:
        """Spec RANK-2: on an accept-all domain verify only the top candidate."""
        best = candidates[0]
        result = self.verifier.verify_many([best.email])[0]
        _raise_deferred([result])
        reason = "accept-all domain" if facts.catch_all else f"{facts.provider} cannot be probed"
        return self._accept_all(name, domain, best, result, reason, steps, seen, candidates)

    def _accept_all(
        self,
        name: PersonName,
        domain: str,
        best: Candidate,
        result: VerifierResult,
        reason: str,
        steps: list[Step],
        seen: list[Sighting],
        candidates: Sequence[Candidate] = (),
    ) -> FindResult:
        """The best candidate's answer where the server cannot say no, scored by evidence."""
        steps.append(
            Step(
                "verify",
                Outcome.WARN,
                f"{reason}: best candidate {best.email} by {best.source} (not provable)",
            )
        )
        if result.status == Status.DO_NOT_MAIL:
            return _suppressed(name, domain, steps)
        if result.status == Status.INVALID:
            return not_found(
                "all_candidates_rejected",
                steps,
                mail_domain=domain,
                name=name.display,
                candidates=[_tried(best, result)],
                candidates_tried=1,
            )
        if result.is_catch_all and self.second_opinion is not None:
            confirmed = self._second_opinion(domain, candidates or [best], result, steps)
            if confirmed is not None:
                best, result = confirmed
                return _found(name, domain, best, result, [_tried(best, result)], steps)
        if result.is_catch_all or result.status == Status.ACCEPT_ALL:
            result = self._score_accept_all(
                best, result, steps, _seen_lately(name, best.email, seen)
            )
            reasons = [r for r in result.reasons if not r.startswith(("measured_on", "score_is"))]
            confidence = self.verifier.with_measured(result.confidence, reasons)
            result = replace(result, confidence=confidence, reasons=tuple(reasons))
        return _found(name, domain, best, result, [_tried(best, result)], steps)

    def _confirmed(self, domain: str, candidate: Candidate, source: str) -> None:
        """A confirmed address teaches its company's pattern and its segment's mix."""
        if candidate.pattern == "other":
            return
        self.patterns.record(domain, candidate.email, candidate.pattern, source)
        segment = getattr(self._current, "segment", None)
        if self.segments is not None and segment:
            self.segments.add(segment, candidate.pattern, weight_of(source))

    def _ask(self, candidates: Sequence[Candidate]) -> list[tuple[Candidate, Opinion]]:
        """The second opinion on each candidate, asked all at once."""
        if not candidates:
            return []
        with ThreadPoolExecutor(len(candidates)) as pool:
            answers = pool.map(lambda c: self.second_opinion.check(c.email), candidates)
            return list(zip(candidates, answers, strict=True))

    def _rank_limit(self) -> int:
        """Candidates ranked: those the server may hear, plus rarer ones for a second opinion."""
        probed = settings.get("ranking.top_k_rejected")
        if self.second_opinion is None:
            return probed
        return probed + settings.get("finder.second_opinion_max")

    def _rare_pattern(
        self,
        name: PersonName,
        domain: str,
        rare: Sequence[Candidate],
        tried: list[dict],
        steps: list[Step],
    ) -> FindResult | None:
        """The server rejected every usual pattern: a rarer one the second opinion confirms is
        checked once with the server itself, so the answer rests on our own proof."""
        started = monotonic()
        opinions = self._ask(rare)
        confirmed = [(c, o) for c, o in opinions if o.status == "verified"]
        summary = ", ".join(f"{c.email.split('@')[0]} {o.status}" for c, o in opinions)
        provider = opinions[0][1].provider if opinions else "none"
        if len(confirmed) != 1:
            steps.append(Step("second_opinion", Outcome.INFO, f"{provider}: {summary}"))
            return None
        candidate, opinion = confirmed[0]
        steps.append(Step("second_opinion", Outcome.PASS, f"{provider}: {summary}", _ms(started)))
        result = self.verifier.verify_many([candidate.email])[0]
        _raise_deferred([result])
        tried.append(_tried(candidate, result))
        if result.status != Status.VALID:
            return None
        self._confirmed(domain, candidate, "verified_find")
        result = replace(result, reasons=tuple(dict.fromkeys([*result.reasons, opinion.reason])))
        return _found(name, domain, candidate, result, tried, steps)

    def _second_opinion(
        self,
        domain: str,
        candidates: Sequence[Candidate],
        result: VerifierResult,
        steps: list[Step],
        sub_status: str = "catch_all_confirmed",
    ) -> tuple[Candidate, VerifierResult] | None:
        """Ask the second opinion about the best few candidates, and a few more if it confirms
        none. Exactly one confirmed is the answer; none or several leave ours in charge."""
        started = monotonic()
        first = _how_many(candidates)
        opinions = self._ask(candidates[:first])
        if not any(o.status == "verified" for _, o in opinions):
            opinions += self._ask(candidates[first : settings.get("finder.second_opinion_max")])
        confirmed = [(c, o) for c, o in opinions if o.status == "verified"]
        summary = ", ".join(f"{c.email.split('@')[0]} {o.status}" for c, o in opinions)
        provider = opinions[0][1].provider if opinions else "none"
        if len(confirmed) != 1:
            note = "several confirmed" if confirmed else "none confirmed"
            steps.append(
                Step("second_opinion", Outcome.WARN, f"{provider}: {summary}; {note}", _ms(started))
            )
            return None
        candidate, opinion = confirmed[0]
        steps.append(Step("second_opinion", Outcome.PASS, f"{provider}: {summary}", _ms(started)))
        if candidate.email != result.email and result.is_catch_all:
            result = self.verifier.verify_many([candidate.email])[0]  # domain known: no probe
            _raise_deferred([result])
            if result.status in {Status.DO_NOT_MAIL, Status.INVALID}:
                return None
        elif candidate.email != result.email:
            result = replace(result, email=candidate.email)  # the silent server is not asked again
        self._confirmed(domain, candidate, "second_opinion")
        reasons = [r for r in result.reasons if not r.startswith(("measured_on", "score_is"))]
        return candidate, replace(
            result,
            status=Status.VALID,
            sub_status=sub_status,
            confidence=settings.get("finder.second_opinion_confidence"),
            reasons=tuple(dict.fromkeys([*reasons, opinion.reason])),
            billable=True,
        )

    @staticmethod
    def _score_accept_all(
        candidate: Candidate, result: VerifierResult, steps: list[Step], employed: bool
    ) -> VerifierResult:
        """Spec CA-2/CA-3: the ranking is the answer; score it from the finder's evidence."""
        evidence = CatchAllEvidence(
            pattern=candidate.probability,
            evidence=candidate.evidence,
            employment_fresh=employed,
            bounced="hard_bounce_history" in result.reasons,
        )
        score = catch_all_score(evidence)
        status, sub_status = catch_all_band(score)
        steps.append(
            Step(
                "catch_all_score",
                Outcome.INFO,
                f"{score} = pattern {evidence.pattern:.2f}"
                + (", published address" if evidence.evidence else "")
                + f" → {status.value}",
            )
        )
        reasons = [r for r in result.reasons if not r.startswith("catch_all_score:")]
        if not employed:  # PER-3: a leaver's address may still accept mail
            reasons.append("employment_unconfirmed")
        reasons += [f"catch_all_score:{score}", f"pattern_probability:{evidence.pattern:.2f}"]
        return replace(
            result,
            status=status,
            sub_status=sub_status,
            confidence=score,
            reasons=tuple(dict.fromkeys(reasons)),
            billable=False,
        )


def known_pairs(queries: Sequence[PersonQuery]) -> list[tuple[PersonName, str]]:
    """People in the list whose address is known; they show how their company builds it."""
    pairs = []
    for query in queries:
        if "@" in query.email:
            try:
                name = query.parsed_name()
            except NeedsLatinName:
                continue
            if name and name.last:
                pairs.append((name, query.email.strip().lower()))
    return pairs


def namesakes(queries: Sequence[PersonQuery]) -> set[int]:
    """PER-2: rows that name different people with the same name at the same company. A
    repeated row is the same person; a different profile or job title is not."""
    groups: dict[tuple[str, str], list[int]] = {}
    for index, query in enumerate(queries):
        try:
            name = query.parsed_name()
        except NeedsLatinName:
            continue
        company = resolve_domain(
            domain=query.domain, website=query.website, email=query.email
        ).domain
        if name and company:
            groups.setdefault((name.display, company), []).append(index)
    found: set[int] = set()
    for rows in groups.values():
        for key in ("linkedin_url", "title"):
            values = {
                str(queries[i].extra.get(key) or "").strip().lower().rstrip("/") for i in rows
            }
            if len(values - {""}) > 1:
                found.update(rows)
                break
            if values - {""} and key == "linkedin_url":
                break  # one profile: one person, whatever the titles say
    return found


def _frontline(title: str | None) -> bool:
    """PER-4: drivers, cashiers and the like, but not their managers."""
    words = " " + re.sub(r"[^a-z]+", " ", (title or "").lower()) + " "
    if any(f" {word} " in words for word in settings.get("finder.office_words")):
        return False
    return any(f" {job} " in words for job in settings.get("finder.frontline_titles"))


def _size_from_title(title: str | None) -> str | None:
    """The people who own or founded a company mostly appear in lists of small companies."""
    words = " " + re.sub(r"[^a-z]+", " ", (title or "").lower()) + " "
    owner = any(f" {word} " in words for word in settings.get("finder.owner_titles"))
    return settings.get("finder.owner_size_band") if owner else None


def _names_person(name: PersonName, label: str) -> bool:
    try:
        other = parse_name(label)
    except NeedsLatinName:
        return False
    if other is None or not other.last:
        return False
    spelled = {(variant.first, variant.last) for variant in name.variants}
    return (other.first, other.last) in spelled


def _strengths(name: PersonName, seen: list[Sighting]) -> dict[str, float]:
    """How strongly the company's pages support each address: 1.0 when it stands next to this
    person's name, otherwise by number of pages and age."""
    now = datetime.now(UTC)
    half_life = settings.get("inference.recency_half_life_months") * MONTH_DAYS
    pages: dict[str, list[Sighting]] = {}
    for sighting in seen:
        pages.setdefault(sighting.address, []).append(sighting)
    strengths = {}
    for address, group in pages.items():
        if any(sighting.label and _names_person(name, sighting.label) for sighting in group):
            strengths[address] = 1.0
            continue
        last = max((s.last_seen_at for s in group if s.last_seen_at), default=now)
        fresh = 0.5 ** (max(0.0, (now - last).days) / half_life)
        strengths[address] = round(min(0.95, 0.7 + 0.1 * len(group)) * fresh, 3)
    return strengths


def _seen_lately(name: PersonName, email: str, seen: list[Sighting]) -> bool:
    """PER-3: the company's site showed this person within the last 90 days."""
    limit = settings.get("catch_all.employment_fresh_days")
    now = datetime.now(UTC)
    return any(
        (s.address == email or (s.label and _names_person(name, s.label)))
        and s.last_seen_at is not None
        and (now - s.last_seen_at).days <= limit
        for s in seen
    )


def _lineage(result: FindResult, seen: list[Sighting], known: list[Observation]) -> list[dict]:
    """EVD-1: what the returned address rests on, strongest first."""
    if result.email is None:
        return []
    found = [
        {
            "source_type": sighting.source_type,
            "source_url": sighting.url,
            "first_seen_at": sighting.first_seen_at.isoformat() if sighting.first_seen_at else None,
            "last_seen_at": sighting.last_seen_at.isoformat() if sighting.last_seen_at else None,
        }
        for sighting in seen
        if sighting.address == result.email
    ]
    # Other people only: an earlier find of this same address proves nothing new.
    own = {result.email, sha256(result.email.encode()).hexdigest()}
    others = {item.person: item.pattern for item in known if item.person not in own}
    same = sum(pattern == result.pattern for pattern in others.values())
    if same:
        found.append(
            {
                "source_type": "domain_pattern",
                "source_url": None,
                "pattern": result.pattern,
                "people": same,
                "known_people": len(others),
            }
        )
    return found


def _how_many(candidates: Sequence[Candidate]) -> int:
    """Second opinions to ask first: one when the top pattern is clearly ahead, else the
    best few that together hold most of the probability."""
    most = settings.get("finder.second_opinion_candidates")
    if candidates and candidates[0].probability >= settings.get("finder.second_opinion_confident"):
        return 1
    covered, count = 0.0, 0
    for candidate in candidates[:most]:
        covered += candidate.probability
        count += 1
        if covered >= settings.get("finder.second_opinion_coverage") and count >= 2:
            break
    return max(1, count)


def _raise_deferred(results: list[VerifierResult]) -> None:
    """Some mailbox could not be asked yet. Answers already given are cached, so starting
    over later asks nothing twice."""
    waits = [result.deferred_s for result in results if result.deferred_s is not None]
    if waits:
        raise Deferred(max(waits))


def _suppressed(name: PersonName, domain: str, steps: list[Step]) -> FindResult:
    """R9: the person opted out. Say so, without the address and without offering another."""
    kept = [step for step in steps if step.name not in {"candidates", "verify"}]
    kept.append(Step("suppression", Outcome.FAIL, "this person is on the suppression list"))
    return FindResult(
        Status.DO_NOT_MAIL.value,
        "suppressed",
        reasons=["suppressed"],
        mail_domain=domain,
        name=name.display,
        steps=kept,
    )


def _tried(candidate: Candidate, result: VerifierResult) -> dict:
    return {
        "email": candidate.email,
        "pattern": candidate.pattern,
        "source": candidate.source,
        "status": result.status.value,
        "sub_status": result.sub_status,
        "smtp_code": result.smtp_code,
    }


def _found(
    name: PersonName,
    domain: str,
    candidate: Candidate,
    result: VerifierResult,
    tried: list[dict],
    steps: list[Step],
) -> FindResult:
    """A returned address: the verifier's status, plus how the candidate was chosen."""
    reasons = [f"pattern:{candidate.pattern}:{candidate.score:.2f}", *result.reasons]
    if candidate.source == "published":
        reasons.insert(0, "evidence:company_site")
    return FindResult(
        result.status.value,
        result.sub_status,
        email=candidate.email,
        confidence=result.confidence,
        reasons=list(dict.fromkeys(reasons)),
        provider_class=result.provider_class,
        is_catch_all=result.is_catch_all,
        mail_domain=domain,
        candidates_tried=len(tried),
        verified_at=result.verified_at,
        from_cache=result.from_cache,
        final=result.final,
        retry_after_seconds=result.retry_after_seconds,
        billable=result.status == Status.VALID,
        pattern=candidate.pattern,
        source=candidate.source,
        name=name.display,
        verification=result.to_dict(),
        candidates=tried,
        steps=steps,
    )
