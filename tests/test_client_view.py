import csv
import io
import json
import threading
from uuid import uuid4

import pytest
from test_list_queue import clean, drain, emails, upload  # noqa: F401 (autouse fixture)
from test_services_api import ALPHA, BETA, anyio_backend, client, services, store  # noqa: F401

from oikko_email.jobs.webhooks import verify_signature
from oikko_email.pipeline.estimate import Estimator
from oikko_email.pipeline.queue import TaskQueue
from oikko_email.pipeline.runner import _prepare_next
from oikko_email.pipeline.store import ListStore
from oikko_email.saas import webhook_store
from oikko_email.saas.credit_store import CreditStore
from oikko_email.saas.suppression_store import SuppressionStore
from oikko_email.saas.webhook_store import WebhookError, WebhookStore, check_url, deliver_next

HOOK = "https://hooks.example.com/oikko"


@pytest.fixture(autouse=True)
def fresh(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute(
            "TRUNCATE queue_rate, api_requests, workspace_webhooks, list_events, verifier_results"
        )


# ----- before the button ---------------------------------------------------------


@pytest.mark.anyio
async def test_summary_before_the_button(client, store, services):  # noqa: F811
    services.lookups().verify("svc-alpha", "known@fixture.example.org")
    services.lookups().verify("svc-beta", "owner@m365.example.org")
    text = (
        "Full Name,Email,Company Domain\n"
        ",known@fixture.example.org,\n"  # known and paid for
        ",owner@m365.example.org,\n"  # another workspace asked; that is not told
        ",OWNER@m365.example.org,\n"
        "Jane Doe,,fixture.example.org\n"
        "Jane Doe,known@fixture.example.org,\n"  # could still be replaced
        ",broken,\n"
        ",gone@fixture.example.org,\n"
    )
    SuppressionStore(store).add(["gone@fixture.example.org"], "opt_out")
    try:
        imported = await client.post("/api/v1/imports", content=text.encode(), headers=ALPHA)
        path = f"/api/v1/imports/{imported.json()['import_id']}/summary"
        found = (await client.post(path, json={}, headers=ALPHA)).json()
        estimate = found.pop("estimate")
        assert found == {"leads": 7, "duplicates": 1, "unusable": 1, "blocked": 1, "known": 2,
                         "to_check": 2, "max_credits": 3}  # fmt: skip
        assert 0 < estimate["minutes_from"] <= estimate["minutes_to"]
        names = (await client.post(path, json={"job_type": "find"}, headers=ALPHA)).json()
        assert names["to_check"] == 2
        bad = {"mapping": {"company": 0}}
        assert (await client.post(path, json=bad, headers=ALPHA)).status_code == 422
        assert (await client.post(path, json={}, headers=BETA)).status_code == 404
    finally:
        SuppressionStore(store).remove("gone@fixture.example.org")


def test_estimate_follows_speed_and_turns(store, services):  # noqa: F811
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO queue_rate SELECT date_trunc('minute', now()) - make_interval(mins => n),"
            " 0, 100 FROM generate_series(1, 9) AS n"
        )
    queue = TaskQueue(store)
    small, large = upload(store, "svc-a", emails(100)), upload(store, "svc-b", emails(400, "b"))
    while _prepare_next(queue, services):
        pass

    def minutes(tenant, job_id):
        estimate = Estimator(store).for_list(tenant, job_id)
        return (estimate["minutes_from"] / 0.8 + estimate["minutes_to"] / 1.3) / 2

    # 100 rows a minute, shared equally until the small list is done.
    assert minutes("svc-a", small) == pytest.approx(2, rel=0.25)
    assert minutes("svc-b", large) == pytest.approx(5, rel=0.25)
    new = Estimator(store).for_new("svc-c", 50, 50)
    assert new["minutes_from"] < 2 < new["minutes_to"] + 1
    capped = Estimator(store, lambda: [{"daily_cap": 120, "used": 0}])
    assert capped.for_list("svc-b", large)["minutes_to"] > 24 * 60
    drain(store, services)
    assert Estimator(store).for_list("svc-a", small) is None


# ----- results ---------------------------------------------------------------------


@pytest.mark.anyio
async def test_results_say_what_to_do(client, store, services):  # noqa: F811
    text = "email\nknown@fixture.example.org\nx@catchall.example.org\nno@fixture.example.org\n"
    job_id = upload(store, "svc-alpha", text + "blocked@fixture.example.org\n")
    drain(store, services)
    path = f"/api/v1/list-jobs/{job_id}"
    job = (await client.get(path, headers=ALPHA)).json()
    assert job["groups"] == {"safe": 1, "risky": 1, "dont_send": 1, "unknown": 1}
    rows = (await client.get(f"{path}/rows", headers=ALPHA)).json()["rows"]
    assert [row["send"] for row in rows] == ["safe", "risky", "dont_send", "unknown"]
    exported = (await client.get(f"{path}/export", headers=ALPHA)).text
    table = list(csv.DictReader(io.StringIO(exported)))
    assert [row["oikko_send"] for row in table] == ["safe", "risky", "dont_send", "unknown"]
    assert [row["oikko_credits"] for row in table] == ["1", "0", "0", "0"]


# ----- webhook -----------------------------------------------------------------------


