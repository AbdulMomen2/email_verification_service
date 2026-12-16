"""Authenticated uploads, status, results, and exports for verification jobs."""

import asyncio
import csv
import hashlib
import json
import logging
import secrets
from dataclasses import asdict
from io import StringIO
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

from oikko_email.api.bulk import create_bulk_routes
from oikko_email.api.contracts import (
    CSV_REQUEST,
    INSPECTION_REQUEST,
    CallbackStatus,
    Decision,
    InspectionResult,
    JobEvidenceSummary,
    JobMetadata,
    Limits,
    ResultPage,
)
from oikko_email.api.inspection import InspectionBudget, InspectionBusy
from oikko_email.api.job_exports import current_suppression, job_csv, with_release
from oikko_email.api.job_pipeline import create_pipeline_router
from oikko_email.api.local_workspace import (
    can_read_session,
    cookie_value,
    is_direct_loopback,
    same_origin,
)
from oikko_email.api.request_body import email_rows, read_bounded_body, require_csv
from oikko_email.calibration import evaluate_scores
from oikko_email.campaigns.profile import PROFILES
from oikko_email.campaigns.suppression import tenant_suppression
from oikko_email.jobs.bulk import MAX_BULK_ROWS, MAX_CHUNK_BYTES, MAX_CHUNK_ROWS
from oikko_email.jobs.mailbox_retries import FIXTURE_ROUTE, RetryStore
from oikko_email.jobs.store import (
    MAX_QUEUED_PER_TENANT,
    IdempotencyConflict,
    JobExpired,
    JobStore,
    QueueFull,
)
from oikko_email.jobs.workspace_access import WorkspaceAccess
from oikko_email.lists.report import MAX_ROWS
from oikko_email.verification.address import inspect_address
from oikko_email.verification.routing import (
    RETRYABLE_ROUTING,
    RoutingEvidence,
    RoutingStatus,
    make_lookup,
)
from oikko_email.workflow import assess_local

MAX_UPLOAD = 32 * 1024 * 1024


bearer = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)
UPLOAD_CONCURRENCY = 2


def extract_email_csv(content: bytearray, column: str) -> tuple[bytes, int]:
    """Persist only the chosen email column and preserve logical source rows."""
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("email",))
    count = 0
    for email in email_rows(content, column, MAX_ROWS):
        writer.writerow((email,))
        count += 1
    return output.getvalue().encode("utf-8"), count


def parse_tenants(value: str, *, allow_empty: bool = False) -> dict[str, str]:
    mapping = json.loads(value)
    if not isinstance(mapping, dict) or (not mapping and not allow_empty):
        raise ValueError("Configure a JSON mapping from token SHA-256 digests to tenants")
    if any(
        len(digest) != 64
        or any(char not in "0123456789abcdef" for char in digest)
        or not isinstance(tenant, str)
        or not 1 <= len(tenant) <= 128
        for digest, tenant in mapping.items()
    ):
        raise ValueError("Malformed token digest or tenant identifier")
    return mapping


def public(record: dict) -> dict:
    """Remove internal deduplication keys from customer-facing payloads."""
    return {key: value for key, value in record.items() if key != "normalized_email"}


