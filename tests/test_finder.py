import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from oikko_email.finder.domain import company_domain_guesses, registrable_domain, resolve_domain
from oikko_email.finder.engine import Finder, PersonQuery
from oikko_email.finder.names import parse_name
from oikko_email.finder.patterns import rank_candidates, which_patterns
from oikko_email.finder.web_evidence import WebCollector
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture


@pytest.mark.parametrize(
    ("raw", "first", "last", "extra"),
    [
        ("Jane Doe", "jane", "doe", {}),
        ("Dr. Jane A. Doe, PhD", "jane", "doe", {"middle": "a"}),
        ("Doe, Jane", "jane", "doe", {}),
        ("José García-López", "jose", "garcialopez", {"lasts": {"garcia", "lopez"}}),
        ("Jürgen Müller", "jurgen", "muller", {"lasts": {"mueller"}}),
        ("Robert (Bob) Smith Jr.", "robert", "smith", {"nick": "bob"}),
        ("Ludwig van Beethoven", "ludwig", "vanbeethoven", {"lasts": {"beethoven"}}),
        ("Seán O'Brien", "sean", "obrien", {}),
    ],
)
def test_name_parsing(raw, first, last, extra):
    name = parse_name(raw)
    assert (name.first, name.last) == (first, last)
    if "middle" in extra:
        assert name.middle == extra["middle"]
    if "lasts" in extra:
        assert extra["lasts"] <= set(name.last_variants)
    if "nick" in extra:
        assert extra["nick"] in name.nicknames


def test_unusable_names():
    assert parse_name("Madonna") is None
    assert parse_name("") is None
    assert parse_name(first="Jane", last="Doe").display == "jane doe"


def test_patterns_and_ranking():
    name = parse_name("Jane Doe")
    assert which_patterns(name, "jdoe") == ["flast"]
    assert which_patterns(name, "jane.doe") == ["first.last"]
    ranked = rank_candidates(name, "acme.com")
    assert [c.email for c in ranked[:3]] == ["jane.doe@acme.com", "jdoe@acme.com", "jane@acme.com"]
    learned = rank_candidates(name, "acme.com", {"lastf": 3.0})
    assert learned[0].email == "doej@acme.com" and learned[0].source == "learned_pattern"
    published = rank_candidates(name, "acme.com", published={"jane_doe@acme.com"})
    assert published[0].source == "published"


def test_domain_resolution():
    assert registrable_domain("https://www.Sales.Acme.co.uk/contact?x=1") == "acme.co.uk"
    assert registrable_domain("acme.com/") == "acme.com"
    assert registrable_domain("not a url") is None
    assert resolve_domain(website="www.acme.com").domain == "acme.com"
    assert resolve_domain(email="ops@acme.com").domain == "acme.com"
    assert resolve_domain(email="me@gmail.com").status == "free_provider_domain"
    assert resolve_domain().status == "domain_unresolved"
    assert company_domain_guesses("Acme Trucking, LLC")[:2] == [
        "acmetrucking.com",
        "acmetrucking.net",
    ]


@pytest.fixture
def server():
    with running_fixture() as smtp:
        yield smtp


def finder(server, **options):
    return Finder(fixture_verifier(server), **options)


def test_finds_first_dot_last_with_one_check(server):
    result = finder(server).find(PersonQuery(full_name="Jane Doe", domain="fixture.example.org"))
    assert (result.status, result.sub_status) == ("valid", "smtp_accepted")
    assert result.billable and result.final and result.candidates_tried == 1
    assert result.email == "jane.doe@fixture.example.org"
    assert result.pattern == "first.last" and result.confidence == 95
    assert [c["email"] for c in result.candidates] == ["jane.doe@fixture.example.org"]
    assert server.data_attempts == 0


def test_learns_the_domain_pattern_after_a_find(server):
    engine = finder(server)
    found = engine.find(
        PersonQuery(first_name="John", last_name="Doe", website="people.example.org")
    )
    assert (found.status, found.email, found.pattern) == (
        "valid",
        "jdoe@people.example.org",
        "flast",
    )
    missing = engine.find(PersonQuery(full_name="Rita Roe", domain="people.example.org"))
    assert missing.candidates[0]["email"] == "rroe@people.example.org"
    assert missing.candidates[0]["source"] == "learned_pattern"
    assert (missing.status, missing.sub_status) == ("not_found", "all_candidates_rejected")
    assert not missing.billable


def test_list_pairs_teach_the_pattern(server):
    results = finder(server).find_many(
        [
            PersonQuery(full_name="Bob Smith", email="smithb@people.example.org"),
            PersonQuery(full_name="Ann Lee", domain="people.example.org"),
        ]
    )
    assert results[1].candidates[0]["email"] == "leea@people.example.org"


