import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from oikko_email.finder.benchmark import run_finder_benchmark
from oikko_email.finder.domain import company_domain_guesses, registrable_domain, resolve_domain
from oikko_email.finder.engine import Finder, PersonQuery
from oikko_email.finder.learn import Observation, learn
from oikko_email.finder.names import NeedsLatinName, parse_name
from oikko_email.finder.patterns import priors, rank_candidates, size_band, which_patterns
from oikko_email.finder.web_evidence import WebCollector
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture


def readings(name, limit=0.3):
    """`first last` of each variant within the penalty limit."""
    return {f"{v.first} {v.last}".strip() for v in name.variants if v.penalty <= limit}


@pytest.mark.parametrize(
    ("raw", "country", "first", "last", "also"),
    [
        ("Jane Doe", "", "jane", "doe", set()),
        ("Doe, Jane", "", "jane", "doe", set()),
        # NAME-1 titles and degrees; md is a degree only at the end
        ("Dr. Jane A. Doe, PhD", "", "jane", "doe", set()),
        ("Eng. Omar Farouk", "", "omar", "farouk", {"umar farouk"}),
        ("Sarah Lane, MD", "", "sarah", "lane", set()),
        # NAME-2, 3, 4
        ("Seán O'Brien", "", "sean", "obrien", set()),
        ("Jürgen Müller", "", "jurgen", "muller", {"jurgen mueller"}),
        ("Jean-Pierre Dubois", "", "jeanpierre", "dubois",
         {"jean-pierre dubois", "jean dubois", "jp dubois"}),
        ("José García-López", "", "jose", "garcialopez",
         {"jose garcia", "jose lopez", "jose garcia-lopez"}),
        # NAME-5 two surnames: father's first in Spanish, last in Portuguese
        ("María García López", "ES", "maria", "garcia",
         {"maria lopez", "maria garcialopez", "maria garcia-lopez"}),
        ("Juan Carlos García López", "Mexico", "juan", "garcia", {"juancarlos garcia"}),
        ("João Silva Santos", "BR", "joao", "santos", {"joao silva"}),
        ("Jose Garcia Smith", "", "jose", "smith", {"jose garcia"}),
        # NAME-6 particles, with and without
        ("Ludwig van Beethoven", "", "ludwig", "vanbeethoven", {"ludwig beethoven"}),
        ("Ahmed Al-Rashid", "", "ahmed", "alrashid", {"ahmed rashid"}),
        ("Siti binti Hassan", "", "siti", "bintihassan", {"siti hassan"}),
        # NAME-7 family name first
        ("Tanaka Taro", "JP", "taro", "tanaka", {"tanaka taro"}),
        ("Wang Wei", "", "wang", "wei", {"wei wang"}),
        ("Kim Min Jun", "KR", "minjun", "kim", {"mj kim"}),
        ("Kim Johnson", "", "kim", "johnson", set()),
        # NAME-8 Muhammad as a prefix
        ("Md. Rahim Uddin", "", "rahim", "uddin", {"md uddin", "mdrahim uddin"}),
        ("Mohammad Arif Khan", "", "arif", "khan", {"mohammad khan"}),
        ("Mohammed Ali", "", "mohammed", "ali", {"muhammad ali"}),
        ("Md. Rahim", "", "rahim", "", {"md rahim"}),
        # NAME-9 spellings
        ("Abdul Rahman Chowdhury", "", "abdulrahman", "chowdhury", {"abdulrahman choudhury"}),
        # NAME-10 one name: nothing is invented
        ("Madonna", "", "madonna", "", set()),
        # NAME-11 nicknames both ways
        ("Robert (Bob) Smith Jr.", "", "robert", "smith", {"bob smith"}),
        ("Bob Miller", "", "bob", "miller", {"robert miller"}),
        # NAME-12 other scripts
        ("Иван Петров", "", "ivan", "petrov", set()),
        ("Петров Иван Сергеевич", "", "ivan", "petrov", set()),
        ("김민준", "", "minjun", "kim", {"minjun gim"}),
        ("王伟", "", "wei", "wang", set()),
        ("欧阳娜娜", "", "nana", "ouyang", set()),
    ],
)  # fmt: skip
def test_name_readings(raw, country, first, last, also):
    name = parse_name(raw, country=country)
    assert (name.first, name.last) == (first, last)
    assert also <= readings(name)
    penalties = [variant.penalty for variant in name.variants]
    assert penalties == sorted(penalties) and penalties[0] <= 0.2 and penalties[-1] <= 0.3


