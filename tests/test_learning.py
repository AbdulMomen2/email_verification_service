from datetime import UTC, datetime, timedelta

import pytest
from test_list_queue import clean, drain, upload  # noqa: F401 (autouse fixture)
from test_services_api import ALPHA, BETA, anyio_backend, client, services, store  # noqa: F401

from oikko_email import settings
from oikko_email.saas import learning_store as learning
from oikko_email.saas.learning_store import OutcomeStore, ProviderDays, read_report, report
from oikko_email.saas.suppression_store import SuppressionStore
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.smtp_probe import DomainProbe, RcptReply

KNOWN, JANE = "known@fixture.example.org", "jane.doe@fixture.example.org"
REPORT = f"""Email,Event,Enhanced Code,Timestamp
{KNOWN},delivered,,
{JANE},delivered,,
{JANE},bounce,5.1.1,
x@catchall.example.org,open,,
policy@fixture.example.org,bounce,5.7.1,
stranger@else.example,delivered,,
leaver@fixture.example.org,unsubscribe,,
"""


@pytest.fixture(autouse=True)
def fresh(store):  # noqa: F811
    def clear():
        with store.connect() as connection:
            connection.execute(
                "TRUNCATE answers_given, send_outcomes, provider_days, verifier_results,"
                " verifier_bounces, verifier_domains, email_evidence, app_suppressions"
            )

    clear()
    yield
    clear()  # bounces and blocked people must not follow other tests


def check(store, services, tenant="svc-a"):  # noqa: F811
    upload(store, tenant, f"email\n{KNOWN}\n{JANE}\nx@catchall.example.org\n")
    drain(store, services)


def test_report_is_matched_to_what_we_said(store, services):  # noqa: F811
    check(store, services)
    done = OutcomeStore(store, "svc-a").add(read_report(REPORT.encode()))
    assert done == {"addresses": 5, "matched": 3, "bounced": 1, "blocked": 1, "other_events": 1}
    rates = {row["name"]: row for row in OutcomeStore(store, "svc-a").summary()}
    assert (rates["valid"]["sent"], rates["valid"]["bounced"]) == (2, 1)
    assert rates["valid"]["bounce_rate"] == 0.5 and rates["valid"]["at_most"] > 0.9
    assert (rates["risky"]["sent"], rates["risky"]["bounced"]) == (1, 0)
    assert OutcomeStore(store, "svc-b").summary() == []

    # What it changes for this workspace, and only for it.
    assert services.verifier("svc-a").verify_one(JANE).status == "invalid"
    assert services.verifier("svc-b").verify_one(JANE).status == "valid"
    assert services.verifier("svc-a").verify_one("leaver@fixture.example.org").status == (
        "do_not_mail"
    )
    # The same file again changes nothing; a bounce stays a bounce.
    OutcomeStore(store, "svc-a").add(read_report(REPORT.encode()))
    OutcomeStore(store, "svc-a").add(read_report(f"email,event\n{JANE},delivered\n".encode()))
    assert {r["name"]: r["bounced"] for r in OutcomeStore(store, "svc-a").summary()}["valid"] == 1


def test_only_answers_given_before_the_message_count(store, services):  # noqa: F811
    check(store, services)
    old = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    text = f"email,event,timestamp\n{KNOWN},delivered,{old}\n"
    assert OutcomeStore(store, "svc-a").add(read_report(text.encode()))["matched"] == 0


def test_files_of_bounces_alone_give_no_rate(store, services):  # noqa: F811
    check(store, services)
    events = read_report(f"Address\n{KNOWN}\n".encode(), all_bounced=True)
    assert OutcomeStore(store, "svc-a").add(events)["bounced"] == 1
    assert OutcomeStore(store, "svc-a").summary() == []
    assert services.verifier("svc-a").verify_one(KNOWN).status == "invalid"


def test_no_address_is_stored_and_opt_outs_erase(store, services):  # noqa: F811
    check(store, services)
    OutcomeStore(store, "svc-a").add(read_report(REPORT.encode()))
    with store.connect() as connection:
        for table in ("answers_given", "send_outcomes"):
            rows = connection.execute(f"SELECT t::text AS line FROM {table} t").fetchall()
            assert rows and not any("@" in row["line"] for row in rows)
    count = "SELECT (SELECT count(*) FROM answers_given) + (SELECT count(*) FROM send_outcomes) n"
    try:
        with store.connect() as connection:
            before = connection.execute(count).fetchone()["n"]
        SuppressionStore(store).add([KNOWN], "data_request")
        with store.connect() as connection:
            assert connection.execute(count).fetchone()["n"] == before - 2
    finally:
        SuppressionStore(store).remove(KNOWN)


