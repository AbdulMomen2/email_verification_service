"""Single lookups with a time budget (spec API-1, API-2).

A lookup answers within the budget (8 s by default). If the mail server is slow,
paced or greylisting, the caller gets `unknown` with `final: false` and a
`request_id`; the check goes on in the background and follows the retry schedule of
spec 5.4 until there is a final answer. `GET /lookups/{request_id}` returns it.
"""

import logging
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from oikko_email import settings
from oikko_email.finder.engine import FindResult, PersonQuery
from oikko_email.saas.credit_store import CreditStore
from oikko_email.saas.limits_store import LimitStore
from oikko_email.saas.suppression_store import SuppressionStore, mask_suppressed
from oikko_email.saas.verification_store import LookupStore
from oikko_email.verification.address import inspect_address
from oikko_email.verification.engine import VerifierResult
from oikko_email.verification.pacing import Deferred
from oikko_email.verification.retry import next_retry, settled
from oikko_email.verification.verdict import Status

logger = logging.getLogger(__name__)
POLL_AFTER_S = 15
# A process that dies mid-check leaves the request pending; a worker takes over then.
TAKEOVER = timedelta(minutes=5)
GIVE_UP = timedelta(hours=25)  # nobody waits longer than a day for a single lookup


def new_request_id() -> str:
    return "req_" + uuid4().hex


class Lookups:
    def __init__(self, services, *, budget_s: float | None = None, workers: int = 32) -> None:
        self.services = services
        self.store = LookupStore(services.store)
        self.budget_s = budget_s or settings.get("realtime.time_budget_s", 8)
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="lookup")

    # ----- request side ---------------------------------------------------------

    def verify(self, tenant: str, email: str, max_age_days: float | None = None) -> dict:
        payload = {"email": email, "max_age_days": max_age_days}
        request_id = self._hold(tenant, 1)[0]
        with self._released_on_error(tenant, [request_id]):
            # Cached, suppressed and malformed addresses answer here, even when every
            # background thread is busy.
            quick = self.services.verifier(tenant).quick(email, max_age_days=max_age_days)
            if quick is not None:
                return self.track("verify", tenant, payload, quick.to_dict(), request_id)
            return self._lookup("verify", tenant, payload, request_id)

    def find(self, tenant: str, query: PersonQuery) -> dict:
        request_id = self._hold(tenant, 1)[0]
        with self._released_on_error(tenant, [request_id]):
            return self._lookup("find", tenant, asdict(query), request_id)

    def verify_many(
        self, tenant: str, emails: list[str], max_age_days: float | None = None
    ) -> list[dict]:
        refs = self._hold(tenant, len(emails))
        with self._released_on_error(tenant, refs):
            found = self.services.verifier(tenant).verify_many(emails, max_age_days=max_age_days)
            return [
                self.track(
                    "verify", tenant, {"email": email, "max_age_days": max_age_days},
                    _with_wait(result), ref,
                )
                for email, result, ref in zip(emails, found, refs, strict=True)
            ]  # fmt: skip

    def find_many(self, tenant: str, queries: list[PersonQuery]) -> list[dict]:
        refs = self._hold(tenant, len(queries))
        with self._released_on_error(tenant, refs):
            found = self.services.finder(tenant).find_many(queries)
            return [
                self.track("find", tenant, asdict(query), result.to_dict(), ref)
                for query, result, ref in zip(queries, found, refs, strict=True)
            ]

    def _hold(self, tenant: str, count: int) -> list[str]:
        refs = [new_request_id() for _ in range(count)]
        LimitStore(self.services.store, tenant).take(count)
        CreditStore(self.services.store, tenant).hold(refs)
        return refs

    @contextmanager
    def _released_on_error(self, tenant: str, refs: list[str]):
        try:
            yield
        except Exception:
            CreditStore(self.services.store, tenant).release(refs)
            raise

    def _lookup(self, kind: str, tenant: str, payload: dict, request_id: str) -> dict:
        future = self._pool.submit(self._run, kind, tenant, payload)
        wait([future], timeout=self.budget_s)
        if future.done():
            return self.track(kind, tenant, payload, future.result(), request_id)
        interim = {**_interim(kind, payload), "request_id": request_id}
        self.store.create(
            request_id,
            tenant,
            kind,
            payload,
            interim,
            attempts=0,
            retry_at=datetime.now(UTC) + TAKEOVER,
        )
        future.add_done_callback(
            lambda done: self._pool.submit(self._finished, request_id, tenant, done)
        )
        return interim

    def track(
        self, kind: str, tenant: str, payload: dict, result: dict, request_id: str | None = None
    ) -> dict:
        """Keep a fresh result under its request_id; schedule the rest if it is not final."""
        now = datetime.now(UTC)
        result, retry_at, asked = _schedule(result, 0, now, now)
        result["request_id"] = request_id or new_request_id()
        if retry_at is None:
            CreditStore(self.services.store, tenant).settle(result["request_id"], result)
        self.store.create(
            result["request_id"], tenant, kind, payload, result, attempts=asked, retry_at=retry_at
        )
        return result

    def get(self, tenant: str, request_id: str) -> dict | None:
        row = self.store.get(tenant, request_id)
        return self._public(tenant, [row])[0] if row else None

    def search(self, tenant: str, kind: str, **filters) -> dict:
        """The workspace's kept lookups, newest first, with what was asked for."""
        found = self.store.search(tenant, kind, **filters)
        rows = found.pop("rows")
        return {**found, "lookups": self._public(tenant, rows)}

    def _public(self, tenant: str, rows: list[dict]) -> list[dict]:
        masked = mask_suppressed(
            SuppressionStore(self.services.store, tenant),
            [
                {"status": row["status"], "result": {**row["result"], "mode": row["kind"]}}
                for row in rows
            ],
        )
        return [
            {
                "request_id": row["id"],
                "kind": row["kind"],
                "status": row["status"],
                "next_check_at": row["retry_at"].isoformat()
                if row["status"] == "pending" and row["retry_at"]
                else None,
                "query": {
                    key: value
                    for key, value in row["payload"].items()
                    if value and key != "max_age_days"
                },
                "created_at": row["created_at"].isoformat(),
                "result": shown["result"],
            }
            for row, shown in zip(rows, masked, strict=True)
        ]

    # ----- background side --------------------------------------------------------

    def _run(self, kind: str, tenant: str, payload: dict) -> dict:
        if kind == "verify":
            verifier = self.services.verifier(tenant)
            found = verifier.verify_one(payload["email"], max_age_days=payload.get("max_age_days"))
            return _with_wait(found)
        try:
            return self.services.finder(tenant).find(PersonQuery(**payload)).to_dict()
        except Deferred as wait:
            return {**_interim(kind, payload), "deferred_s": wait.seconds}

    def _finished(self, request_id: str, tenant: str, done: Future) -> None:
        try:
            row = self.store.pending(request_id)
            if row is not None:
                self._settle(row, done.result())
        except Exception:
            # The request stays pending, so a worker checks it again.
            logger.exception("lookup_background_failed request=%s", request_id)

    def _settle(self, row: dict, result: dict) -> None:
        result, retry_at, attempts = _schedule(
            result, row["attempts"], row["created_at"], datetime.now(UTC)
        )
        result["request_id"] = row["id"]
        if retry_at is None:
            CreditStore(self.services.store, row["tenant"]).settle(row["id"], result)
        finished = self.store.save(row["id"], result, attempts=attempts, retry_at=retry_at)
        if finished and (meter := self.services.usage()):
            meter.add(row["tenant"], "credits", int(bool(result["billable"])))
            if row["kind"] == "find":
                meter.add(row["tenant"], "finds_valid", int(result["status"] == "valid"))

    def run_due(self) -> bool:
        """Worker side: check one request whose retry is due. False when none is."""
        row = self.store.claim()
        if row is None:
            return False
        try:
            self._settle(row, self._run(row["kind"], row["tenant"], row["payload"]))
        except Exception:
            logger.exception("lookup_retry_failed request=%s", row["id"])
            self.store.error(row["id"])
        return True


