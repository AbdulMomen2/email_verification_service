import threading
from uuid import UUID

import pytest
from test_list_queue import clean, drain, emails, upload  # noqa: F401 (autouse fixture)
from test_services_api import (  # noqa: F401 (fixtures)
    ALPHA,
    BETA,
    anyio_backend,
    client,
    services,
    store,
)

from oikko_email import settings
from oikko_email.pipeline.queue import Outcome, TaskQueue
from oikko_email.pipeline.runner import _prepare_next
from oikko_email.pipeline.store import ListStore
from oikko_email.saas.credit_store import CreditStore, NoCredits


def left(store, tenant="svc-a") -> int:  # noqa: F811
    return CreditStore(store, tenant).balance()["balance"]


def run(store, services, text, job_type="find_missing", tenant="svc-a"):  # noqa: F811
    job_id = upload(store, tenant, text, job_type)
    drain(store, services)
    lists = ListStore(store)
    return lists.get_job(tenant, job_id), lists.rows(tenant, job_id)


@pytest.mark.parametrize(
    ("row", "status", "cost"),
    [
        ("Known Person,known@fixture.example.org,", "valid", 1),
        ("Jane Doe,,fixture.example.org", "valid", 1),  # finder and verifier: still one
        ("Jane Doe,wrong@fixture.example.org,", "valid", 1),  # replaced by the right one
        (",missing@fixture.example.org,", "invalid", 0),
        ("Zed Quux,,fixture.example.org", "not_found", 0),
        (",x@catchall.example.org,", "risky", 0),
        (",blocked@fixture.example.org,", "unknown", 0),
        (",not-an-email,", "invalid", 0),
    ],
)
def test_only_a_verified_email_costs_a_credit(store, services, row, status, cost):  # noqa: F811
    header = "Full Name,Email,Company Domain\n"
    _, rows = run(store, services, header + row + "\n,other@nomx.example.org,\n")
    assert rows[0]["status"] == status
    assert rows[0]["result"]["billable"] is bool(cost)
    assert left(store) == 100 - cost


def test_repeats_are_free_for_the_same_workspace_only(store, services):  # noqa: F811
    text = "email\nknown@fixture.example.org\nKnown@fixture.example.org\n"
    _, rows = run(store, services, text)
    assert [row["result"]["billable"] for row in rows] == [True, False]
    run(store, services, text)
    services.lookups().verify("svc-a", "known@fixture.example.org", 0)
    assert left(store) == 99
    run(store, services, text, tenant="svc-b")
    assert left(store, "svc-b") == 99
    with store.connect() as connection:
        connection.execute("UPDATE credit_emails SET charged_at = now() - interval '31 days'")
    run(store, services, text)
    assert left(store) == 98


def test_invalid_email_is_replaced_and_the_old_one_stays_visible(store, services):  # noqa: F811
    text = (
        "Full Name,Email,Company Domain\n"
        "Jane Doe,jane@dead.example.org,fixture.example.org\n"
        "John Doe,john.d@people.example.org,\n"
        "Zed Quux,zed@fixture.example.org,\n"
    )
    _, rows = run(store, services, text)
    jane, john, zed = (row["result"] for row in rows)
    assert jane["email"] == "jane.doe@fixture.example.org"
    assert jane["replaces"] == {"email": "jane@dead.example.org", "sub_status": "no_mail_host"}
    assert john["email"] == "jdoe@people.example.org"  # the company came from the old email
    # Nobody better was found: the answer is about the email in the file.
    assert (zed["status"], zed["sub_status"]) == ("invalid", "mailbox_not_found")
    assert "replaces" not in zed


def test_list_pauses_at_zero_and_goes_on_after_a_top_up(store, services):  # noqa: F811
    credits = CreditStore(store, "svc-a")
    credits.grant(-98)
    people = "known@fixture.example.org,jane.doe@fixture.example.org,owner@m365.example.org"
    text = "email\n" + people.replace(",", "\n") + "\n" + emails(40).partition("\n")[2]
    job, rows = run(store, services, text)
    assert (job["status"], job["pause_reason"]) == ("paused", "credits")
    assert left(store) == 0 and job["counts"]["valid"] == 2
    done = job["processed"]
    assert done == len(rows) < 43  # nothing was checked without a credit to pay for it
    asked = len(services.fixture.rcpts)
    drain(store, services)
    assert len(services.fixture.rcpts) == asked
    assert ListStore(store).resume("svc-a", UUID(job["id"])) == "running"  # tried too early
    drain(store, services)
    assert ListStore(store).get_job("svc-a", UUID(job["id"]))["status"] == "paused"

    credits.grant(10, "Thank you")
    drain(store, services)
    job = ListStore(store).get_job("svc-a", UUID(job["id"]))
    assert (job["status"], job["processed"]) == ("completed", 43)
    assert job["counts"]["valid"] == 3 and left(store) == 9


