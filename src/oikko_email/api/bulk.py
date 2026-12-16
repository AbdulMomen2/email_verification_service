"""Resumable bulk upload and incremental-results HTTP routes."""

import asyncio
import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from oikko_email.api.contracts import (
    CSV_REQUEST,
    ChunkReceipt,
    Decision,
    JobMetadata,
    PartialResults,
)
from oikko_email.api.request_body import email_rows, read_bounded_body, require_csv
from oikko_email.campaigns.profile import PROFILES
from oikko_email.jobs.bulk import (
    MAX_BULK_ROWS,
    MAX_CHUNK_BYTES,
    MAX_CHUNK_ROWS,
    BulkConflict,
    BulkNotFound,
    BulkStore,
)
from oikko_email.jobs.store import IdempotencyConflict, JobExpired, JobStore, QueueFull

CONFLICT = {409: {"description": "Upload state, offset, total, or request key conflict"}}
RETRY = {
    429: {
        "description": "Active tenant job limit",
        "headers": {
            "Retry-After": {"schema": {"type": "integer"}},
        },
    }
}


def upload_conflict(error: BulkConflict) -> HTTPException:
    return HTTPException(409, {"message": str(error), "next_offset": error.next_offset})


def create_bulk_routes(store: JobStore, identity, uploads: asyncio.Semaphore) -> APIRouter:
    router = APIRouter()
    bulk = BulkStore(store)

    @router.post(
        "/bulk",
        status_code=201,
        operation_id="startBulkUpload",
        response_model=JobMetadata,
        responses={**CONFLICT, **RETRY},
    )
    def start_bulk(
        response: Response,
        tenant: Annotated[str, Depends(identity)],
        key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
        profile: str = "conservative",
        dns: bool = False,
    ) -> dict:
        if profile not in PROFILES:
            raise HTTPException(422, "Unknown campaign profile")
        digest = hashlib.sha256(f"bulk-v1:{profile}:{int(dns)}".encode()).hexdigest()
        try:
            job = store.enqueue(
                tenant,
                key,
                digest,
                profile,
                b"",
                dns,
                bulk_mode=True,
                campaign_rules_version=PROFILES[profile].version,
            )
        except IdempotencyConflict:
            raise HTTPException(409, "Idempotency key already used for another upload") from None
        except JobExpired:
            raise HTTPException(410, "Previous job expired; use a new request key") from None
        except QueueFull:
            raise HTTPException(429, "Tenant job queue is full", {"Retry-After": "10"}) from None
        response.headers["Location"] = f"/api/v1/jobs/{job['id']}"
        return job

    @router.put(
        "/bulk/{job_id}/chunks/{offset}",
        operation_id="appendBulkChunk",
        response_model=ChunkReceipt,
        openapi_extra=CSV_REQUEST,
        responses=CONFLICT,
    )
    async def append_chunk(
        request: Request,
        tenant: Annotated[str, Depends(identity)],
        job_id: UUID,
        offset: Annotated[int, Path(ge=0, lt=MAX_BULK_ROWS)],
        email_column: Annotated[str, Query(min_length=1, max_length=128)] = "email",
    ) -> dict:
        require_csv(request)
        if uploads.locked():
            raise HTTPException(503, "Upload capacity reached", {"Retry-After": "2"})

        def save_chunk(content):
            emails = list(email_rows(content, email_column, MAX_CHUNK_ROWS))
            if any(len(email) > 1024 or "\0" in email for email in emails):
                raise ValueError("Email fields must contain at most 1024 characters and no NUL")
            return bulk.append(tenant, job_id, offset, emails)

        async with uploads:
            content = await read_bounded_body(request, MAX_CHUNK_BYTES)
            try:
                return await run_in_threadpool(save_chunk, content)
            except BulkNotFound:
                raise HTTPException(404, "Bulk upload not found") from None
            except IdempotencyConflict:
                raise HTTPException(
                    409, "Chunk offset was committed with different content"
                ) from None
            except BulkConflict as error:
                raise upload_conflict(error) from None
            except ValueError as error:
                raise HTTPException(422, str(error)) from None

    @router.put(
        "/bulk/{job_id}/seal",
        operation_id="sealBulkUpload",
        response_model=JobMetadata,
        responses=CONFLICT,
    )
    def seal_bulk(
        job_id: UUID,
        tenant: Annotated[str, Depends(identity)],
        expected_rows: Annotated[int, Query(ge=1, le=MAX_BULK_ROWS)],
    ) -> dict:
        try:
            return bulk.seal(tenant, job_id, expected_rows)
        except BulkNotFound:
            raise HTTPException(404, "Bulk upload not found") from None
        except BulkConflict as error:
            raise upload_conflict(error) from None

    @router.get(
        "/{job_id}/results/partial", operation_id="getPartialResults", response_model=PartialResults
    )
    def partial_results(
        job_id: UUID,
        tenant: Annotated[str, Depends(identity)],
        decision: Decision | None = None,
        after: Annotated[int, Query(ge=0, le=MAX_BULK_ROWS + 1)] = 0,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict:
        result = bulk.partial_results(tenant, job_id, decision, after, size)
        if result is None:
            raise HTTPException(404, "Job not found")
        return result

    return router
