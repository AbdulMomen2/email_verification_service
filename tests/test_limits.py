from uuid import UUID

import pytest
from test_list_queue import clean, drain, emails, upload  # noqa: F401 (autouse fixture)
from test_services_api import ALPHA, anyio_backend, client, services, store  # noqa: F401

from oikko_email import settings
from oikko_email.pipeline.queue import TaskQueue
from oikko_email.pipeline.runner import _prepare_next
from oikko_email.pipeline.store import ListRefused, ListStore
from oikko_email.saas.credit_store import CreditStore
from oikko_email.saas.limits_store import LimitReached, LimitStore
from oikko_email.saas.suppression_store import SuppressionStore


@pytest.fixture(autouse=True)
def small_sample(store, monkeypatch):  # noqa: F811
    real = settings.get
    monkeypatch.setattr(
        settings, "get", lambda k, d=None: 20 if k == "abuse.min_rows_before_check" else real(k, d)
    )
    with store.connect() as connection:
        connection.execute("TRUNCATE workspace_limits, workspace_leads")


def status(store, job_id) -> tuple:  # noqa: F811
    job = ListStore(store).get_job("svc-a", job_id)
    return job["status"], job["pause_reason"]


def test_leads_per_day(store, services):  # noqa: F811
    limits = LimitStore(store, "svc-a")
    limits.set(daily_leads=50)
    upload(store, "svc-a", emails(40))
    with pytest.raises(LimitReached, match="50 leads a day and has 10 left"):
        upload(store, "svc-a", emails(11, "b"))
    upload(store, "svc-a", emails(10, "c"))  # the refused list was not counted
    assert limits.show() == {"daily_leads": 50, "active_lists": 20, "leads_today": 50}
    with pytest.raises(LimitReached):
        services.lookups().verify("svc-a", "a@fixture.example.org")
    services.lookups().verify("svc-b", "a@fixture.example.org")
    with store.connect() as connection:
        connection.execute("UPDATE workspace_leads SET day = day - 1 WHERE tenant = 'svc-a'")
    services.lookups().verify("svc-a", "a@fixture.example.org")


def test_unfinished_lists(store, services):  # noqa: F811
    LimitStore(store, "svc-a").set(active_lists=2)
    first, _ = upload(store, "svc-a", emails(1)), upload(store, "svc-a", emails(1, "b"))
    with pytest.raises(LimitReached, match="2 lists are unfinished"):
        upload(store, "svc-a", emails(1, "c"))
    ListStore(store).cancel("svc-a", first)
    upload(store, "svc-a", emails(1, "c"))
    assert LimitStore(store, "svc-a").show()["leads_today"] == 3


def test_a_list_of_dead_addresses_is_stopped(store, services):  # noqa: F811
    job_id = upload(store, "svc-a", emails(200))
    other = upload(store, "svc-b", emails(5, "other"))
    drain(store, services)
    assert status(store, job_id) == ("paused", "invalid")
    asked = len(services.fixture.rcpts)
    assert asked < 60
    assert ListStore(store).get_job("svc-b", other)["status"] == "completed"
    LimitStore(store, "svc-a").set(active_lists=1)
    upload(store, "svc-a", emails(1, "next"))  # a stopped list is not in the way
    CreditStore(store, "svc-a").grant(100)  # money does not start it again
    with pytest.raises(ListRefused, match="do not exist"):
        ListStore(store).resume("svc-a", job_id)
    drain(store, services)
    assert len(services.fixture.rcpts) <= asked + 2
    assert LimitStore(store, "svc-a").release() == 1
    drain(store, services)
    assert status(store, job_id) == ("completed", None)


def test_bad_rows_that_cost_nothing_do_not_stop_a_list(store, services):  # noqa: F811
    rows = "".join(f"broken-{n}\nx{n}@nomx.example.org\n" for n in range(40))
    good = "known@fixture.example.org\n"
    job_id = upload(store, "svc-a", f"email\n{good}{rows}")
    drain(store, services)
    assert status(store, job_id) == ("completed", None)


def test_replaced_addresses_count_as_dead(store, services):  # noqa: F811
    rows = "".join(f"Jane Doe,old{n}@fixture.example.org\n" for n in range(30))
    job_id = upload(store, "svc-a", "Full Name,Email\n" + rows, "find_missing")
    drain(store, services)
    assert status(store, job_id) == ("paused", "invalid")


def test_a_list_of_people_who_opted_out_is_stopped_before_any_check(store, services):  # noqa: F811
    gone = [f"u{n}@fixture.example.org" for n in range(3)]
    suppression = SuppressionStore(store)
    suppression.add(gone, "opt_out")
    try:
        job_id = upload(store, "svc-a", emails(40))
        _prepare_next(TaskQueue(store), services)
        assert status(store, job_id) == ("paused", "opted_out")
        assert not services.fixture.sessions
        assert LimitStore(store, "svc-a").release() == 1
        with store.connect() as connection:
            connection.execute("UPDATE list_jobs SET lease_until = NULL")
        assert _prepare_next(TaskQueue(store), services)
        assert ListStore(store).get_job("svc-a", job_id)["counts"]["do_not_mail"] == 3
    finally:
        for address in gone:
            suppression.remove(address)


@pytest.mark.anyio
async def test_limits_over_the_api(client, store, services):  # noqa: F811
    LimitStore(store, "svc-alpha").set(daily_leads=30)

    async def start(content):
        imported = await client.post("/api/v1/imports", content=content.encode(), headers=ALPHA)
        body = {"import_id": imported.json()["import_id"]}
        return await client.post("/api/v1/list-jobs", json=body, headers=ALPHA)

    refused = await start(emails(31))
    assert refused.status_code == 429 and "30 leads a day" in refused.json()["detail"]
    job = (await start(emails(30))).json()
    drain(store, services)
    again = await client.post(f"/api/v1/list-jobs/{job['id']}/resume", headers=ALPHA)
    assert again.status_code == 409 and "do not exist" in again.json()["detail"]
    one = await client.post("/api/v1/verify", json={"email": "a@b.example"}, headers=ALPHA)
    assert one.status_code == 429
    shown = await client.get("/api/v1/limits", headers=ALPHA)
    assert shown.json() == {"daily_leads": 30, "active_lists": 20, "leads_today": 30}
    assert UUID(job["id"])


def test_known_living_addresses_count_in_favour_of_a_list(store, services):  # noqa: F811
    from oikko_email.saas.limits_store import _dead

    alive = {"mode": "verify", "sub_status": "smtp_accepted", "smtp_code": 250}
    dead = {"mode": "verify", "sub_status": "mailbox_not_found", "smtp_code": 550}
    assert _dead({**alive, "from_cache": True}) is False
    assert _dead({**dead, "from_cache": True}) is True
    assert _dead({"mode": "verify", "sub_status": "catch_all_low_confidence",
                  "is_catch_all": True}) is False  # fmt: skip
    assert _dead({"mode": "find", "replaces": {"sub_status": "mailbox_not_found"}}) is True
    assert _dead({"mode": "verify", "sub_status": "no_mail_host"}) is None