def create_jobs_router(
    store: JobStore, tenants: dict[str, str], *, local_setup: bool = False
) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/jobs",
        tags=["Jobs"],
        responses={
            401: {"description": "Missing or invalid bearer token"},
            503: {
                "description": "Service unavailable or at capacity",
                "headers": {
                    "Retry-After": {
                        "schema": {"type": "integer"},
                        "description": "Delay in seconds when supplied",
                    },
                },
            },
        },
    )
    uploads = asyncio.Semaphore(UPLOAD_CONCURRENCY)
    retries = RetryStore(store)
    inspection = InspectionBudget()
    workspace = WorkspaceAccess(store)

    async def identity(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> str:
        token = credentials.credentials if credentials else ""
        digest = hashlib.sha256(token.encode()).hexdigest()
        for candidate, tenant in tenants.items():
            if secrets.compare_digest(digest, candidate):
                if not store.deployment.allows_tenant(tenant):
                    raise HTTPException(403, "Tenant is unavailable in this deployment region")
                request.state.actor = f"API token {candidate[:6]}"
                return tenant
        if local_setup and is_direct_loopback(request):
            if token:
                identity = await run_in_threadpool(workspace.token_identity, token)
                if identity:
                    return identity["tenant"]
            elif not request.headers.get("authorization") and can_read_session(request):
                if cookie_value(request) and request.method not in {"GET", "HEAD", "OPTIONS"}:
                    if not same_origin(request):
                        raise HTTPException(403, "Use the dashboard directly on localhost")
                identity = await run_in_threadpool(
                    workspace.session_identity, cookie_value(request)
                )
                if identity:
                    return identity["tenant"]
        raise HTTPException(401, "Authentication required", {"WWW-Authenticate": "Bearer"})

    def owned(tenant: str, job_id: UUID) -> dict:
        job = store.get_job(tenant, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return job

    def save(
        tenant: str, key: str, column: str, profile: str, content: bytearray, dns: bool
    ) -> dict:
        email_csv, count = extract_email_csv(content, column)
        digest = hashlib.sha256(profile.encode() + b"\0" + email_csv).hexdigest()
        if dns:
            digest = hashlib.sha256(f"dns:{digest}".encode()).hexdigest()
        return store.enqueue(
            tenant,
            key,
            digest,
            profile,
            email_csv,
            dns_requested=dns,
            submitted_rows=count,
            campaign_rules_version=PROFILES[profile].version,
        )

    router.include_router(create_bulk_routes(store, identity, uploads))
    router.include_router(create_pipeline_router(store, identity))

    @router.post(
        "",
        status_code=202,
        operation_id="createJob",
        response_model=JobMetadata,
        openapi_extra=CSV_REQUEST,
    )
    async def create_job(
        request: Request,
        response: Response,
        tenant: Annotated[str, Depends(identity)],
        key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
        email_column: Annotated[
            str, Query(min_length=1, max_length=128)
        ] = "Official Business Email",
        profile: str = "conservative",
        dns: bool = False,
    ) -> dict:
        if profile not in PROFILES:
            raise HTTPException(422, "Unknown campaign profile")
        require_csv(request)
        if uploads.locked():
            raise HTTPException(503, "Upload capacity reached", {"Retry-After": "2"})
        async with uploads:
            content = await read_bounded_body(request, MAX_UPLOAD)
            try:
                job = await run_in_threadpool(
                    save, tenant, key, email_column, profile, content, dns
                )
            except IdempotencyConflict:
                raise HTTPException(
                    409, "Idempotency key already used for another upload"
                ) from None
            except JobExpired:
                raise HTTPException(410, "Previous job expired; use a new request key") from None
            except QueueFull:
                raise HTTPException(
                    429, "Tenant job queue is full", {"Retry-After": "10"}
                ) from None
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
        response.headers["Location"] = f"/api/v1/jobs/{job['id']}"
        logger.info("verification_job_accepted job=%s state=%s", job["id"], job["state"])
        return job

    @router.get("", operation_id="listJobs", response_model=list[JobMetadata])
    def list_jobs(
        tenant: Annotated[str, Depends(identity)],
        size: Annotated[int, Query(ge=1, le=100)] = 25,
        page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    ) -> list[dict]:
        return store.list_jobs(tenant, size, page)

    @router.get("/profiles", dependencies=[Depends(identity)])
    def profiles() -> list[dict]:
        return [asdict(profile) for profile in PROFILES.values()]

    @router.get("/limits", operation_id="getLimits", response_model=Limits)
    def limits(tenant: Annotated[str, Depends(identity)]) -> dict:
        active = store.active_jobs(tenant)
        return {
            "max_active_jobs_per_tenant": MAX_QUEUED_PER_TENANT,
            "active_jobs_per_tenant": active,
            "remaining_active_jobs_per_tenant": max(0, MAX_QUEUED_PER_TENANT - active),
            "max_inflight_uploads_per_process": UPLOAD_CONCURRENCY,
            "inspection_concurrency_per_process": inspection.slots,
            "max_inspection_deadline_ms": inspection.maximum_ms,
            "max_legacy_upload_bytes": MAX_UPLOAD,
            "max_legacy_rows": MAX_ROWS,
            "max_bulk_rows": MAX_BULK_ROWS,
            "max_chunk_bytes": MAX_CHUNK_BYTES,
            "max_chunk_rows": MAX_CHUNK_ROWS,
            "max_page_size": 100,
        }

    @router.post(
        "/inspect",
        operation_id="inspectEmail",
        response_model=InspectionResult,
        openapi_extra=INSPECTION_REQUEST,
    )
    async def inspect(
        request: Request,
        tenant: Annotated[str, Depends(identity)],
        profile: str = "conservative",
        dns: bool = False,
        deadline_ms: Annotated[int | None, Query(ge=25, le=5000)] = None,
    ) -> dict:
        policy = PROFILES.get(profile)
        if policy is None:
            raise HTTPException(422, "Unknown campaign profile")
        deadline = inspection.deadline(request.state.request_started, deadline_ms)
        try:
            async with asyncio.timeout(max(0, deadline - monotonic())):
                payload = json.loads(await read_bounded_body(request, 4096))
        except TimeoutError:
            raise HTTPException(408, "Inspection deadline expired reading the request") from None
        except (UnicodeError, ValueError):
            raise HTTPException(422, "Expected a JSON object with an email string") from None
        email = payload.get("email") if isinstance(payload, dict) else None
        if not isinstance(email, str) or len(email) > 1024:
            raise HTTPException(422, "Expected an email string of up to 1024 characters")
        if any(0xD800 <= ord(char) <= 0xDFFF for char in email):
            raise HTTPException(422, "Email must contain valid Unicode")
        try:
            local = await inspection.run(
                deadline,
                lambda: assess_local(inspect_address(email), tenant_suppression(tenant), policy),
            )
        except InspectionBusy:
            raise HTTPException(503, "Inspection capacity reached", {"Retry-After": "1"}) from None
        except TimeoutError:
            raise HTTPException(
                503, "Local assessment exceeded its deadline", {"Retry-After": "1"}
            ) from None
        except (ValueError, OSError, csv.Error):
            raise HTTPException(503, "Tenant suppression policy unavailable") from None

        routing = None
        incomplete = None
        if dns and local.allows_routing:

            def check_route():
                return make_lookup(tenant=tenant, query_budget=deadline - monotonic())(
                    local.address.domain
                )

            try:
                routing = await inspection.run(deadline, check_route)
            except (TimeoutError, InspectionBusy) as error:
                routing = RoutingEvidence(RoutingStatus.BUDGET_EXHAUSTED)
                incomplete = (
                    "INSPECTION_CAPACITY"
                    if isinstance(error, InspectionBusy)
                    else "DEADLINE_EXCEEDED"
                )
            if isinstance(routing, RoutingEvidence) and routing.status in RETRYABLE_ROUTING:
                incomplete = incomplete or routing.status.value
        return {
            **asdict(local.address),
            **asdict(local.with_evidence(routing)),
            "inspection_partial": incomplete is not None,
            "inspection_incomplete_reason": incomplete,
        }

    @router.post(
        "/calibration",
        dependencies=[Depends(identity)],
        operation_id="evaluateScores",
        openapi_extra=CSV_REQUEST,
    )
    async def calibration(
        request: Request, threshold: Annotated[int, Query(ge=1, le=100)] = 30
    ) -> dict:
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/csv":
            raise HTTPException(415, "Send the calibration CSV as a text/csv request body")
        data = await read_bounded_body(request, 2 * 1024 * 1024)
        try:
            source = StringIO(data.decode("utf-8-sig"), newline="")
            return await run_in_threadpool(evaluate_scores, source, threshold)
        except UnicodeError:
            raise HTTPException(422, "Calibration CSV must be valid UTF-8") from None
        except (ValueError, csv.Error) as error:
            raise HTTPException(422, str(error)) from None

    @router.get("/{job_id}", operation_id="getJob", response_model=JobMetadata)
    def get_job(job_id: UUID, tenant: Annotated[str, Depends(identity)]) -> dict:
        return owned(tenant, job_id)

    @router.get("/{job_id}/callback", operation_id="getJobCallback", response_model=CallbackStatus)
    def callback(job_id: UUID, tenant: Annotated[str, Depends(identity)]) -> dict:
        owned(tenant, job_id)
        return {"event": store.callback_status(tenant, job_id)}

    @router.get(
        "/{job_id}/evidence", operation_id="getJobEvidence", response_model=JobEvidenceSummary
    )
    def evidence(job_id: UUID, tenant: Annotated[str, Depends(identity)]) -> dict:
        summary = store.evidence_summary(tenant, job_id)
        if summary is None:
            raise HTTPException(404, "Job not found")
        return summary

    @router.delete("/{job_id}", status_code=204, operation_id="deleteJob")
    def delete_job(job_id: UUID, tenant: Annotated[str, Depends(identity)]) -> Response:
        if not store.delete_job(tenant, job_id):
            raise HTTPException(404, "Job not found")
        return Response(status_code=204)

    @router.get("/{job_id}/results", operation_id="getJobResults", response_model=ResultPage)
    def results(
        job_id: UUID,
        tenant: Annotated[str, Depends(identity)],
        decision: Decision | None = None,
        after: Annotated[int, Query(ge=0, le=MAX_BULK_ROWS + 1)] = 0,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict:
        if owned(tenant, job_id)["state"] != "COMPLETED":
            raise HTTPException(409, "Job results are not available")
        rows = store.results(tenant, job_id, decision, after, size + 1)
        return {
            "rows": [public(row["payload"]) for row in rows[:size]],
            "next_after": rows[size - 1]["source_row"] if len(rows) > size else None,
        }

    @router.get("/{job_id}/rows/{source_row}", operation_id="getJobSourceRow")
    def source_record(
        job_id: UUID,
        source_row: Annotated[int, Path(ge=2, le=MAX_BULK_ROWS + 1)],
        tenant: Annotated[str, Depends(identity)],
    ) -> dict:
        record = store.result_at(tenant, job_id, source_row)
        if record is None:
            raise HTTPException(404, "No committed result for that source row")
        return public(record)

    @router.get("/{job_id}/retries")
    def list_retries(
        job_id: UUID,
        tenant: Annotated[str, Depends(identity)],
        after: UUID | None = None,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict:
        owned(tenant, job_id)
        rows = retries.list_for_job(tenant, job_id, after, size + 1)
        return {
            "rows": rows[:size],
            "next_after": rows[size - 1]["id"] if len(rows) > size else None,
        }

    @router.get("/{job_id}/retries/{retry_id}/events")
    def retry_events(
        job_id: UUID, retry_id: UUID, tenant: Annotated[str, Depends(identity)]
    ) -> list[dict]:
        events = retries.events(tenant, job_id, retry_id)
        if not events:
            raise HTTPException(404, "Retry not found")
        return events

    @router.post("/{job_id}/retries/{retry_id}/cancel", status_code=204)
    def cancel_retry(
        job_id: UUID, retry_id: UUID, tenant: Annotated[str, Depends(identity)]
    ) -> Response:
        owned(tenant, job_id)
        if not retries.cancel(tenant, job_id, retry_id):
            raise HTTPException(409, "Retry is no longer cancellable or does not exist")
        return Response(status_code=204)

    @router.get("/{job_id}/exports/{kind}")
    def export(
        job_id: UUID,
        kind: Literal["full", "targets", "review", "rejected"],
        tenant: Annotated[str, Depends(identity)],
    ) -> StreamingResponse:
        job = owned(tenant, job_id)
        if job["state"] != "COMPLETED":
            raise HTTPException(409, "Job results are not available")
        prefix = "oikko-synthetic" if job["mailbox_route"] == FIXTURE_ROUTE else "oikko"
        decision = {"full": None, "targets": "TARGET", "review": "REVIEW", "rejected": "REJECT"}[
            kind
        ]

        suppression = current_suppression(store, tenant, job_id)
        records = with_release(
            store.export(tenant, job_id, decision),
            suppression,
            job["mailbox_route"],
            targets_only=decision == "TARGET",
        )
        return job_csv(records, f"{prefix}-{kind}.csv")

    # Shared with the verifier and finder routes mounted under /api/v1.
    router.identity = identity
    return router
