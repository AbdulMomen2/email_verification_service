import csv
import io

import pytest
from test_services_api import (  # noqa: F401 (fixtures)
    ALPHA,
    BETA,
    anyio_backend,
    client,
    drain,
    services,
    store,
)

from oikko_email import settings
from oikko_email.pipeline.maintenance import run_health
from oikko_email.saas.health_store import HealthStore, attention, changes, score
from oikko_email.verification.identity import Check, HealthReport


@pytest.fixture(autouse=True)
def clean(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute("TRUNCATE health_runs, service_tasks")
        connection.execute("DELETE FROM audit_events WHERE tenant LIKE 'svc-%%'")


def checks(**statuses):
    return [{"name": name, "status": status, "detail": ""} for name, status in statuses.items()]


def test_score_and_changes():
    assert score(checks(a="pass", b="warn", c="fail", d="unknown")) == 50
    assert score(checks(a="unknown")) is None
    runs = [
        {"checks": checks(port_25="pass", ptr="warn"), "finished_at": "1"},
        {"checks": checks(port_25="fail", ptr="warn", new="pass"), "finished_at": "2"},
        {"checks": checks(port_25="pass", ptr="warn"), "finished_at": "3"},
    ]
    assert [(c["name"], c["before"], c["status"], c["at"]) for c in changes(runs)] == [
        ("port_25", "fail", "pass", "3"),
        ("port_25", "pass", "fail", "2"),
    ]
    assert attention(runs[1]) == 2


def test_runs_keep_their_mode_apart(store, services, monkeypatch):  # noqa: F811
    real = settings.get
    canary = {"provider": "self_hosted", "known_invalid": ["nobody@catchall.example.org"]}
    monkeypatch.setattr(
        settings,
        "get",
        lambda name, default=None: [canary] if name == "canaries.set" else real(name, default),
    )
    run_health(services, "schedule")
    history = HealthStore(store).history("fixture", 7)
    latest = {check["name"]: check["status"] for check in history["latest"]["checks"]}
    assert latest == {"mode": "pass", "canary:self_hosted": "fail"}
    assert history["latest"]["score"] == 50 and history["runs"][0]["attention"] == 1
    assert HealthStore(store).history("live", 7) == {"latest": None, "changes": [], "runs": []}


@pytest.mark.anyio
async def test_run_now_is_limited_and_reports_changes(client, services, monkeypatch):  # noqa: F811
    assert (await client.get("/api/v1/probe/runs")).status_code == 401
    assert (await client.get("/api/v1/probe/runs", headers=ALPHA)).json()["latest"] is None
    run_health(services, "schedule")
    report = HealthReport(False, None, (Check("mode", "fail", "gone"),))
    monkeypatch.setattr(services, "health", lambda max_age_s=60: report)
    done = await client.post("/api/v1/probe/runs", headers=ALPHA)
    assert done.status_code == 201 and done.json()["latest"]["trigger"] == "manual"
    assert done.json()["changes"][0]["before"] == "pass"
    again = await client.post("/api/v1/probe/runs", headers=BETA)
    assert again.status_code == 429 and "minute" in again.json()["detail"]


@pytest.mark.anyio
async def test_activity_names_the_actor_but_never_an_address(client, store, services):  # noqa: F811
    content = b"Email\nknown@fixture.example.org\nmissing@fixture.example.org\n"
    name = "known@fixture.example.org list"
    imported = (await client.post("/api/v1/imports", content=content, headers=ALPHA)).json()
    body = {"import_id": imported["import_id"], "job_type": "verify", "name": name}
    job = (await client.post("/api/v1/list-jobs", json=body, headers=ALPHA)).json()
    drain(store, services)
    path = f"/api/v1/list-jobs/{job['id']}"
    await client.get(f"{path}/export", params={"status": "valid"}, headers=ALPHA)
    await client.post(f"{path}/block", json={"rows": [0]}, headers=ALPHA)
    bounced = {"emails": ["missing@fixture.example.org"]}
    await client.post("/api/v1/bounces", json=bounced, headers=ALPHA)
    await client.delete(path, headers=ALPHA)

    page = (await client.get("/api/v1/activity", headers=ALPHA)).json()
    assert [(event["action"], event["count"]) for event in page["events"]] == [
        ("list_deleted", 2),
        ("bounces_reported", 1),
        ("addresses_blocked", 1),
        ("list_exported", 1),
        ("list_created", 2),
    ]
    assert page["events"][0]["target"] == "[address] list"
    assert {event["actor"][:10] for event in page["events"]} == {"API token "}
    assert "@" not in str(page)

    params = {"action": "list_exported"}
    assert (await client.get("/api/v1/activity", params=params, headers=ALPHA)).json()["total"] == 1
    bad = await client.get("/api/v1/activity", params={"action": "nope"}, headers=ALPHA)
    assert bad.status_code == 422
    export = await client.get("/api/v1/activity/export", headers=ALPHA)
    assert len(list(csv.DictReader(io.StringIO(export.text)))) == 5 and "@" not in export.text
    assert (await client.get("/api/v1/activity", headers=BETA)).json()["total"] == 0