def test_catch_all_domain_returns_best_guess_never_valid(server):
    result = finder(server).find(PersonQuery(full_name="Mary Major", domain="catchall.example.org"))
    # Spec CA-2/CA-3: a prior-only guess scores low, so it is risky, never valid.
    assert (result.status, result.sub_status) == ("risky", "catch_all_low_confidence")
    assert result.email == "mary.major@catchall.example.org"
    assert result.confidence == 11 and result.is_catch_all and not result.billable
    assert result.candidates_tried == 1


def test_published_address_on_catch_all_domain_gets_high_confidence(server):
    pages = {
        "https://catchall.example.org/robots.txt": (404, "", ""),
        "https://catchall.example.org/": (
            200,
            "https://catchall.example.org/",
            '<a href="/team">Team</a> write to info [at] catchall [dot] example [dot] org',
        ),
        "https://catchall.example.org/team": (
            200,
            "https://catchall.example.org/team",
            '<a href="mailto:m.major@catchall.example.org">Mary Major</a>'
            " other@unrelated.example.com",
        ),
    }
    web = WebCollector(fetch=lambda url: pages[url])
    result = finder(server, web=web).find(
        PersonQuery(full_name="Mary Major", domain="catchall.example.org")
    )
    assert result.email == "m.major@catchall.example.org"
    assert result.source == "published" and result.status == "accept_all"
    assert result.confidence == 67  # 40 x 0.93 pattern + 30 published
    evidence = web.collect("catchall.example.org")
    assert evidence.emails == {"m.major@catchall.example.org", "info@catchall.example.org"}


@pytest.mark.parametrize(
    ("query", "status"),
    [
        (PersonQuery(company="Acme", domain="fixture.example.org"), "person_required"),
        (PersonQuery(full_name="Jane Doe", domain="gmail.com"), "personal_domain"),
        (PersonQuery(full_name="Jane Doe"), "domain_unresolved"),
        (PersonQuery(full_name="Jane Doe", domain="nowhere.example.org"), "no_mail_host"),
        (PersonQuery(full_name="Jane Doe", domain="busy.example.org"), "blocked"),
    ],
)
def test_finder_statuses(server, query, status):
    assert finder(server).find(query).sub_status == status


class Site(BaseHTTPRequestHandler):
    pages = {
        "/": '<a href="/contact-us">Contact</a><a href="/private">x</a>',
        "/contact-us": '<a href="mailto:sales@acme.example.org">Sales</a>',
        "/private": "secret@acme.example.org",
        "/robots.txt": "User-agent: *\nDisallow: /private\n",
    }

    def do_GET(self):
        body = self.pages.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((body or "").encode())

    def log_message(self, *args):
        pass


def test_http_collector_honors_robots_and_stays_on_site():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        evidence = WebCollector(allow_private=True).collect("acme.example.org", base)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert evidence.emails == {"sales@acme.example.org"}
    assert len(evidence.pages) == 2


def test_http_collector_refuses_private_hosts_by_default():
    evidence = WebCollector().collect("acme.example.org", "http://127.0.0.1:9")
    assert not evidence.pages and evidence.errors


def test_company_name_domain_guess_requires_mail_and_matching_site(server):
    from oikko_email.verification.routing import MailRoute, RoutingEvidence, RoutingStatus
    from oikko_email.verification.smtp_fixture import LOOPBACK, fixture_lookup

    def lookup(domain):
        if domain in {"peoplelogistics.com", "peoplelogistics.net"}:
            return RoutingEvidence(RoutingStatus.MX_PRESENT, (MailRoute("mx", 1, (LOOPBACK,)),))
        return fixture_lookup(domain)

    pages = {
        "https://peoplelogistics.com/robots.txt": (404, "", ""),
        "https://peoplelogistics.com/": (200, "https://peoplelogistics.com/", "Welcome to Parked"),
        "https://peoplelogistics.net/robots.txt": (404, "", ""),
        "https://peoplelogistics.net/": (
            200,
            "https://peoplelogistics.net/",
            "<title>People Logistics LLC</title> Trucking since 1990",
        ),
    }
    verifier = fixture_verifier(server)
    verifier.routing = lookup
    engine = Finder(verifier, web=WebCollector(fetch=lambda url: pages[url]))
    result = engine.find(PersonQuery(full_name="Jane Doe", company="People Logistics, LLC"))
    assert result.mail_domain == "peoplelogistics.net"
    assert any(step.name == "domain_guess" for step in result.steps)
    no_web = Finder(verifier).find(PersonQuery(full_name="Jane Doe", company="People Logistics"))
    assert (no_web.status, no_web.sub_status) == ("not_found", "domain_unresolved")
