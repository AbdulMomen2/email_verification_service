import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from test_services_api import services, store  # noqa: F401 (fixtures)

from oikko_email.ingest import detect_mapping, read_table
from oikko_email.pipeline import runner
from oikko_email.pipeline.queue import Outcome, TaskQueue
from oikko_email.pipeline.runner import _check_next, _prepare_next, run_once
from oikko_email.pipeline.store import ListStore
from oikko_email.verification.pacing import Deferred, Pacer, PacingSettings


@pytest.fixture(autouse=True)
def clean(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute("TRUNCATE list_imports, tenant_turns CASCADE")


def upload(store, tenant: str, text: str, job_type: str = "verify") -> UUID:  # noqa: F811
    lists = ListStore(store)
    table = read_table(text.encode(), "list.csv")
    mapping = detect_mapping(table)
    created = lists.create_import(tenant, "list.csv", table, mapping, text.encode())
    job = lists.create_job(
        tenant, UUID(created["id"]), job_type, mapping.fields, len(table.rows), "list"
    )
    return UUID(job["id"])


def emails(count: int, prefix: str = "u") -> str:
    return "email\n" + "".join(f"{prefix}{i}@fixture.example.org\n" for i in range(count))


def drain(store, services) -> None:  # noqa: F811
    while run_once(ListStore(store), services):
        pass


def test_a_small_list_does_not_wait_for_a_large_one(store, services, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runner, "BATCH", 10)
    queue = TaskQueue(store)
    large = upload(store, "svc-large", emails(300))
    _prepare_next(queue, services)
    for _ in range(5):  # the large one is already well on its way
        _check_next(queue, services)
    small = upload(store, "svc-small", emails(20, "s"))
    _prepare_next(queue, services)
    served = []
    while (batch := queue.claim(10)) is not None:
        served.append(batch.job["tenant"])
        queue.complete(batch, [Outcome(t, "valid", {"final": True}) for t in batch.tasks])
        if len(served) == 4:
            break
    assert served.count("svc-small") == 2  # every other turn, so done within four
    state = ListStore(store).get_job("svc-small", small)
    assert state["status"] == "completed" and state["processed"] == 20
    assert ListStore(store).get_job("svc-large", large)["status"] == "running"


def test_waiting_does_not_save_up_turns(store, services):  # noqa: F811
    queue = TaskQueue(store)
    upload(store, "svc-busy", emails(200))
    _prepare_next(queue, services)
    for _ in range(10):
        _check_next(queue, services)
    upload(store, "svc-new", emails(200, "n"))
    _prepare_next(queue, services)
    turns = Counter(queue.claim(10).job["tenant"] for _ in range(10))
    assert turns == {"svc-busy": 5, "svc-new": 5}


def test_many_workers_answer_every_row_once(store, services):  # noqa: F811
    jobs = {t: upload(store, t, emails(120, t)) for t in ("svc-a", "svc-b", "svc-c")}
    workers = [threading.Thread(target=drain, args=(store, services)) for _ in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    drain(store, services)
    for tenant, job_id in jobs.items():
        job = ListStore(store).get_job(tenant, job_id)
        assert (job["status"], job["processed"]) == ("completed", 120)
        assert services.usage().summary(tenant)["totals"]["verifications"] == 120
    asked = Counter(a for a in services.fixture.rcpts if a.startswith("svc-"))
    assert set(asked.values()) == {1} and len(asked) == 360


def test_a_result_that_lost_its_lease_does_not_count(store, services):  # noqa: F811
    queue = TaskQueue(store)
    job_id = upload(store, "svc-a", emails(3))
    _prepare_next(queue, services)
    slow = queue.claim(10)
    with store.connect() as connection:
        connection.execute("UPDATE row_tasks SET due_at = now()")
        connection.execute("UPDATE list_jobs SET ready_at = now()")
    other = queue.claim(10)
    answer = {"final": True}
    assert len(queue.complete(other, [Outcome(t, "valid", answer) for t in other.tasks])) == 3
    assert queue.complete(slow, [Outcome(t, "invalid", answer) for t in slow.tasks]) == set()
    job = ListStore(store).get_job("svc-a", job_id)
    assert job["counts"] == {"valid": 3} and job["processed"] == 3


def test_repeated_rows_are_asked_once_and_all_answered(store, services):  # noqa: F811
    text = (
        "email,city\nknown@fixture.example.org,A\nbad,B\nKNOWN@fixture.example.org ,C\n"
        "bad,D\nno@fixture.example.org,E\nno@fixture.example.org,F\n,G\n,H\n"
    )
    job_id = upload(store, "svc-a", text)
    drain(store, services)
    lists = ListStore(store)
    job = lists.get_job("svc-a", job_id)
    assert (job["status"], job["processed"], job["total"]) == ("completed", 8, 8)
    rows = lists.rows("svc-a", job_id)
    assert [r["status"] for r in rows][:6] == ["valid", "invalid"] * 2 + ["invalid"] * 2
    assert [r["result"].get("duplicate_of") for r in rows][:6] == [None, None, 2, 3, None, 6]
    assert [r["result"]["input"][1] for r in rows] == list("ABCDEFGH")
    assert services.fixture.rcpts.count("known@fixture.example.org") == 1


def test_simple_rows_are_settled_before_any_server_is_asked(store, services):  # noqa: F811
    text = "email\nbad\nx@nowhere.example.org\nx@nomx.example.org\nknown@fixture.example.org\n"
    job_id = upload(store, "svc-a", text)
    _prepare_next(TaskQueue(store), services)
    job = ListStore(store).get_job("svc-a", job_id)
    assert (job["processed"], job["status"]) == (3, "running")
    assert services.fixture.sessions == 0


def test_stop_and_resume_keep_finished_rows(store, services):  # noqa: F811
    queue, lists = TaskQueue(store), ListStore(store)
    job_id = upload(store, "svc-a", emails(30))
    _prepare_next(queue, services)
    _check_next(queue, services)
    flying = queue.claim(10)
    assert lists.cancel("svc-a", job_id)
    assert queue.claim(10) is None
    # Work that was under way when the user pressed Stop is kept, not thrown away.
    queue.complete(flying, [Outcome(t, "valid", {"final": True}) for t in flying.tasks])
    job = lists.get_job("svc-a", job_id)
    assert (job["status"], job["processed"]) == ("cancelled", 20)
    assert lists.resume("svc-a", job_id) == "running"
    drain(store, services)
    job = lists.get_job("svc-a", job_id)
    assert (job["status"], job["processed"]) == ("completed", 30)


def test_not_our_turn_goes_back_without_counting(store, services, monkeypatch):  # noqa: F811
    queue = TaskQueue(store)
    job_id = upload(store, "svc-a", emails(2))
    _prepare_next(queue, services)

    class Busy:
        def slot(self, *args, **kwargs):
            raise Deferred(40)

        def open_circuits(self):
            return {}

    real, services.pacer = services.pacer, Busy()
    assert _check_next(queue, services)
    job = ListStore(store).get_job("svc-a", job_id)
    assert (job["status"], job["processed"], job["counts"]) == ("running", 0, {})
    assert queue.claim(10) is None and not services.fixture.sessions
    with store.connect() as connection:
        task = connection.execute("SELECT * FROM row_tasks LIMIT 1").fetchone()
        wait = task["due_at"] - datetime.now(UTC)
        assert task["checks"] == 0 and timedelta(seconds=30) < wait < timedelta(seconds=41)
        connection.execute("UPDATE row_tasks SET due_at = now()")
        connection.execute("UPDATE list_jobs SET ready_at = now()")
    services.pacer = real
    drain(store, services)
    assert ListStore(store).get_job("svc-a", job_id)["counts"] == {"invalid": 2}


def test_pacer_hands_back_long_waits():
    now = [100.0]
    pacer = Pacer(PacingSettings(domain_sessions_per_min=1), clock=lambda: now[0])
    with pacer.slot("a.example", "other", 2):
        with pytest.raises(Deferred), pacer.slot("a.example", "other", 0.01):
            pass
    with pytest.raises(Deferred) as wait, pacer.slot("a.example", "other", 2):
        pass
    assert wait.value.seconds == 60
    now[0] += 59
    waited = []
    pacer._sleep = waited.append
    with pacer.slot("a.example", "other", 2):
        pass
    assert waited == [1.0]  # a short wait is simply waited


def test_a_row_that_always_crashes_does_not_block_the_list(store, services, monkeypatch):  # noqa: F811
    job_id = upload(store, "svc-a", emails(5))
    real = runner.handle_chunk

    def crash(kind, chunk, *args, **kwargs):
        if any(t.fields["email"].startswith("u3@") for t in chunk):
            raise RuntimeError("boom")
        return real(kind, chunk, *args, **kwargs)

    monkeypatch.setattr(runner, "handle_chunk", crash)
    for _ in range(3):
        drain(store, services)
        with store.connect() as connection:
            connection.execute("UPDATE row_tasks SET due_at = now()")
            connection.execute("UPDATE list_jobs SET ready_at = now() WHERE status = 'running'")
    job = ListStore(store).get_job("svc-a", job_id)
    assert (job["status"], job["processed"]) == ("completed", 5)
    row = ListStore(store).rows("svc-a", job_id)[3]
    assert (row["status"], row["result"]["sub_status"]) == ("unknown", "internal_error")


def test_lists_from_before_the_queue_continue(store, services):  # noqa: F811
    job_id = upload(store, "svc-a", emails(4))
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO list_job_rows (job_id, row_no, source_row, status, result) VALUES"
            ' (%s, 0, 2, \'valid\', \'{"final": true, "input": ["u0@fixture.example.org"]}\')',
            (job_id,),
        )
        connection.execute(
            "UPDATE list_jobs SET status = 'running', processed = 1,"
            " lease_until = now() - interval '1 minute'"
        )
    drain(store, services)
    job = ListStore(store).get_job("svc-a", job_id)
    assert (job["status"], job["processed"]) == ("completed", 4)
    assert job["counts"] == {"valid": 1, "invalid": 3}  # the finished row was left alone


def test_colleagues_in_the_list_teach_the_pattern(store, services):  # noqa: F811
    with store.connect() as connection:
        connection.execute("TRUNCATE finder_observations, finder_domain_patterns")
    text = "Full Name,Company Domain,Email\nAnn Lee,people.example.org,\n" + "".join(
        f"{first} {last},people.example.org,{last.lower()}{first[0].lower()}@people.example.org\n"
        for first, last in (("Bob", "Smith"), ("Tom", "Reed"), ("Ida", "Wood"))
    )
    job_id = upload(store, "svc-a", text, "find_missing")
    drain(store, services)
    ann = ListStore(store).rows("svc-a", job_id)[0]["result"]
    assert ann["candidates"][0]["email"] == "leea@people.example.org"


def test_pacer_counts_the_time_spent_waiting_for_a_turn():
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    pacer = Pacer(PacingSettings(domain_sessions_per_min=1), clock=lambda: now[0], sleeper=sleep)
    for _ in range(3):
        with pacer.slot("a.example", "other"):
            pass
    assert pacer.waited_s == 120  # the second and third session each waited a minute