def outcomes(store, count, bounced, tenant="svc-a", score=30):  # noqa: F811
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO send_outcomes (tenant, key, result, complete, occurred_at, status,"
            " score, provider) SELECT %s, sha256(convert_to(%s || n, 'UTF8')),"
            " CASE WHEN n <= %s THEN 'bounced' ELSE 'delivered' END, true, now(), 'risky', %s,"
            " 'google' FROM generate_series(1, %s) AS n",
            (tenant, tenant, bounced, score, count),
        )


def test_scores_stay_estimates_until_enough_real_sends(store, services):  # noqa: F811
    address = "x@catchall.example.org"
    first = services.verifier("svc-a").verify_one(address)
    assert "score_is_an_estimate" in first.reasons
    outcomes(store, 1200, 120, "svc-a")
    assert learning.measured_scores(store) == {}  # one workspace alone is not enough
    outcomes(store, 500, 50, "svc-b")
    outcomes(store, 300, 30, "svc-c")
    assert learning.measured_scores(store) == {(0, 59): (90, 2000)}
    services._measured = None
    again = services.verifier("svc-b").verify_one("y@catchall.example.org")
    assert again.confidence == 90 and "measured_on:2000" in again.reasons
    assert again.status == first.status  # a better number is still not a confirmed mailbox


def probes(store, provider, count, accepted, day="today"):  # noqa: F811
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO provider_days (provider, day, sessions, random_asked, random_accepted)"
            " VALUES (%s, (now() AT TIME ZONE 'UTC')::date - %s, %s, %s, %s)",
            (provider, 0 if day == "today" else 5, count, count, accepted),
        )


def test_a_provider_that_starts_to_accept_everyone_is_not_believed(store, services):  # noqa: F811
    probes(store, "google", 400, 60, "before")
    probes(store, "microsoft365", 400, 60, "before")
    probes(store, "microsoft365", 50, 12)
    probes(store, "self_hosted", 400, 60, "before")
    probes(store, "self_hosted", 50, 50)
    assert ProviderDays(store).drifted() == []
    probes(store, "google", 40, 30)
    assert [drift.provider for drift in ProviderDays(store).drifted()] == ["google"]
    services.refresh_trust()
    assert "google" in services.untrusted_providers()


def test_published_addresses_show_false_rejections(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO provider_days (provider, day, published_asked) VALUES"
            " ('google', (now() AT TIME ZONE 'UTC')::date - 4, 200)"
        )
        connection.execute(
            "INSERT INTO email_evidence (address, url, domain, source_type, first_seen_at,"
            " last_seen_at) VALUES ('info@a.example', 'https://a.example', 'a.example', 'site',"
            " now(), now())"
        )
    no = RcptReply(550, "5.1.1 unknown", MailboxEvidence.NOT_FOUND)
    probe = DomainProbe("a.example", catch_all=False, control=no,
                        replies={"info@a.example": no, "other@a.example": no})  # fmt: skip
    for _ in range(30):
        ProviderDays(store).add("google", probe, 3)
    (drift,) = ProviderDays(store).drifted()
    assert "rejects published" in drift.detail
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM provider_days WHERE sessions > 0").fetchone()
    assert (row["sessions"], row["asked"], row["random_asked"], row["random_accepted"]) == (
        30, 90, 30, 0,
    )  # fmt: skip
    assert (row["published_asked"], row["published_rejected"]) == (30, 30)


def test_operator_report(store, services):  # noqa: F811
    check(store, services)
    check(store, services, "svc-b")  # answered from what the first client paid for
    OutcomeStore(store, "svc-a").add(read_report(REPORT.encode()))
    found = report(store)
    assert found["answers"] == 6 and found["unknown_rate"] == 0
    assert found["credits_earned"] == 4 and found["checks"] == 5
    assert found["checks_per_credit"] == 1.25 and found["reused_rate"] == pytest.approx(1 / 3)
    assert found["bounces_of_safe_to_send"][0]["sent"] == 2


@pytest.mark.anyio
async def test_outcomes_over_the_api(client, store, services, monkeypatch):  # noqa: F811
    check(store, services, "svc-alpha")
    sent = await client.post("/api/v1/outcomes", content=REPORT.encode(), headers=ALPHA)
    assert sent.json()["matched"] == 3
    events = [{"email": KNOWN, "event": "delivered"}]
    assert (await client.post("/api/v1/outcomes", json=events, headers=ALPHA)).status_code == 200
    shown = (await client.get("/api/v1/outcomes", headers=ALPHA)).json()["answers"]
    assert shown[0]["name"] == "valid"
    assert (await client.get("/api/v1/outcomes", headers=BETA)).json() == {"answers": []}
    for bad in (b"", b"email\na@b.example\n", b"email,event\na@b.example,exploded\n"):
        refused = await client.post("/api/v1/outcomes", content=bad, headers=ALPHA)
        assert refused.status_code == 422, bad
    assert settings.get("learning.min_outcomes") == 1000