def test_name_columns_alias_and_unusable_names():
    assert parse_name("") is None and parse_name("...") is None
    assert parse_name(first="Jane", last="Doe").display == "jane doe"
    assert parse_name(first="Jane Ann", last="Doe").middle == "ann"
    assert parse_name(first="Md.", last="Rahim").first == "rahim"
    two = parse_name(first="María", last="García López", country="ES")
    assert (two.first, two.last) == ("maria", "garcia")
    called = parse_name("Md. Shafiqul Islam", alias="Shafiq")
    assert "shafiq islam" in readings(called, 0.05)
    # Japanese kanji get Chinese readings, so every guess carries doubt.
    assert parse_name("田中 太郎", country="JP").variants[0].penalty == 0.2
    for raw in ("রহিম উদ্দিন", "محمد علي", "राहुल शर्मा", "גל כהן"):
        with pytest.raises(NeedsLatinName):
            parse_name(raw)


def test_patterns_and_priors_by_company_size():
    name = parse_name("Jane Mary Doe")
    assert which_patterns(name, "jdoe") == ["flast"]
    assert which_patterns(name, "janemarydoe") == ["firstmiddlelast"]
    assert which_patterns(parse_name("Madonna"), "madonna") == ["first"]
    for size, band in {
        "": "51-200", "unknown": "51-200", "3": "1-10", "11-50 employees": "11-50",
        "1,001-5,000": "1001-5000", "10k+": "5001-10000", "10,001+": "10001+", "25000": "10001+",
    }.items():  # fmt: skip
        assert size_band(size) == band, size
    assert priors("1-10")["first"] == pytest.approx(0.71)
    assert sum(priors("10001+", "finance", "JP").values()) == pytest.approx(1)
    assert priors(country="Japan")["last.first"] > 3 * priors()["last.first"]


def test_ranking_formula():
    name = parse_name("Jane Doe")
    ranked = rank_candidates(name, "acme.com", priors("10001+"))
    assert [c.email for c in ranked] == ["jane.doe@acme.com", "jdoe@acme.com", "jane@acme.com"]
    assert ranked[0].score == pytest.approx(0.6 * 0.56, abs=1e-3)
    seen = rank_candidates(name, "acme.com", priors(), {"jane_doe@acme.com": 0.8})
    assert (seen[0].email, seen[0].source) == ("jane_doe@acme.com", "published")
    named = rank_candidates(name, "acme.com", priors(), {"jd77@acme.com": 1.0})
    assert (named[0].email, named[0].score, named[0].pattern) == ("jd77@acme.com", 1.0, "other")


def seen(pattern, person, months=0, source="verified_find"):
    when = datetime.now(UTC) - timedelta(days=30.44 * months)
    return Observation(pattern, person, source, when)


def test_learning_blends_with_the_prior_and_ages():
    prior = priors()
    assert learn([], prior).probabilities == prior
    one = learn([seen("lastf", "a")], prior)
    assert one.probabilities["lastf"] == pytest.approx((1 + 3 * prior["lastf"]) / 4, abs=0.01)
    same = learn([seen("lastf", "a"), seen("lastf", "a"), seen("lastf", "a")], prior)
    assert same.people == 1  # one person three times is one observation
    three = learn([seen("lastf", p) for p in "abc"], prior)
    assert three.top == "lastf" and three.probabilities["lastf"] > 0.95
    mixed = learn([seen("flast", "a", 18), seen("flast", "b", 18), seen("first", "c"),
                   seen("first", "d", source="third_party")], prior)  # fmt: skip
    assert mixed.probabilities["first"] == pytest.approx(1.6 / 2.6, abs=0.02)


