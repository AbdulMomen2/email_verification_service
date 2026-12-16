"""Find a person's work email: domain → evidence → ranked candidates → verify.

The finder works on a person only. It reaches the verifier through the
`EmailVerifier` protocol, so it can run in-process or against the HTTP API.

Strategy (as in Anymailfinder, Hunter and the open-source finders):
1. Resolve the company domain (explicit domain, website, or a work email).
2. Ask the verifier for domain facts: MX, provider, catch-all.
3. Learn the domain's pattern from verified finds, the uploaded list, and the
   company website (published addresses).
4. Verify candidates in rank order in small batches; stop at the first valid.
5. On accept-all domains no probe can prove a mailbox: return the best candidate
   as catch_all with a confidence that reflects the evidence, never as valid.
"""

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from time import monotonic
from typing import Protocol

from oikko_email.finder.domain import DomainResolution, company_domain_guesses, resolve_domain
from oikko_email.finder.learn import MemoryPatternStore, PatternStore, learn_weights
from oikko_email.finder.names import PersonName, parse_name
from oikko_email.finder.patterns import Candidate, rank_candidates
from oikko_email.finder.web_evidence import WebCollector, WebEvidence
from oikko_email.verification.engine import DomainFacts, VerifierResult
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
    def domain_facts(self, domain: str) -> DomainFacts: ...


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
        max_checks: int = 8,
        batch: int = 3,
        web_base_url: dict[str, str] | None = None,
    ) -> None:
        self.verifier = verifier
        self.patterns = patterns or MemoryPatternStore()
        self.web = web
        self.max_checks = max_checks
        self.batch = batch
        self.web_base_url = web_base_url or {}
        self._facts: dict[str, DomainFacts] = {}

    def find(
        self, query: PersonQuery, *, list_pairs: list[tuple[PersonName, str]] = ()
    ) -> FindResult:
        steps: list[Step] = []
        name = parse_name(query.full_name, query.first_name, query.last_name)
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

        evidence = self._web(domain, steps)
        weights, notes = learn_weights(
            self.patterns.patterns(domain),
            [pair for pair in list_pairs if pair[1].endswith("@" + domain)],
            evidence.named if evidence else None,
        )
        if notes:
            steps.append(Step("pattern_learning", Outcome.INFO, "; ".join(dict.fromkeys(notes))))
        else:
            steps.append(
                Step("pattern_learning", Outcome.INFO, "no domain evidence, using global priors")
            )
        published = evidence.emails if evidence else set()
        candidates = rank_candidates(name, domain, weights, published, limit=self.max_checks)
        steps.append(
            Step(
                "candidates",
                Outcome.INFO,
                ", ".join(f"{c.email.split('@')[0]} ({c.source})" for c in candidates[:5]),
            )
        )

        if facts.catch_all is True or not facts.probe_supported:
            return self._unprovable(name, domain, candidates, facts, steps)
        return self._verify(name, domain, candidates, steps)

    def find_many(self, queries: Sequence[PersonQuery]) -> list[FindResult]:
        """Find for many people; list rows with known emails teach each domain's pattern."""
        pairs: list[tuple[PersonName, str]] = []
        for query in queries:
            if query.email and "@" in query.email:
                name = parse_name(query.full_name, query.first_name, query.last_name)
                if name:
                    pairs.append((name, query.email.strip().lower()))
        return [self.find(query, list_pairs=pairs) for query in queries]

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

    def _domain_facts(self, domain: str) -> DomainFacts:
        if domain not in self._facts:
            self._facts[domain] = self.verifier.domain_facts(domain)
        return self._facts[domain]

    def _web(self, domain: str, steps: list[Step]) -> WebEvidence | None:
        if self.web is None:
            return None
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
        self, name: PersonName, domain: str, candidates: list[Candidate], steps: list[Step]
    ) -> FindResult:
        tried: list[dict] = []
        unknown: list[tuple[Candidate, VerifierResult]] = []
        # The top candidate alone first (most finds hit it), then small batches that share
        # one SMTP session. Few RCPTs per session avoids "too many invalid recipients" blocks.
        bounds = [0, 1]
        while bounds[-1] < len(candidates):
            bounds.append(min(bounds[-1] + self.batch, len(candidates)))
        for start, end in zip(bounds, bounds[1:], strict=False):
            chunk = candidates[start:end]
            started = monotonic()
            results = self.verifier.verify_many([candidate.email for candidate in chunk])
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
                    self.patterns.record(domain, candidate.pattern, verified=True)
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
            return _found(name, domain, candidate, result, tried, steps)
        steps.append(Step("verify", Outcome.FAIL, f"all {len(tried)} candidates were rejected"))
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
    ) -> FindResult:
        """Spec RANK-2: on an accept-all domain verify only the top candidate."""
        best = candidates[0]
        result = self.verifier.verify_many([best.email])[0]
        reason = "accept-all domain" if facts.catch_all else f"{facts.provider} cannot be probed"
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
        if facts.catch_all is True or result.status == Status.ACCEPT_ALL:
            result = self._score_accept_all(best, result, steps)
        return _found(name, domain, best, result, [_tried(best, result)], steps)

    @staticmethod
    def _score_accept_all(
        candidate: Candidate, result: VerifierResult, steps: list[Step]
    ) -> VerifierResult:
        """Spec CA-2/CA-3: the ranking is the answer; score it from the finder's evidence."""
        evidence = CatchAllEvidence(
            pattern=candidate.probability,
            evidence=1.0 if candidate.source == "published" else 0.0,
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
        reasons += [f"catch_all_score:{score}", f"pattern_probability:{evidence.pattern:.2f}"]
        return replace(
            result,
            status=status,
            sub_status=sub_status,
            confidence=score,
            reasons=tuple(dict.fromkeys(reasons)),
            billable=False,
        )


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
