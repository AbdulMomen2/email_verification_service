"""Exercise a synthetic resumable API job on an explicitly disposable PostgreSQL DSN."""

import asyncio
import hashlib
import os
import uuid
from threading import Event
from time import monotonic

from httpx import ASGITransport, AsyncClient

from oikko_email.api.app import create_app
from oikko_email.jobs.bulk import MAX_BULK_ROWS, MAX_CHUNK_ROWS, BulkStore
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.webhooks import Destination, WebhookDispatcher, verify_signature
from oikko_email.jobs.worker import run_once


async def run(store: JobStore, total: int) -> None:
    token = uuid.uuid4().hex
    tenant = f"acceptance-{token}"
    digest = hashlib.sha256(token.encode()).hexdigest()
    app = create_app(jobs=store, tenants={digest: tenant})
    headers = {"Authorization": f"Bearer {token}"}
    started = monotonic()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=headers
    ) as client:
        created = await client.post("/api/v1/jobs/bulk", headers={"Idempotency-Key": "fixture"})
        created.raise_for_status()
        job_url = created.headers["Location"]
        job_id = uuid.UUID(created.json()["id"])
        chunk_root = "/api/v1/jobs/bulk/" + str(job_id)
        for offset in range(0, total, MAX_CHUNK_ROWS):
            rows = min(MAX_CHUNK_ROWS, total - offset)
            payload = b"email\n" + b"fixture@example.org\n" * rows
            path = f"{chunk_root}/chunks/{offset}"
            response = await client.put(path, content=payload, headers={"Content-Type": "text/csv"})
            response.raise_for_status()
            assert response.json()["next_offset"] == offset + rows
            if offset == 0:
                replay = await client.put(
                    path, content=payload, headers={"Content-Type": "text/csv"}
                )
                assert replay.json()["replayed"]
        print(f"Uploaded {total:,} rows in {monotonic() - started:.2f}s", flush=True)
        (await client.put(f"{chunk_root}/seal", params={"expected_rows": total})).raise_for_status()

        stopped = Event()
        checkpoint = BulkStore.checkpoint

        def halt_after_checkpoint(self, *args, **kwargs):
            committed = checkpoint(self, *args, **kwargs)
            if committed:
                stopped.set()
            return committed

        BulkStore.checkpoint = halt_after_checkpoint
        try:
            assert await asyncio.to_thread(run_once, store, None, stopped)
        finally:
            BulkStore.checkpoint = checkpoint
        progress = (await client.get(f"{job_url}/results/partial", params={"size": 2})).json()
        assert 0 < progress["processed_rows"] < total and progress["has_more"]
        assert [row["source_row"] for row in progress["rows"]] == [2, 3]
        assert progress["resume_after"] == 3
        print(f"Interrupted after {progress['processed_rows']:,} committed rows", flush=True)

        assert await asyncio.to_thread(run_once, store)
        last = (await client.get(f"{job_url}/results/partial", params={"after": total})).json()
        assert last["terminal"] and last["state"] == "COMPLETED"
        assert last["processed_rows"] == total and last["rows"][0]["source_row"] == total + 1
        with store.connect() as connection:
            result = connection.execute(
                "SELECT count(*) AS total, min(source_row) AS first, max(source_row) AS last "
                "FROM verification_job_rows WHERE job_id = %s",
                (job_id,),
            ).fetchone()
            assert result == {"total": total, "first": 2, "last": total + 1}
        secret = os.urandom(32)
        deliveries = []

        def receive(destination, body, headers):
            event_id = headers["X-Oikko-Event-Id"]
            assert verify_signature(
                destination.secret,
                headers["X-Oikko-Event-Timestamp"],
                event_id,
                headers["X-Oikko-Event-Signature"],
                body,
            )
            deliveries.append(event_id)
            return (503, "1") if len(deliveries) == 1 else (204, None)

        dispatcher = WebhookDispatcher(
            store, {tenant: Destination("https://example.invalid", secret)}, receive
        )
        assert dispatcher.run_once()
        with store.connect() as connection:
            connection.execute(
                "UPDATE verification_webhook_events SET due_at = now() WHERE job_id = %s", (job_id,)
            )
        assert dispatcher.run_once() and not dispatcher.run_once()
        assert len(deliveries) == 2 and len(set(deliveries)) == 1
        print(
            f"Verified {total:,} contiguous results and retried the same signed event "
            f"in {monotonic() - started:.2f}s total",
            flush=True,
        )


if __name__ == "__main__":
    dsn = os.environ["OIKKO_TEST_JOBS_DSN"]
    store = JobStore(dsn)
    store.migrate()
    asyncio.run(run(store, MAX_BULK_ROWS))