def test_saved_answers_also_need_credits(store, services):  # noqa: F811
    people = ["known@fixture.example.org", "jane.doe@fixture.example.org", "owner@m365.example.org"]
    text = "email\n" + "\n".join(people) + "\n"
    run(store, services, text)
    with store.connect() as connection:
        connection.execute("TRUNCATE credit_emails")
    CreditStore(store, "svc-a").grant(-96)
    job, rows = run(store, services, text)  # every answer is already known
    assert job["status"] == "paused" and left(store) == 0 and len(rows) == 1


def test_crash_and_lost_lease_never_charge_twice(store, services):  # noqa: F811
    queue = TaskQueue(store)
    upload(store, "svc-a", "email\nknown@fixture.example.org\njane.doe@fixture.example.org\n")
    _prepare_next(queue, services)
    dead = queue.claim(10)
    assert CreditStore(store, "svc-a").balance()["held"] == 2
    with store.connect() as connection:
        connection.execute("UPDATE row_tasks SET due_at = now()")
        connection.execute("UPDATE list_jobs SET ready_at = now()")
    drain(store, services)
    late = {"status": "valid", "final": True, "normalized": "someone@else.example"}
    queue.complete(dead, [Outcome(task, "valid", dict(late)) for task in dead.tasks])
    assert left(store) == 98 and CreditStore(store, "svc-a").balance()["held"] == 0