def test_a_newer_pattern_replaces_the_old_one():
    old = [seen("flast", f"old{i}", 14) for i in range(6)]
    new = [seen("first.last", f"new{i}") for i in range(3)]
    learned = learn(old + new, priors())
    assert learned.replaced == "flast" and learned.top == "first.last"
    assert learned.probabilities["first.last"] > learned.probabilities["flast"]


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
    big = {"company_size": "10,001+"}
    result = finder(server).find(
        PersonQuery(full_name="Jane Doe", domain="fixture.example.org", extra=big)
    )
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
            PersonQuery(full_name="Tom Reed", email="reedt@people.example.org"),
            PersonQuery(full_name="Ida Wood", email="woodi@people.example.org"),
            PersonQuery(full_name="Ann Lee", domain="people.example.org"),
        ]
    )
    assert results[3].candidates[0]["email"] == "leea@people.example.org"


def test_catch_all_domain_returns_best_guess_never_valid(server):
    result = finder(server).find(PersonQuery(full_name="Mary Major", domain="catchall.example.org"))
    # Spec CA-2/CA-3: a prior-only guess scores low, so it is risky, never valid.
    assert (result.status, result.sub_status) == ("risky", "catch_all_low_confidence")
    assert result.email == "mmajor@catchall.example.org"
    assert "employment_unconfirmed" in result.reasons
    assert result.confidence == 17 and result.is_catch_all and not result.billable
    assert result.candidates_tried == 1


def test_one_session_asks_the_test_address_and_the_first_candidate(server):
    before = server.sessions
    finder(server).find(PersonQuery(full_name="Mary Major", domain="catchall.example.org"))
    assert server.sessions - before == 1
    before = server.sessions
    found = finder(server).find(PersonQuery(full_name="Jane Doe", domain="people.example.org"))
    assert found.status == "valid" and server.sessions - before == 1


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
    assert result.confidence == 80  # 40 + 30 published by name + 10 seen there lately
    assert result.evidence[0]["source_url"] == "https://catchall.example.org/team"
    evidence = web.collect("catchall.example.org")
    assert evidence.emails == {"m.major@catchall.example.org", "info@catchall.example.org"}


