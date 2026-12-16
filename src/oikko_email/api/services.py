"""HTTP API for the verifier, the finder and list jobs.

The same routes are mounted twice: under /api/v1 with bearer tokens for API and
MCP clients, and under /api/app/svc for the signed-in web app.
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from oikko_email.api.request_body import read_bounded_body
from oikko_email.finder.engine import PersonQuery
from oikko_email.ingest import IngestError, Mapping, detect_mapping, read_table
from oikko_email.pipeline.export import stream_csv
from oikko_email.pipeline.store import ListStore
from oikko_email.verification.address import inspect_address

MAX_IMPORT = 64 * 1024 * 1024
MAX_SYNC_VERIFY = 100
MAX_SYNC_FIND = 25
SYNC_TIMEOUT_S = 90


def _request_id() -> str:
    return "req_" + uuid4().hex


class VerifyIn(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    emails: list[str] | None = Field(default=None, max_length=MAX_SYNC_VERIFY)

    @model_validator(mode="after")
    def one_of(self):
        if bool(self.email) == bool(self.emails):
            raise ValueError("Send either email or emails")
        return self


class ExtraIn(BaseModel):
    title: str = Field(default="", max_length=200)
    country: str = Field(default="", max_length=60)
    linkedin_url: str | None = Field(default=None, max_length=500)
    phone: str = Field(default="", max_length=60)
    company_size: str = Field(default="", max_length=40)
    industry: str = Field(default="", max_length=80)


class PersonIn(BaseModel):
    """Spec 2.1 request; `domain`/`company` are accepted as short names."""

    full_name: str | None = Field(default="", max_length=200)
    first_name: str | None = Field(default="", max_length=100)
    middle_name: str | None = Field(default="", max_length=100)
    last_name: str | None = Field(default="", max_length=100)
    alias: str | None = Field(default="", max_length=100)
    company_domain: str | None = Field(default="", max_length=253)
    domain: str | None = Field(default="", max_length=253)
    website: str | None = Field(default="", max_length=500)
    company_name: str | None = Field(default="", max_length=200)
    company: str | None = Field(default="", max_length=200)
    email: str | None = Field(default="", max_length=320)
    extra: ExtraIn = Field(default_factory=ExtraIn)

    def query(self) -> PersonQuery:
        return PersonQuery(
            full_name=self.full_name or "",
            first_name=self.first_name or "",
            last_name=self.last_name or "",
            middle_name=self.middle_name or "",
            alias=self.alias or "",
            domain=self.company_domain or self.domain or "",
            website=self.website or "",
            company=self.company_name or self.company or "",
            email=self.email or "",
            extra={k: v for k, v in self.extra.model_dump().items() if v},
        )


class FindIn(BaseModel):
    person: PersonIn | None = None
    people: list[PersonIn] | None = Field(default=None, max_length=MAX_SYNC_FIND)

    @model_validator(mode="after")
    def one_of(self):
        if bool(self.person) == bool(self.people):
            raise ValueError("Send either person or people")
        return self


class JobIn(BaseModel):
    import_id: UUID
    job_type: Literal["verify", "find", "find_missing"]
    mapping: dict[str, int | str | None] | None = None
    name: str = Field(default="", max_length=160)


class BouncesIn(BaseModel):
    emails: list[str] = Field(min_length=1, max_length=10_000)


def create_services_router(
    services, tenant_of: Callable, *, prefix: str, tags: list[str] | None = None
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=tags or ["Finder and verifier"])
    Tenant = Annotated[str, Depends(tenant_of)]

    def lists() -> ListStore:
        if services.store is None:
            raise HTTPException(503, "List jobs need the PostgreSQL job database")
        return ListStore(services.store)

    async def threaded(function, *args):
        try:
            return await asyncio.wait_for(run_in_threadpool(function, *args), SYNC_TIMEOUT_S)
        except TimeoutError:
            raise HTTPException(504, "Verification took too long; use a list job") from None

    # ----- verifier ----------------------------------------------------------

    @router.post("/verify", operation_id="verifyEmails")
    async def verify(body: VerifyIn, tenant: Tenant) -> dict:
        emails = [body.email] if body.email else list(body.emails)
        results = await threaded(services.verifier(tenant).verify_many, emails)
        if meter := services.usage():
            await run_in_threadpool(meter.add, tenant, "verifications", len(results))
            billable = sum(1 for result in results if result.billable)
            await run_in_threadpool(meter.add, tenant, "billable", billable)
        payload = [{**result.to_dict(), "request_id": _request_id()} for result in results]
        return (
            {"mode": services.mode, "result": payload[0]}
            if body.email
            else {
                "mode": services.mode,
                "results": payload,
            }
        )

    @router.get("/domains/{domain}", operation_id="checkDomain")
    async def domain(domain: str, tenant: Tenant) -> dict:
        parsed = inspect_address(f"probe@{domain.strip()}")
        if parsed.domain is None:
            raise HTTPException(422, "Invalid domain")
        facts = await threaded(services.verifier(tenant).domain_facts, parsed.domain)
        payload = asdict(facts)
        payload["steps"] = [{**asdict(step), "outcome": step.outcome.value} for step in facts.steps]
        return payload

    @router.post("/bounces", operation_id="recordBounces")
    async def bounces(body: BouncesIn, tenant: Tenant) -> dict:
        if services.store is None:
            raise HTTPException(503, "Bounce feedback needs the job database")
        from oikko_email.saas.verifier_store import PostgresVerifierCache

        normalized = [
            address.normalized.lower()
            for address in map(inspect_address, body.emails)
            if address.normalized
        ]
        added = await run_in_threadpool(
            PostgresVerifierCache(services.store, tenant).add_bounces, normalized, "api"
        )
        return {"recorded": added, "ignored": len(body.emails) - len(normalized)}

    # ----- finder ------------------------------------------------------------

    @router.post("/find", operation_id="findEmails")
    async def find(body: FindIn, tenant: Tenant) -> dict:
        people = [body.person] if body.person else list(body.people)
        queries = [person.query() for person in people]
        finder = services.finder(tenant)
        results = await threaded(finder.find_many, queries)
        if meter := services.usage():
            await run_in_threadpool(meter.add, tenant, "finds_attempted", len(results))
            found = sum(1 for result in results if result.status == "valid")
            await run_in_threadpool(meter.add, tenant, "finds_valid", found)
            billable = sum(1 for result in results if result.billable)
            await run_in_threadpool(meter.add, tenant, "billable", billable)
        payload = [{**result.to_dict(), "request_id": _request_id()} for result in results]
        return (
            {"mode": services.mode, "result": payload[0]}
            if body.person
            else {
                "mode": services.mode,
                "results": payload,
            }
        )

    # ----- imports and list jobs -------------------------------------------

    @router.post("/imports", status_code=201, operation_id="createImport")
    async def create_import(
        request: Request,
        tenant: Tenant,
        filename: Annotated[str, Query(max_length=255)] = "",
    ) -> dict:
        content = bytes(await read_bounded_body(request, MAX_IMPORT))
        try:
            table = await run_in_threadpool(read_table, content, filename)
        except IngestError as error:
            raise HTTPException(422, str(error)) from None
        mapping = detect_mapping(table)
        created = await run_in_threadpool(
            lists().create_import, tenant, filename, table, mapping, content
        )
        return {
            "import_id": created["id"],
            "filename": filename,
            "format": table.format,
            "encoding": table.encoding,
            "has_header": table.has_header,
            "columns": table.columns,
            "rows": len(table.rows),
            "preview": table.preview(20),
            "mapping": mapping.to_dict(table.columns),
            "warnings": table.warnings,
        }

    @router.post("/list-jobs", status_code=201, operation_id="createListJob")
    async def create_job(body: JobIn, tenant: Tenant) -> dict:
        store = lists()
        imported = await run_in_threadpool(store.get_import, tenant, body.import_id)
        if imported is None:
            raise HTTPException(404, "Import not found")
        columns = imported["columns"]
        if body.mapping is not None:
            try:
                mapping = Mapping.from_columns(columns, body.mapping)
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
        else:
            stored = imported["mapping"]["fields"]
            mapping = Mapping.from_columns(
                columns, {k: (v["index"] if v else None) for k, v in stored.items()}
            )
        if body.job_type == "verify" and not mapping.can_verify:
            raise HTTPException(422, "Map an email column to verify")
        if body.job_type == "find" and not mapping.can_find:
            raise HTTPException(
                422, "Map a person name and a company domain, website or work email to find"
            )
        if body.job_type == "find_missing" and not (mapping.can_find and mapping.can_verify):
            raise HTTPException(422, "Map email, person name and company columns")
        name = body.name or imported["filename"] or "Untitled list"
        return await run_in_threadpool(
            store.create_job,
            tenant,
            body.import_id,
            body.job_type,
            mapping.fields,
            imported["row_count"],
            name,
        )

    @router.get("/list-jobs", operation_id="listListJobs")
    async def list_jobs(tenant: Tenant) -> list[dict]:
        return await run_in_threadpool(lists().list_jobs, tenant)

    async def owned(tenant: str, job_id: UUID) -> dict:
        job = await run_in_threadpool(lists().get_job, tenant, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return job

    @router.get("/list-jobs/{job_id}", operation_id="getListJob")
    async def get_job(job_id: UUID, tenant: Tenant) -> dict:
        return await owned(tenant, job_id)

    @router.get("/list-jobs/{job_id}/events", operation_id="streamListJob")
    async def events(job_id: UUID, tenant: Tenant, request: Request) -> StreamingResponse:
        await owned(tenant, job_id)

        async def stream():
            last = None
            for _ in range(3600):
                if await request.is_disconnected():
                    return
                job = await run_in_threadpool(lists().get_job, tenant, job_id)
                if job is None:
                    return
                snapshot = json.dumps(job, default=str)
                if snapshot != last:
                    yield f"event: progress\ndata: {snapshot}\n\n"
                    last = snapshot
                if job["status"] in {"completed", "failed", "cancelled"}:
                    yield "event: done\ndata: {}\n\n"
                    return
                await asyncio.sleep(1)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @router.get("/list-jobs/{job_id}/rows", operation_id="getListJobRows")
    async def rows(
        job_id: UUID,
        tenant: Tenant,
        status: Annotated[str | None, Query(max_length=200)] = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> dict:
        job = await owned(tenant, job_id)
        items = await run_in_threadpool(
            lambda: lists().rows(tenant, job_id, status=status, offset=offset, limit=limit)
        )
        return {"job_id": job["id"], "offset": offset, "limit": limit, "rows": items}

    @router.get("/list-jobs/{job_id}/export", operation_id="exportListJob")
    async def export(
        job_id: UUID,
        tenant: Tenant,
        status: Annotated[str | None, Query(max_length=200)] = None,
    ) -> StreamingResponse:
        job = await owned(tenant, job_id)
        store = lists()
        imported = await run_in_threadpool(
            store.get_import, tenant, UUID(job["import_id"]), content=True
        )
        table = await run_in_threadpool(read_table, bytes(imported["content"]))

        def results():
            offset = 0
            while True:
                batch = store.rows(tenant, job_id, status=status, offset=offset, limit=500)
                if not batch:
                    return
                for row in batch:
                    yield row["row_no"], row["result"]
                offset += len(batch)

        suffix = f"-{status.replace(',', '-')}" if status else ""
        filename = f"oikko-{job['job_type']}-{job['id'][:8]}{suffix}.csv"
        return StreamingResponse(
            stream_csv(table.columns, table.rows, results(), job["job_type"]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.post("/list-jobs/{job_id}/cancel", status_code=204, operation_id="cancelListJob")
    async def cancel(job_id: UUID, tenant: Tenant) -> None:
        await owned(tenant, job_id)
        if not await run_in_threadpool(lists().cancel, tenant, job_id):
            raise HTTPException(409, "The job is no longer running")

    @router.delete("/list-jobs/{job_id}", status_code=204, operation_id="deleteListJob")
    async def delete(job_id: UUID, tenant: Tenant) -> None:
        if not await run_in_threadpool(lists().delete, tenant, job_id):
            raise HTTPException(404, "Job not found")

    # ----- system ------------------------------------------------------------

    @router.get("/probe/health", operation_id="probeHealth")
    async def health(tenant: Tenant) -> dict:
        report = await run_in_threadpool(services.health)
        return {
            "mode": services.mode,
            "ready": report.ready,
            "summary": report.summary,
            "checks": [asdict(check) for check in report.checks],
            "open_circuits": services.pacer.open_circuits(),
        }

    @router.get("/usage", operation_id="getUsage")
    async def usage(tenant: Tenant, days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict:
        meter = services.usage()
        if meter is None:
            return {"days": days, "totals": {}, "daily": []}
        return await run_in_threadpool(meter.summary, tenant, days)

    return router