def test_many_workers_cannot_overspend(store, services):  # noqa: F811
    queue = TaskQueue(store)
    CreditStore(store, "svc-a").grant(-63)  # 37 left
    for part in range(4):
        upload(store, "svc-a", emails(30, f"p{part}-"))
    while _prepare_next(queue, services):
        pass

    def work():
        while (batch := queue.claim(7)) is not None:
            queue.complete(
                batch,
                [
                    Outcome(t, "valid", {"status": "valid", "final": True, "mode": "verify",
                                         "normalized": t.fields["email"]})
                    for t in batch.tasks
                ],
            )  # fmt: skip

    workers = [threading.Thread(target=work) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    with store.connect() as connection:
        connection.execute("UPDATE list_jobs SET ready_at = now() WHERE ready_at IS NOT NULL")
    work()
    assert left(store) == 0
    with store.connect() as connection:
        paid = connection.execute(
            "SELECT count(*) AS n FROM list_job_rows WHERE status = 'valid'"
        ).fetchone()["n"]
        ledger = connection.execute("SELECT sum(amount) AS n FROM credit_ledger").fetchone()["n"]
    assert paid == 37 and ledger == 0


def test_enforcement_can_be_switched_off(store, services, monkeypatch):  # noqa: F811
    real = settings.get
    monkeypatch.setattr(
        settings, "get", lambda k, d=None: False if k == "credits.enforce" else real(k, d)
    )
    CreditStore(store, "svc-a").grant(-100)
    job, _ = run(store, services, "email\nknown@fixture.example.org\n")
    assert job["status"] == "completed" and left(store) == 0


@pytest.mark.anyio
async def test_lookups_over_the_api(client, store, services):  # noqa: F811
    async def verify(email, headers=ALPHA):
        return await client.post("/api/v1/verify", json={"email": email}, headers=headers)

    async def credits(headers=ALPHA):
        body = (await client.get("/api/v1/credits", headers=headers)).json()
        return {key: body[key] for key in ("balance", "held", "available")}

    assert (await credits())["available"] == 100
    await verify("missing@fixture.example.org")
    assert (await verify("known@fixture.example.org")).json()["result"]["billable"]
    assert not (await verify("known@fixture.example.org")).json()["result"]["billable"]
    assert await credits() == {"balance": 99, "held": 0, "available": 99}

    # An unfinished lookup keeps its credit aside until the answer is final.
    pending = (await verify("later@fixture.example.org")).json()["result"]
    assert not pending["final"] and (await credits())["available"] == 98
    with store.connect() as connection:
        connection.execute("UPDATE lookup_requests SET retry_at = now() WHERE status = 'pending'")
    assert services.lookups().run_due()
    assert await credits() == {"balance": 98, "held": 0, "available": 98}

    CreditStore(store, "svc-alpha").grant(-97)
    many = {"emails": ["a@fixture.example.org", "b@fixture.example.org"]}
    refused = await client.post("/api/v1/verify", json=many, headers=ALPHA)
    assert refused.status_code == 402 and "up to 2 credits" in refused.json()["detail"]
    CreditStore(store, "svc-alpha").grant(-1)
    for path, body in (
        ("verify", {"email": "a@fixture.example.org"}),
        ("find", {"person": {"full_name": "Jane Doe", "domain": "fixture.example.org"}}),
    ):
        refused = await client.post(f"/api/v1/{path}", json=body, headers=ALPHA)
        assert refused.status_code == 402 and "no credits left" in refused.json()["detail"]
    with pytest.raises(NoCredits):
        services.lookups().verify("svc-alpha", "a@fixture.example.org")
    assert (await credits(BETA))["available"] == 100


@pytest.mark.anyio
async def test_one_button_job_and_history(client, store, services):  # noqa: F811
    async def start(content: str, **body):
        imported = await client.post("/api/v1/imports", content=content.encode(), headers=ALPHA)
        body = {"import_id": imported.json()["import_id"], **body}
        return await client.post("/api/v1/list-jobs", json=body, headers=ALPHA)

    # Emails only, names only, or both: the same job, with nothing to choose.
    assert (await start("email\nknown@fixture.example.org\n")).status_code == 201
    names = "Full Name,Company Domain\nJane Doe,fixture.example.org\n"
    assert (await start(names)).json()["job_type"] == "find_missing"
    assert (await start("City\nAustin\nBoise\n")).status_code == 422
    fake = "Full Name,Company Domain,Email\nJohn Doe,people.example.org,known@fixture.example.org\n"
    ignoring = (await start(fake, ignore_emails=True, name="Fresh")).json()
    drain(store, services)
    rows = await client.get(f"/api/v1/list-jobs/{ignoring['id']}/rows", headers=ALPHA)
    assert rows.json()["rows"][0]["result"]["email"] == "jdoe@people.example.org"

    CreditStore(store, "svc-alpha").grant(50, "Welcome offer")
    history = (await client.get("/api/v1/credits/history", headers=ALPHA)).json()
    assert history["total"] == 5
    lines = [(e["kind"], e["amount"], e["name"]) for e in history["entries"]]
    assert lines[0] == ("grant", 50, "Welcome offer") and lines[-1] == ("signup", 100, "")
    assert ("list", -1, "Fresh") in lines
    CreditStore(store, "svc-alpha").grant(-147)
    assert (await start(names)).status_code == 402
    resumed = await client.post(f"/api/v1/list-jobs/{ignoring['id']}/resume", headers=ALPHA)
    assert resumed.status_code == 402
    job = await client.get(f"/api/v1/list-jobs/{ignoring['id']}", headers=ALPHA)
    assert job.json()["credits"] == 1
    assert (await client.get("/api/v1/credits/history", headers=BETA)).json()["total"] == 1


def test_a_dead_worker_does_not_block_the_last_credits(store, services):  # noqa: F811
    queue, credits = TaskQueue(store), CreditStore(store, "svc-a")
    credits.grant(-98)
    people = "email\nknown@fixture.example.org\njane.doe@fixture.example.org\n"
    job_id = upload(store, "svc-a", people)
    _prepare_next(queue, services)
    assert len(queue.claim(10).tasks) == 2
    with pytest.raises(ValueError, match="only 0 credits"):
        credits.grant(-1)  # running work keeps what it was promised
    with store.connect() as connection:
        connection.execute("UPDATE row_tasks SET due_at = now()")
        connection.execute("UPDATE list_jobs SET ready_at = now()")
    drain(store, services)
    assert ListStore(store).get_job("svc-a", job_id)["status"] == "completed"
    assert left(store) == 0