@pytest.mark.parametrize(
    ("query", "status"),
    [
        (PersonQuery(company="Acme", domain="fixture.example.org"), "person_required"),
        (PersonQuery(full_name="محمد علي", domain="fixture.example.org"), "latin_name_required"),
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


def site(pages):
    """A fetcher that serves these paths of https://<domain>/ and 404s the rest."""

    def fetch(url):
        page = pages.get(url)
        return page if isinstance(page, tuple) else (200, url, page) if page else (404, url, "")

    return WebCollector(fetch=fetch)


HOME = "https://people.example.org/"


def test_hidden_addresses_are_ignored_and_pages_are_remembered():
    page = """<title>People</title><!-- trap1@people.example.org -->
      <script>var a = "trap2@people.example.org"</script>
      <p style="display:none">trap3@people.example.org
      <a href="mailto:trap4@people.example.org">x</a></p>
      <div hidden><p>trap5@people.example.org</div>
      <span class="sr-only">trap6@people.example.org</span>
      <p>Write to office@people.example.org<br>or <a href="/press">press</a>"""
    press = '<a href="mailto:j.doe@people.example.org?subject=hi"><b>Jane</b> Doe</a>'
    evidence = site({HOME: page, HOME + "press": press}).collect("people.example.org")
    assert evidence.emails == {"office@people.example.org", "j.doe@people.example.org"}
    jane = next(s for s in evidence.sightings if s.label)
    assert (jane.label, jane.source_type, jane.url) == ("Jane Doe", "press", HOME + "press")


def test_website_that_moved_to_another_mail_domain(server):
    from oikko_email.verification.smtp_fixture import fixture_lookup, fixture_routes

    def lookup(domain):
        if domain == "new-brand.test":
            people = fixture_lookup("people.example.org")
            return replace(people, routes=fixture_routes("people.example.org"))
        return fixture_lookup(domain)

    verifier = fixture_verifier(server)
    verifier.routing = lookup
    moved = (200, "https://www.new-brand.test/", "Write to office@new-brand.test")
    web = site({"https://old-brand.test/": moved})
    result = Finder(verifier, web=web).find(
        PersonQuery(full_name="John Doe", domain="old-brand.test")
    )
    assert result.mail_domain == "new-brand.test"
    assert any("forwards to new-brand.test" in step.detail for step in result.steps)
    profile = (200, "https://www.facebook.com/people", "People Inc")
    evidence = site({"https://old-brand.test/": profile}).collect("old-brand.test")
    assert evidence.redirect_domain is None


def test_people_who_share_a_name(server):
    jane = {"full_name": "Jane Doe", "domain": "fixture.example.org"}
    buyer, seller = {"title": "Buyer"}, {"title": "Account Manager"}
    results = finder(server).find_many([PersonQuery(**jane, extra=e) for e in (buyer, seller)])
    assert [r.sub_status for r in results] == ["ambiguous_person"] * 2
    assert results[0].email is None and results[0].candidates == []
    # The same row twice is one person, as is one profile with two titles.
    again = finder(server).find_many([PersonQuery(**jane, extra=buyer)] * 2)
    assert [r.status for r in again] == ["valid", "valid"]
    profile = {"linkedin_url": "https://linkedin.com/in/jane"}
    same = [PersonQuery(**jane, extra={**e, **profile}) for e in (buyer, seller)]
    assert [r.status for r in finder(server).find_many(same)] == ["valid", "valid"]
    # An address published next to the name settles it.
    page = '<a href="mailto:jane.doe@fixture.example.org">Jane Doe</a>'
    web = site({"https://fixture.example.org/": page})
    queries = [PersonQuery(**jane, extra=e) for e in (buyer, seller)]
    assert [r.status for r in finder(server, web=web).find_many(queries)] == ["valid", "valid"]


@pytest.mark.parametrize(
    ("title", "found"),
    [("Truck Driver", False), ("Cashier", False), ("Driver Manager", True),
     ("Owner / Driver", True), ("Server Engineer", True), ("Delivery Driver", False),
     ("CEO", True), ("", True)],
)  # fmt: skip
def test_jobs_without_a_mailbox(server, title, found):
    query = PersonQuery(full_name="Jane Doe", domain="fixture.example.org", extra={"title": title})
    before = server.sessions
    result = finder(server).find(query)
    assert (result.status == "valid") is found
    if not found:
        assert result.sub_status == "no_work_email_likely"
        assert server.sessions - before <= 1  # the domain was checked, no person was


def test_benchmark_people_do_not_get_worse():
    report = run_finder_benchmark(Path(__file__).parent / "fixtures" / "finder_people.csv")
    assert report["wrong_person"] == []
    # Up to 6 candidates where the server rejects the first 5 clearly: 47 -> 49 found, 154 -> 161.
    assert report["found"] >= 49 and report["probes"] <= 165


@pytest.mark.parametrize(
    ("first", "last", "full", "expected"),
    [
        ("David", "Jolicoeur, Cpmr, Csp", "", ("david", "jolicoeur")),
        ("Arthur", "Eddy, Asla, Leed Ap", "", ("arthur", "eddy")),
        ("Scott", "Blackman, Cpp, Atd, Cmco", "", ("scott", "blackman")),
        ("John", "E. Markelwith", "", ("john", "markelwith")),
        ("", "", "John E. Markelwith", ("john", "markelwith")),
        ("", "", "Ken J. Boegeman, Csp, Asm, Cda", ("ken", "boegeman")),
        ("", "", "Maria e Silva", ("maria", "esilva")),
    ],
)
def test_credentials_and_initials_are_not_part_of_the_last_name(first, last, full, expected):
    name = parse_name(full or None, first or None, last or None)
    assert (name.first, name.last) == expected
