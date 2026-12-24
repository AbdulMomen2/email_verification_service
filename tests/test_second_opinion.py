"""A second opinion settles a catch-all candidate only when it confirms exactly one."""

import httpx
import pytest

from oikko_email.finder.engine import Finder, PersonQuery
from oikko_email.finder.patterns import priors
from oikko_email.verification.second_opinion import InstantlyOpinion, Opinion, from_environment
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture


class Stub:
    name = "stub"

    def __init__(self, verified=(), invalid=()):
        self.verified, self.invalid, self.asked = set(verified), set(invalid), []

    def check(self, address):
        self.asked.append(address)
        status = (
            "verified"
            if address in self.verified
            else ("invalid" if address in self.invalid else "unknown")
        )
        return Opinion(status, self.name, True)


@pytest.fixture
def server():
    with running_fixture() as server:
        yield server


MARY = PersonQuery(full_name="Mary Major", domain="catchall.example.org")


def test_one_confirmed_candidate_is_valid_and_named(server):
    opinion = Stub(verified={"mmajor@catchall.example.org"})
    result = Finder(fixture_verifier(server), second_opinion=opinion).find(MARY)
    assert (result.status, result.sub_status) == ("valid", "catch_all_confirmed")
    assert result.email == "mmajor@catchall.example.org"
    assert "second_opinion:stub:verified" in result.reasons and result.billable
    assert len(opinion.asked) == 3


def test_a_lower_ranked_confirmed_candidate_wins(server):
    opinion = Stub(
        verified={"mary.major@catchall.example.org"}, invalid={"mary@catchall.example.org"}
    )
    result = Finder(fixture_verifier(server), second_opinion=opinion).find(MARY)
    assert result.status == "valid" and result.email == "mary.major@catchall.example.org"


@pytest.mark.parametrize(
    "verified", [set(), {"mary@catchall.example.org", "mmajor@catchall.example.org"}]
)
def test_none_or_several_confirmed_stay_a_scored_guess(server, verified):
    result = Finder(fixture_verifier(server), second_opinion=Stub(verified=verified)).find(MARY)
    assert result.status in {"risky", "accept_all"} and not result.billable
    assert any(step.name == "second_opinion" for step in result.steps)


def test_a_server_that_answers_never_asks_the_second_opinion(server):
    opinion = Stub()
    result = Finder(fixture_verifier(server), second_opinion=opinion).find(
        PersonQuery(full_name="Jane Doe", domain="people.example.org")
    )
    assert result.status == "valid" and opinion.asked == []


def test_owner_prior_is_measured():
    owner = priors("owner")
    assert owner["first"] == pytest.approx(0.43) and owner["flast"] == pytest.approx(0.37)


def test_instantly_polls_pending_and_maps_answers():
    answers = iter(
        [httpx.Response(200, json={"verification_status": "pending", "catch_all": "pending"}),
         httpx.Response(200, json={"verification_status": "verified", "catch_all": True})]
    )  # fmt: skip

    def handler(request):
        assert request.headers["Authorization"] == "Bearer k"
        return next(answers)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    opinion = InstantlyOpinion("k", client=client, sleep=lambda s: None).check("a@b.example")
    assert opinion == Opinion("verified", "instantly", True)


def test_instantly_failure_or_refusal_is_unknown():
    def down(request):
        raise httpx.ConnectError("down")

    failed = InstantlyOpinion("k", client=httpx.Client(transport=httpx.MockTransport(down)))
    assert failed.check("a@b.example").status == "unknown"
    refused = InstantlyOpinion(
        "k", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(402)))
    )
    assert refused.check("a@b.example").status == "unknown"


def test_turned_on_only_by_its_key():
    assert from_environment({}) is None
    assert from_environment({"OIKKO_INSTANTLY_API_KEY": "k"}).name == "instantly"


def test_a_server_that_will_not_say_is_settled_by_one_confirmation(server):
    query = PersonQuery(full_name="Ann Lee", domain="novrfy.example.org")
    plain = Finder(fixture_verifier(server)).find(query)
    assert plain.status == "unknown"
    opinion = Stub(verified={"alee@novrfy.example.org"})
    result = Finder(fixture_verifier(server), second_opinion=opinion).find(query)
    assert (result.status, result.sub_status) == ("valid", "server_silent_confirmed")
    assert result.email == "alee@novrfy.example.org"


def test_none_confirmed_asks_up_to_the_limit(server):
    from oikko_email import settings

    opinion = Stub()
    Finder(fixture_verifier(server), second_opinion=opinion).find(MARY)
    assert len(opinion.asked) == settings.get("finder.second_opinion_max") > 3


def test_a_rarer_pattern_the_opinion_confirms_is_checked_once_with_the_server(server, monkeypatch):
    from oikko_email import settings

    real = settings.get
    small = {"ranking.top_k_new_domain": 1, "ranking.top_k_rejected": 1}
    monkeypatch.setattr(settings, "get", lambda key, d=None: small.get(key, real(key, d)))
    opinion = Stub(verified={"jdoe@people.example.org"})
    owner = {"title": "Owner"}
    result = Finder(fixture_verifier(server), second_opinion=opinion).find(
        PersonQuery(full_name="John Doe", domain="people.example.org", extra=owner)
    )
    assert (result.status, result.sub_status) == ("valid", "smtp_accepted")
    assert result.email == "jdoe@people.example.org"
    assert "second_opinion:stub:verified" in result.reasons
    assert "john@people.example.org" not in opinion.asked  # the server already said no
