import json

import pytest
from test_stage2_stores import store  # noqa: F401 (fixture)

from oikko_email.proof.guard import Guard, LimitReached, RunStopped
from oikko_email.proof.runner import ProofServices, Run, read_people
from oikko_email.verification.smtp_fixture import fixture_routes, running_fixture
from oikko_email.verification.smtp_probe import ProbeIdentity, SmtpProber

PEOPLE = """Full Name,Title,Company,Domain,Email,Status
Jane Doe,CEO,Fixture Co,fixture.example.org,secret.guess@fixture.example.org,verified
John Doe,Owner,People Inc,people.example.org,wrong@people.example.org,verified
Mary Major,CEO,Catch Co,catchall.example.org,x@catchall.example.org,verified
Ann Lee,CEO,Busy Co,busy.example.org,y@busy.example.org,verified
"""


@pytest.fixture
def setup(store, tmp_path):  # noqa: F811
    with store.connect() as connection:
        connection.execute(
            "TRUNCATE verifier_domains, finder_observations, finder_domain_patterns,"
            " email_evidence, web_crawls, finder_segments"
        )
    source = tmp_path / "people.csv"
    source.write_text(PEOPLE)
    people = read_people(source)
    with running_fixture() as server:

        def build(domains=None, **options):
            domains = domains or {person.domain for person in people}
            services = ProofServices(store, domains, tmp_path, fixture=server, web=False, **options)
            return Run(services, people, tmp_path, workers=1)

        yield server, build, tmp_path


def prober(server):
    return SmtpProber(
        ProbeIdentity("[192.0.2.1]", "verify@example.com"), port=server.port, allow_private=True
    )


def test_email_and_status_columns_never_reach_the_finder(setup):
    server, build, folder = setup
    run = build()
    assert all(not person.email for person in run.people)
    assert "secret" not in repr(run.people) and "verified" not in repr(run.people)
    entries = run.find()
    assert {e["result"]["email"] for e in entries} >= {"jdoe@people.example.org"}
    assert not any("secret" in address for address in server.rcpts)
    assert server.data_attempts == 0


def test_limits_hold_and_survive_a_restart(setup):
    server, build, folder = setup
    run = build(per_domain=3)
    entries = {e["key"]: e for e in run.find()}
    assert "3 checks per company" in entries["0"]["skipped"]  # Jane's address is the 4th guess
    per_company = {}
    for address in server.rcpts:
        company = address.split("@")[1]
        per_company[company] = per_company.get(company, 0) + 1
    assert max(per_company.values()) <= 3
    before = len(server.rcpts)
    again = build(per_domain=3)
    assert again.find() == [] and len(server.rcpts) == before  # nobody is asked twice
    assert again.services.guard.used == run.services.guard.used
    again.find(retry=True)
    assert len(server.rcpts) == before


def test_unlisted_companies_are_never_contacted(setup):
    server, build, folder = setup
    run = build(domains={"people.example.org"})
    run.find()
    assert {address.split("@")[1] for address in server.rcpts} == {"people.example.org"}
    with pytest.raises(LimitReached):
        run.services.guard.probe_domain(
            "fixture.example.org", fixture_routes("fixture.example.org"), ["a@fixture.example.org"]
        )


def test_run_stops_when_too_many_servers_refuse(setup):
    server, build, folder = setup
    guard = Guard(
        prober(server), {"noptr.example.org", "fixture.example.org"}, folder / "r.jsonl",
        refusal_sample=2,
    )  # fmt: skip
    for domain in ("fixture.example.org", "noptr.example.org"):
        guard.probe_domain(domain, fixture_routes(domain), [f"a@{domain}"])
    assert "refused" in guard.stopped
    with pytest.raises(RunStopped):
        guard.probe_domain(
            "fixture.example.org", fixture_routes("fixture.example.org"), ["b@fixture.example.org"]
        )
    entries = [json.loads(line) for line in (folder / "r.jsonl").read_text().splitlines()]
    assert entries[1]["refused"] and entries[1]["replies"]["a@noptr.example.org"][0] == 550


def test_total_limit_and_listed_address_stop_the_run(setup):
    server, build, folder = setup
    run = build(total=2)
    run.find()
    assert "limit of 2" in run.services.guard.stopped and len(server.rcpts) <= 2
    (folder / "replies.jsonl").unlink()
    listed = build()
    listed.check_ip = lambda: "Listed on a blocklist"
    before = len(server.rcpts)
    assert listed.find(retry=True) == [] and len(server.rcpts) == before


def test_verifier_cases_have_known_truth(setup, store):  # noqa: F811
    server, build, folder = setup
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO email_evidence VALUES ('known@fixture.example.org', 'https://f/',"
            " 'fixture.example.org', 'company_site', '', now(), now())"
        )
    run = build()
    cases = run.cases(own=["owner@m365.example.org"])
    assert [c["truth"] for c in cases] == ["real", "real"] + ["fake"] * 4
    entries = {e["email"]: e for e in run.verify(cases)}
    assert entries["known@fixture.example.org"]["result"]["status"] == "valid"
    fakes = [e["result"]["status"] for e in entries.values() if e["truth"] == "fake"]
    assert "valid" not in fakes and "invalid" in fakes


def test_a_server_that_names_a_blocklist_stops_the_run(store, tmp_path):  # noqa: F811
    banner = b"554 5.7.1 Client host blocked using Spamhaus PBL"
    with running_fixture(banner=banner) as server:
        route = fixture_routes("fixture.example.org")
        domains = {"fixture.example.org"}
        guard = Guard(prober(server), domains, tmp_path / "a.jsonl")
        guard.probe_domain("fixture.example.org", route, [])
        assert "blocklist" in guard.stopped and guard.refused["fixture.example.org"]
        allowed = Guard(prober(server), domains, tmp_path / "b.jsonl", accept_listed=True)
        allowed.probe_domain("fixture.example.org", route, [])
        assert allowed.stopped is None


def test_one_crash_does_not_end_the_run(setup, monkeypatch):
    server, build, folder = setup
    run = build()
    real = run._find_one
    monkeypatch.setattr(run, "_find_one", lambda i: 1 / 0 if i == 1 else real(i))
    assert len(run.find()) == 3
    assert [e["key"] for e in build().find()] == ["1"]  # still to do


def test_more_workers_never_give_one_company_two_sessions_at_once(setup):
    server, build, folder = setup
    run = build()
    run.workers = 4
    assert len(run.find()) == 4
    assert max(run.services.pacer.peak.values()) == 1


def test_workers_are_capped(capsys):
    from oikko_email.cli import main

    with pytest.raises(SystemExit):
        main(["prove", "finder", "people.csv", "--folder", "out", "--workers", "33"])
    assert "--workers" in capsys.readouterr().err