def test_finished_and_paused_lists_are_announced_once_and_signed(store, services):  # noqa: F811
    secret = bytes.fromhex(WebhookStore(store, "svc-a").set(HOOK))
    upload(store, "svc-b", emails(1))  # no webhook: nothing to say
    upload(store, "svc-a", "email\nknown@fixture.example.org\n")
    drain(store, services)
    CreditStore(store, "svc-a").grant(-99)
    upload(store, "svc-a", emails(3))
    drain(store, services)
    sent = []
    while deliver_next(store, lambda url, body, headers: sent.append((url, body, headers)) or 200):
        pass
    events = [json.loads(body) for _, body, _ in sent]
    assert [event["type"] for event in events] == ["list.completed", "list.paused"]
    assert events[0]["data"]["counts"] == {"valid": 1} and events[1]["data"]["reason"] == "credits"
    assert "@" not in json.dumps(events)
    for url, body, headers in sent:
        assert url == HOOK
        stamp, event_id = headers["X-Oikko-Event-Timestamp"], headers["X-Oikko-Event-Id"]
        assert verify_signature(secret, stamp, event_id, headers["X-Oikko-Event-Signature"], body)
    assert WebhookStore(store, "svc-a").show()["last_status"] == "delivered"


def test_failed_deliveries_are_repeated_then_dropped(store):  # noqa: F811
    hook = WebhookStore(store, "svc-a")
    hook.set(HOOK)
    hook.test()
    tries = 0
    while True:
        with store.connect() as connection:
            connection.execute("UPDATE list_events SET due_at = now()")
        if not deliver_next(store, lambda *_: 503):
            break
        tries += 1
    assert tries == 8 and hook.show()["last_status"] == "HTTP 503"
    hook.test()
    assert deliver_next(store, lambda *_: 410) and not deliver_next(store, lambda *_: 200)


@pytest.mark.parametrize(
    "url",
    ["http://a.example/x", "https://user:pass@a.example/", "https://a.example/#x", "ftp://a", "",
     "https://a.example\\@b.example/", "https://a.example:0/", "https://a.exa mple/"],
)  # fmt: skip
def test_bad_webhook_addresses(url):
    with pytest.raises(WebhookError):
        check_url(url)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1"])
def test_webhooks_never_reach_our_own_network(store, monkeypatch, address):  # noqa: F811
    answers = [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", (address, 443))]
    monkeypatch.setattr(webhook_store.socket, "getaddrinfo", lambda *a, **k: answers)
    monkeypatch.setattr(
        webhook_store.socket, "create_connection", lambda *a, **k: pytest.fail("connected")
    )
    hook = WebhookStore(store, "svc-a")
    hook.set(HOOK)
    hook.test()
    assert deliver_next(store)
    assert "not on the public internet" in hook.show()["last_status"]


@pytest.mark.anyio
async def test_webhook_settings(client, store, monkeypatch):  # noqa: F811
    public = [(2, 1, 6, "", ("93.184.216.34", 443))]
    monkeypatch.setattr(webhook_store.socket, "getaddrinfo", lambda *a, **k: public)
    bad = await client.put("/api/v1/webhook", json={"url": "http://a.example"}, headers=ALPHA)
    assert bad.status_code == 422
    saved = (await client.put("/api/v1/webhook", json={"url": HOOK}, headers=ALPHA)).json()
    assert len(saved["secret"]) == 64
    shown = (await client.get("/api/v1/webhook", headers=ALPHA)).json()
    assert shown == {"url": HOOK, "last_status": None, "last_at": None}
    assert (await client.get("/api/v1/webhook", headers=BETA)).json()["url"] is None
    with store.connect() as connection:
        connection.execute("DELETE FROM service_tasks WHERE name LIKE 'webhook:%'")
    assert (await client.post("/api/v1/webhook/test", headers=ALPHA)).status_code == 202
    assert (await client.post("/api/v1/webhook/test", headers=ALPHA)).status_code == 429
    assert (await client.delete("/api/v1/webhook", headers=ALPHA)).status_code == 204
    assert not deliver_next(store)


# ----- repeated requests -----------------------------------------------------------------


@pytest.mark.anyio
async def test_the_same_request_runs_once(client, store, services):  # noqa: F811
    imported = await client.post("/api/v1/imports", content=b"email\na@b.example\n", headers=ALPHA)
    body = {"import_id": imported.json()["import_id"]}
    key = {"Idempotency-Key": uuid4().hex}

    async def send(payload, headers):
        return await client.post("/api/v1/list-jobs", json=payload, headers=headers)

    first, again = await send(body, ALPHA | key), await send(body, ALPHA | key)
    assert (first.status_code, again.status_code) == (201, 201)
    assert first.json()["id"] == again.json()["id"]
    assert again.headers["idempotency-replayed"] == "true"
    assert len(ListStore(store).list_jobs("svc-alpha")) == 1
    other = await send({**body, "name": "Other"}, ALPHA | key)
    assert other.status_code == 409 and "another request" in other.json()["detail"]
    assert (await send(body, BETA | key)).status_code == 404  # keys belong to one caller
    assert (await send(body, ALPHA)).json()["id"] != first.json()["id"]

    # A refused request can be sent again with the same key.
    key = {"Idempotency-Key": uuid4().hex}
    CreditStore(store, "svc-alpha").grant(-100)
    one = {"email": "known@fixture.example.org"}
    assert (await client.post("/api/v1/verify", json=one, headers=ALPHA | key)).status_code == 402
    CreditStore(store, "svc-alpha").grant(5)
    for _ in range(2):
        answer = await client.post("/api/v1/verify", json=one, headers=ALPHA | key)
        assert answer.json()["result"]["billable"]
    assert services.usage().summary("svc-alpha")["totals"]["verifications"] == 1


def test_two_copies_at_the_same_moment(store):  # noqa: F811
    from oikko_email.saas.idempotency import _begin

    results, start = [], threading.Barrier(6)

    def begin():
        start.wait()
        results.append(_begin(store, b"caller", "key", b"digest"))

    threads = [threading.Thread(target=begin) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(None) == 1
    assert all(row["status"] is None for row in results if row)
