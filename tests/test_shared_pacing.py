import os
import time
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from types import SimpleNamespace

import pytest
from test_list_queue import clean, emails, upload  # noqa: F401 (autouse fixture)
from test_services_api import services, store  # noqa: F401 (fixtures)

from oikko_email.pipeline.queue import TaskQueue
from oikko_email.pipeline.runner import _check_next, _prepare_next
from oikko_email.pipeline.store import ListStore
from oikko_email.saas.pacing_store import Address, EgressStore, PostgresPacer
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.pacing import CircuitOpen, Deferred, PacingSettings
from oikko_email.verification.smtp_probe import (
    DomainProbe,
    ProbeIdentity,
    RcptReply,
    SmtpProber,
    refusal,
)

A, B = (Address(ProbeIdentity(f"{n}.oikko.example", f"v@{n}.oikko.example")) for n in "ab")


@pytest.fixture(autouse=True)
def fresh(store):  # noqa: F811
    with store.connect() as connection:
        connection.execute("TRUNCATE egress, egress_domains, pacing_state, pacing_sessions")


def pacer(store, *addresses, **rules) -> PostgresPacer:  # noqa: F811
    rules = {"domain_sessions_per_min": 0, "global_sessions": 8, "breaker_threshold": 5, **rules}
    return PostgresPacer(store, list(addresses) or [A], PacingSettings(**rules), sleeper=list)


def change(store, sql: str) -> None:  # noqa: F811
    with store.connect() as connection:
        connection.execute(sql)


def state(store, name=A.id) -> dict:  # noqa: F811
    return next(row for row in EgressStore(store).all() if row["id"] == name)


def test_two_workers_share_one_company_limit(store):  # noqa: F811
    one, two = pacer(store, domain_sessions_per_min=1), pacer(store, domain_sessions_per_min=1)
    with one.slot("acme.example", "other", 0) as address:
        assert address is one.addresses[A.id]
        with pytest.raises(Deferred), two.slot("acme.example", "other", 0):
            pass
        with two.slot("other.example", "other", 0):
            pass
    with pytest.raises(Deferred) as later, two.slot("acme.example", "other", 0):
        pass
    assert 50 < later.value.seconds <= 60


def test_concurrent_sessions_are_capped_and_one_place_is_kept_for_lookups(store):  # noqa: F811
    rules = pacer(store, global_sessions=3)
    with rules.slot("a.example", "x", 0), rules.slot("b.example", "y", 0):
        with pytest.raises(Deferred), rules.slot("c.example", "z", 0):
            pass  # queued work leaves the last place free
        with rules.slot("c.example", "z"):
            pass
    with rules.slot("a.example", "x", 0), rules.slot("b.example", "x", 0):
        with rules.slot("c.example", "y"):
            pass


def test_a_dead_worker_frees_its_place(store):  # noqa: F811
    rules = pacer(store)
    abandoned = rules.slot("a.example", "x", 0)
    abandoned.__enter__()
    with pytest.raises(Deferred), rules.slot("a.example", "x", 0):
        pass
    change(store, "UPDATE pacing_sessions SET expires_at = now() - interval '1 second'")
    with rules.slot("a.example", "x", 0):
        pass


def _hammer(dsn: str, number: int, out) -> None:
    from oikko_email.jobs.store import JobStore

    rules = pacer(JobStore(dsn), provider_sessions=99)
    for turn in range(15):
        try:
            with rules.slot(f"d{turn % 6}.example", "x", 0):
                start = time.time()
                time.sleep(0.01)
                out.put((f"d{turn % 6}", start, time.time()))
        except Deferred:
            time.sleep(0.005)


