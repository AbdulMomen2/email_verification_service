import os
import re

import psycopg
import pytest

from oikko_email.loadtest import world
from oikko_email.loadtest.run import LoadTest, Plan

# Speed depends on the machine; these must hold on every one.
MUST_HOLD = {
    "All lists finished",
    "Leads lost or counted twice",
    "Wrong answers",
    "Leads left without an answer that had one",
    "Credits that differ from verified emails",
    "Limits exceeded",
    "Rows seen by another client",
}


def test_fifty_clients_with_workers_being_killed(tmp_path):
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    name = f"oikko_load_{os.getpid()}"
    own = re.sub(r"/[^/?]+(\?|$)", rf"/{name}\1", dsn)
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
        try:
            plan = Plan(
                clients=50, leads=900, big=250, processes=2, threads=8, addresses=4,
                arrive_s=3, kill_every_s=4, kills=2, lease_s=10, limit_s=180,
            )  # fmt: skip
            report = LoadTest(plan, own, tmp_path, say=lambda text: None).run()
        finally:
            admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    failed = [c for c in report["checks"] if not c["passed"] and c["name"] in MUST_HOLD]
    assert not failed, report
    assert MUST_HOLD <= {check["name"] for check in report["checks"]}
    assert report["facts"]["workers_killed"] >= 1


def test_the_simulated_world_is_the_same_everywhere():
    assert world.csv_of("a", 50, 100) == world.csv_of("a", 50, 100) != world.csv_of("b", 50, 100)
    kinds = {world.kind(world.company(n)) for n in range(300)}
    assert kinds == {name for name, _ in world.KINDS}
    assert sum(share for _, share in world.KINDS) == 100
    mail = world.address(world.company(1), 3)
    assert world.exists(mail) == world.exists(mail) and not world.exists("k3jd8s@x.example")
