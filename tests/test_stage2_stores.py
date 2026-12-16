import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from oikko_email import settings
from oikko_email.jobs.store import JobStore
from oikko_email.pipeline.maintenance import run_canaries, run_maintenance
from oikko_email.pipeline.services import Services
from oikko_email.saas.store import AppStore
from oikko_email.saas.suppression_store import SuppressionSaltError, SuppressionStore
from oikko_email.saas.verification_store import (
    claim_task,
    drop_old_partitions,
    ensure_partitions,
)
from oikko_email.verification.address import inspect_address
from oikko_email.verification.canary import CanaryReport, check_set
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture

HONEST = {
    "provider": "self_hosted",
    "known_valid": ["known@fixture.example.org"],
    "known_invalid": ["no-such-person-7q2@fixture.example.org"],
}


@pytest.fixture
def store():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    store = JobStore(dsn)
    store.migrate()
    with store.connect() as connection:
        connection.execute(
            "TRUNCATE suppression, suppression_salt, provider_canaries, service_tasks,"
            " verification_attempts, verifier_results, lookup_requests"
        )
        connection.execute("DELETE FROM app_suppressions WHERE tenant LIKE 's2-%%'")
    yield store
    with store.connect() as connection:
        connection.execute("TRUNCATE suppression, suppression_salt, provider_canaries")


# ----- suppression ------------------------------------------------------------


def test_only_a_salted_hash_is_stored(store):
    suppression = SuppressionStore(store, "s2-a")
    assert suppression.add(["Ann@Example.org", "ann@example.org"], "opt_out")["added"] == 1
    assert suppression.suppressed("ann@example.org")
    assert SuppressionStore(store, "s2-b").suppressed("ann@example.org")
    assert suppression.counts() == {"opt_out": 1}
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM suppression").fetchone()
    assert len(row["email_hash"]) == 32 and "ann" not in str(row)
    assert suppression.remove("ANN@example.org") and not suppression.suppressed("ann@example.org")
    with pytest.raises(ValueError):
        suppression.add(["a@example.org"], "because")


def test_a_changed_salt_is_an_error_not_an_empty_list(store, monkeypatch):
    monkeypatch.setenv("OIKKO_SUPPRESSION_SALT", "first")
    SuppressionStore(store).add(["ann@example.org"], "opt_out")
    with store.connect() as connection:
        assert connection.execute("SELECT salt FROM suppression_salt").fetchone()["salt"] is None
    monkeypatch.setenv("OIKKO_SUPPRESSION_SALT", "second")
    with pytest.raises(SuppressionSaltError):
        SuppressionStore(store).suppressed("ann@example.org")
    monkeypatch.delenv("OIKKO_SUPPRESSION_SALT")
    with pytest.raises(SuppressionSaltError):
        SuppressionStore(store).suppressed("ann@example.org")


def test_workspace_entries_stay_in_the_workspace(store):
    AppStore(store).add_suppressions(
        "s2-a", None, [("EMAIL", "Bob@example.org", ""), ("DOMAIN", "blocked.example", "")], "test"
    )
    mine, other = SuppressionStore(store, "s2-a"), SuppressionStore(store, "s2-b")
    wanted = {"bob@example.org", "x@blocked.example", "fine@example.org"}
    assert mine.match(wanted) == {"bob@example.org", "x@blocked.example"}
    assert other.match(wanted) == set()


def test_shared_list_reaches_the_campaign_release_check(store):
    app = AppStore(store)
    assert app.suppression("s2-a") is None
    SuppressionStore(store).add(["ann@example.org"], "complaint")
    suppression = app.suppression("s2-a")
    assert suppression.match(inspect_address("Ann@example.org")) == "SUPPRESSED_EMAIL"
    assert suppression.match(inspect_address("bob@example.org")) is None


# ----- canaries ---------------------------------------------------------------


def test_canary_reports():
    with running_fixture() as server:
        assert check_set(fixture_verifier(server), HONEST).status == "ok"
        drifted = {**HONEST, "known_invalid": ["nobody@catchall.example.org"]}
        report = check_set(fixture_verifier(server), drifted)
        assert report.status == "drifted" and "@" not in report.detail
        blocked = {**HONEST, "known_invalid": ["blocked@fixture.example.org"]}
        assert check_set(fixture_verifier(server), blocked).status == "no_answer"
        wrong = {**HONEST, "provider": "google"}
        assert check_set(fixture_verifier(server), wrong).status == "misconfigured"
        assert server.data_attempts == 0


def test_drift_distrusts_accepts_until_a_clean_run(store, monkeypatch):
    current = {"set": [HONEST]}
    original = settings.get
    monkeypatch.setattr(
        settings, "get", lambda key, d=None: current["set"] if key == "canaries.set" else
        original(key, d),
    )  # fmt: skip
    with running_fixture() as server:
        services = Services(store, fixture=server, web=False)
        run_canaries(services)
        assert services.verifier("s2-a").verify_one("known@fixture.example.org").status == "valid"

        current["set"] = [{**HONEST, "known_invalid": ["nobody@catchall.example.org"]}]
        assert run_canaries(services)[0].status == "drifted"
        # The verdict cached since the last clean run is dropped, not served.
        doubted = services.verifier("s2-a").verify_one("known@fixture.example.org")
        assert (doubted.status, doubted.sub_status) == ("unknown", "cannot_verify")

        # No answer restores nothing; a clean run does.
        services.canaries().save(CanaryReport("self_hosted", "no_answer", ""))
        services.refresh_trust()
        assert services.untrusted_providers() == {"self_hosted"}
        assert services.canaries().all()[0]["drifted_since"]
        current["set"] = [HONEST]
        run_canaries(services)
        assert services.verifier("s2-a").verify_one("known@fixture.example.org").status == "valid"

        current["set"] = []
        run_canaries(services)
        assert services.canaries().all() == []


# ----- history and housekeeping -------------------------------------------------


def test_attempts_are_partitioned_by_month_and_expire(store):
    with store.connect() as connection:
        ensure_partitions(connection, datetime(2020, 11, 5, tzinfo=UTC), ahead=2)
        for month in ("2020-11-20", "2021-01-20"):
            connection.execute(
                "INSERT INTO verification_attempts (tenant, email, status, sub_status, attempt,"
                " verified_at) VALUES ('s2-a', 'a@example.org', 'valid', 'x', 1, %s)",
                (month,),
            )
        tables = connection.execute(
            "SELECT tableoid::regclass::text AS name FROM verification_attempts ORDER BY 1"
        ).fetchall()
        assert [row["name"] for row in tables] == [
            "verification_attempts_2020_11",
            "verification_attempts_2021_01",
        ]
        assert drop_old_partitions(connection, 1, datetime(2021, 1, 25, tzinfo=UTC)) == 1
        left = connection.execute("SELECT count(*) AS n FROM verification_attempts").fetchone()
        assert left["n"] == 1
        drop_old_partitions(connection, 1)


def test_periodic_tasks_run_once_per_interval(store):
    name = f"task-{uuid4()}"
    assert claim_task(store, name, 60) and not claim_task(store, name, 60)
    assert claim_task(store, name, 0)
    with running_fixture() as server:
        run_maintenance(Services(store, fixture=server, web=False))
        run_maintenance(Services(store, fixture=server, web=False))