def test_limits_hold_across_processes(store):  # noqa: F811
    context = get_context("spawn")
    out = context.Queue()
    dsn = os.environ["OIKKO_TEST_JOBS_DSN"]
    workers = [context.Process(target=_hammer, args=(dsn, n, out)) for n in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
        assert worker.exitcode == 0
    spans = [out.get() for _ in range(state(store)["used"])]
    assert len(spans) > 10
    for domain, start, end in spans:
        others = [s for s in spans if s != (domain, start, end)]
        assert not any(d == domain and s < end and start < e for d, s, e in others)
        assert sum(s <= start < e for _, s, e in others) < 7


def test_daily_cap_and_the_part_kept_for_lookups(store):  # noqa: F811
    rules = pacer(store)
    EgressStore(store).change(A.id, cap=20)
    with rules.slot("a.example", "x", 0, checks=18):
        pass
    with pytest.raises(Deferred) as tomorrow, rules.slot("b.example", "x", 0, checks=1):
        pass
    now = datetime.now(UTC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    assert 0 <= tomorrow.value.seconds - (midnight - now).total_seconds() <= 601
    with rules.slot("b.example", "x", None, checks=2):
        pass
    with pytest.raises(Deferred), rules.slot("c.example", "x", None, checks=1):
        pass
    assert state(store)["used"] == 20


@pytest.mark.parametrize(
    ("used", "sessions", "refused", "cut", "cap"),
    [
        (200, 100, 2, "NULL", 375),  # clean and busy
        (200, 100, 8, "NULL", 300),  # too many refusals
        (20, 20, 0, "NULL", 300),  # a quiet day proves nothing
        (200, 100, 2, "day", 300),  # it was cut that day
        (0, 0, 0, "NULL", 300),
    ],
)
def test_cap_after_a_day(store, used, sessions, refused, cut, cap):  # noqa: F811
    rules = pacer(store)
    change(store, f"UPDATE egress SET used = {used}, sessions = {sessions}, refused = {refused},"
                  f" cut_on = {cut}")  # fmt: skip
    change(store, "UPDATE egress SET day = day - 1, cut_on = cut_on - 1")
    with rules.slot("a.example", "x", 0):
        pass
    assert (state(store)["daily_cap"], state(store)["used"]) == (cap, 1)


def test_refusals_halve_the_cap_once_a_day(store):  # noqa: F811
    rules = pacer(store, breaker_threshold=1000)
    for n in range(60):
        rules.record(f"d{n}.example", "x", refused=n % 3 == 0, blocked=n % 3 == 0)
    assert state(store)["daily_cap"] == 150


def test_a_company_keeps_its_address_and_is_never_asked_from_another(store):  # noqa: F811
    rules = pacer(store, A, B)
    used = {}
    for n in range(10):
        with rules.slot(f"d{n}.example", "x", 0) as address:
            used[f"d{n}.example"] = address.id
    assert set(used.values()) == {A.id, B.id}  # the load is spread
    for domain, name in used.items():
        with rules.slot(domain, "x", 0) as address:
            assert address.id == name
    change(store, f"UPDATE egress SET paused_until = now() + interval '1 hour' WHERE id = '{A.id}'")
    on_a = next(d for d, name in used.items() if name == A.id)
    with pytest.raises(Deferred), rules.slot(on_a, "x", 0):
        pass
    with rules.slot("new.example", "x", 0) as address:
        assert address.id == B.id

    # The address is taken away: a company that refused it stays refused.
    refused, open_ = [d for d, name in used.items() if name == A.id][:2]
    rules.record(refused, "x", refused=True, blocked=True)
    only_b = pacer(store, B)
    with pytest.raises(CircuitOpen), only_b.slot(refused, "x", 0):
        pass
    with only_b.slot(open_, "x", 0) as address:
        assert address.id == B.id


def test_breakers_are_shared(store):  # noqa: F811
    one, two = pacer(store, breaker_threshold=2), pacer(store, breaker_threshold=2)
    for rules in (one, two):
        rules.record("a.example", "x", refused=True)
    with pytest.raises(CircuitOpen), one.slot("a.example", "x", 0):
        pass
    for n in range(2):
        two.record(f"b{n}.example", "x", refused=True)
    with pytest.raises(CircuitOpen), one.slot("never-asked.example", "x", 0):
        pass
    assert set(two.open_circuits()) == {"a.example", f"provider:x@{A.id}"}
    two.record("slow.example", "y", rate_limited=True)
    assert 800 < one.open_circuits()["slow.example"] <= 900
    for _ in range(3):
        one.record("dead.example", "y", refused=True, timed_out=True)
    assert one.open_circuits()["dead.example"] > 3000


def test_blocklist_reply_pauses_the_address(store):  # noqa: F811
    text = "5.7.1 Service unavailable; client host blocked using Spamhaus"
    reply = RcptReply(550, text, MailboxEvidence.POLICY_BLOCKED)
    probe = DomainProbe("a.example", control=reply)
    assert refusal(probe) == (True, text)
    gone = RcptReply(550, "no such user, see spamhaus", MailboxEvidence.NOT_FOUND)
    assert refusal(DomainProbe("a.example", control=gone)) == (False, None)
    rules = pacer(store)
    with rules.slot("a.example", "x", 0):
        pass
    rules.record("a.example", "x", blocked=True, listed=refusal(probe)[1])
    paused = state(store)
    assert paused["paused"] and "Spamhaus" in paused["pause_reason"]
    with pytest.raises(Deferred) as wait, rules.slot("b.example", "x", 0):
        pass
    assert wait.value.seconds > 80_000
    EgressStore(store).change(A.id, resume=True)
    with rules.slot("b.example", "x", 0):
        pass
    with pytest.raises(ValueError):
        EgressStore(store).change("nobody.example", resume=True)


def test_prober_connects_from_the_chosen_address():
    seen = {}

    def factory(**options):
        seen.update(options)
        raise OSError

    prober = SmtpProber(A.identity, smtp_factory=factory)
    other = prober.through(Address(B.identity, "192.0.2.7"))
    other._session("a.example", "mx.a.example", "198.51.100.1", ["x@a.example"], None)
    assert seen["source_address"] == ("192.0.2.7", 0) and seen["local_hostname"] == B.id
    assert prober.identity is A.identity


def test_lists_and_lookups_wait_for_tomorrow_at_the_cap(store, services):  # noqa: F811
    services.pacer = pacer(store)
    EgressStore(store).change(A.id, cap=4)
    job_id = upload(store, "svc-a", emails(3))
    queue = TaskQueue(store)
    _prepare_next(queue, services)
    assert _check_next(queue, services)  # three people and the control need 4 of 4, but one is kept
    assert services.fixture.sessions <= 1
    EgressStore(store).change(A.id, cap=1)
    with store.connect() as connection:
        connection.execute("TRUNCATE verifier_results, verifier_domains")
    result = services.lookups().verify("svc-a", "known@fixture.example.org")
    assert not result["final"] and "deferred_s" not in result
    row = SimpleNamespace(**services.lookups().store.pending(result["request_id"]))
    assert row.attempts == 0  # nobody was asked yet, so no try is used up
    assert ListStore(store).get_job("svc-a", job_id)["status"] in {"running", "completed"}