def _with_wait(found: VerifierResult) -> dict:
    result = found.to_dict()
    if found.deferred_s is not None:
        result["deferred_s"] = found.deferred_s
    return result


def _schedule(
    result: dict, attempts: int, first: datetime, now: datetime
) -> tuple[dict, datetime | None, int]:
    """(result, next check, attempts so far). Waiting for our turn is not an attempt."""
    result = dict(result)
    wait = result.pop("deferred_s", None)
    if wait is not None and now - first < GIVE_UP:
        return result, now + timedelta(seconds=wait), attempts
    attempts += 1
    if result["final"]:
        return result, None, attempts
    due = next_retry(result, attempts, first, now) if wait is None else None
    return (result if due else settled(result)), due, attempts


def _interim(kind: str, payload: dict) -> dict:
    """What we can say when the budget runs out: nothing about the mailbox yet."""
    if kind == "find":
        return FindResult(
            Status.UNKNOWN.value,
            "timeout",
            reasons=["time_budget_exceeded"],
            final=False,
            retry_after_seconds=POLL_AFTER_S,
        ).to_dict()
    address = inspect_address(payload["email"])
    return VerifierResult(
        email=payload["email"],
        normalized=address.normalized.lower() if address.normalized else None,
        mail_domain=address.domain,
        status=Status.UNKNOWN,
        sub_status="timeout",
        confidence=None,
        reasons=("time_budget_exceeded",),
        final=False,
        retry_after_seconds=POLL_AFTER_S,
    ).to_dict()
