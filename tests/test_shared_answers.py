import json
import threading

import pytest
from test_list_queue import clean, drain, upload  # noqa: F401 (autouse fixture)
from test_services_api import ALPHA, anyio_backend, client, services, store  # noqa: F401

from oikko_email.pipeline.store import ListStore
from oikko_email.saas.credit_store import CreditStore
from oikko_email.saas.shared_answers import shareable
from oikko_email.saas.suppression_store import SuppressionStore
from oikko_email.saas.verifier_store import PostgresVerifierCache
from oikko_email.verification.pacing import Pacer, PacingSettings

KNOWN = "known@fixture.example.org"


@pytest.fixture(autouse=True)
def fresh(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute("TRUNCATE verifier_results, verifier_domains, verifier_bounces")


def verify(services, tenant, email, **options):  # noqa: F811
    return services.verifier(tenant).verify_one(email, **options)


def kept(store) -> list[dict]:  # noqa: F811
    with store.connect() as connection:
        rows = connection.execute("SELECT key, answer FROM shared_answers").fetchall()
    return [dict(row) for row in rows]


def test_a_second_client_gets_the_answer_without_asking_again(store, services):  # noqa: F811
    first = verify(services, "svc-a", KNOWN)
    again = verify(services, "svc-b", KNOWN.upper())
    assert services.fixture.rcpts.count(KNOWN) == 1
    assert (again.status, again.normalized) == (first.status, KNOWN)
    assert again.mail_domain == "fixture.example.org"
    assert again.verified_at == first.verified_at and again.email == KNOWN.upper()
    assert verify(services, "svc-b", "no@fixture.example.org").status == "invalid"
    assert verify(services, "svc-a", "no@fixture.example.org").sub_status == "mailbox_not_found"
    assert services.fixture.rcpts.count("no@fixture.example.org") == 1


def test_nothing_about_people_or_clients_is_kept(store, services):  # noqa: F811
    verify(services, "svc-a", KNOWN)
    (row,) = kept(store)
    text = json.dumps(row["answer"]).lower()
    for word in ("known", "fixture.example", "svc-a", "@", "reply", "bounce"):
        assert word not in text
    assert len(row["key"]) == 32


def test_a_private_bounce_is_not_passed_on(store, services):  # noqa: F811
    verify(services, "svc-a", KNOWN)
    PostgresVerifierCache(store, "svc-a").add_bounces([KNOWN])
    assert kept(store) == []  # doubtful now, so the next client gets a fresh answer
    assert verify(services, "svc-b", KNOWN).status == "valid"
    assert (
        verify(services, "svc-a", KNOWN).status
        == services.verifier("svc-a").verify_one(KNOWN, max_age_days=0).status
    )
    assert all(row["answer"]["status"] == "valid" for row in kept(store))
    assert not shareable({"status": "invalid", "sub_status": "mailbox_not_found", "smtp_code": 250})


def test_opt_out_erases_the_answer_even_while_it_is_being_asked(store, services):  # noqa: F811
    verify(services, "svc-a", KNOWN)
    SuppressionStore(store).add([KNOWN], "opt_out")
    try:
        assert kept(store) == []
        answer = {"status": "valid", "sub_status": "smtp_accepted", "smtp_code": 250,
                  "verified_at": "2026-12-17T00:00:00+00:00"}  # fmt: skip
        PostgresVerifierCache(store, "svc-b").put(KNOWN, answer, 60)
        assert kept(store) == []
    finally:
        SuppressionStore(store).remove(KNOWN)


def test_risky_unknown_and_accept_all_answers_are_not_shared(store, services):  # noqa: F811
    for email in ("x@catchall.example.org", "blocked@fixture.example.org",
                  "full@fixture.example.org", "bad", "x@nomx.example.org"):  # fmt: skip
        verify(services, "svc-a", email)
    assert kept(store) == []


def test_own_recheck_and_drifted_provider_ignore_old_answers(store, services):  # noqa: F811
    verify(services, "svc-a", KNOWN)
    assert not verify(services, "svc-b", KNOWN, max_age_days=0).from_cache
    assert services.fixture.rcpts.count(KNOWN) == 2
    services.untrusted_providers = lambda: {"self_hosted"}
    assert verify(services, "svc-c", KNOWN).status == "unknown"


def test_a_reused_answer_costs_the_same(store, services):  # noqa: F811
    for tenant in ("svc-a", "svc-b"):
        upload(store, tenant, f"email\n{KNOWN}\n")
        drain(store, services)
        assert CreditStore(store, tenant).balance()["balance"] == 99
    assert services.fixture.rcpts.count(KNOWN) == 1


def test_accept_all_company_is_asked_once(store, services):  # noqa: F811
    first = verify(services, "svc-a", "a@catchall.example.org")
    text = "email\n" + "".join(f"p{n}@catchall.example.org\n" for n in range(60))
    job_id = upload(store, "svc-b", text)
    drain(store, services)
    job = ListStore(store).get_job("svc-b", job_id)
    assert (job["status"], job["counts"]) == ("completed", {first.status.value: 60})
    assert services.fixture.sessions == 1
    row = ListStore(store).rows("svc-b", job_id)[0]["result"]
    assert row["is_catch_all"] and row["sub_status"] == first.sub_status
    verify(services, "svc-b", "p1@catchall.example.org", max_age_days=0)
    assert services.fixture.sessions == 2


def test_two_clients_waiting_for_one_address_share_the_check(store, services):  # noqa: F811
    real = Pacer(PacingSettings(), sleeper=lambda seconds: None)
    services.pacer = real
    start = threading.Barrier(4)

    def ask(tenant):
        start.wait()
        assert verify(services, tenant, KNOWN).status == "valid"

    threads = [threading.Thread(target=ask, args=(f"svc-{n}",)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert services.fixture.rcpts.count(KNOWN) == 1
