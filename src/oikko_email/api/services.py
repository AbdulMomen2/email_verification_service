"""HTTP API for the verifier, the finder and list jobs.

The same routes are mounted twice: under /api/v1 with bearer tokens for API and
MCP clients, and under /api/app/svc for the signed-in web app.
"""

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from oikko_email import settings
from oikko_email.api.request_body import read_bounded_body
from oikko_email.finder.engine import PersonQuery
from oikko_email.ingest import IngestError, Mapping, detect_mapping, read_table
from oikko_email.pipeline.export import csv_lines, stream_csv
from oikko_email.pipeline.lookups import new_request_id
from oikko_email.pipeline.store import ListRefused, ListStore
from oikko_email.pipeline.summary import summarize
from oikko_email.saas.audit_store import ACTIONS, AuditStore
from oikko_email.saas.credit_store import CreditStore, NoCredits
from oikko_email.saas.health_store import HealthStore
from oikko_email.saas.idempotency import idempotent_route
from oikko_email.saas.learning_store import OutcomeStore, read_report
from oikko_email.saas.limits_store import LimitReached, LimitStore
from oikko_email.saas.outcomes import OutcomeFileError
from oikko_email.saas.pacing_store import EgressStore
from oikko_email.saas.result_filter import ResultFilter
from oikko_email.saas.suppression_store import SuppressionStore, normalize
from oikko_email.saas.verification_store import AttemptStore, claim_task
from oikko_email.saas.webhook_store import WebhookError, WebhookStore, check_url, public_address
from oikko_email.verification.address import inspect_address

MAX_IMPORT = 64 * 1024 * 1024
MAX_SYNC_VERIFY = 100
MAX_SYNC_FIND = 25
SYNC_TIMEOUT_S = 90


class FreshnessIn(BaseModel):
    """Spec CACHE-2: how old a cached verdict may be before it is checked again."""

    max_age_days: float | None = Field(default=None, ge=0, le=365)
    pre_send: bool = Field(
        default=False, description="Re-check verdicts older than the pre-send window (7 days)."
    )

    def freshness(self) -> float | None:
        ages = [self.max_age_days] if self.max_age_days is not None else []
        if self.pre_send:
            ages.append(settings.get("cache_ttl_days.pre_send_revalidate"))
        return min(ages) if ages else None


class VerifyIn(FreshnessIn):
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


class WebhookIn(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


class PlanIn(FreshnessIn):
    """What to do with an upload."""

    job_type: Literal["verify", "find", "find_missing"] = Field(
        default="find_missing",
        description="`find_missing` is the normal job: verify the emails that are there,"
        " find the missing ones, and replace the invalid ones.",
    )
    ignore_emails: bool = Field(
        default=False, description="Do not use the emails in the file; find every address."
    )
    mapping: dict[str, int | str | None] | None = None


class JobIn(PlanIn):
    import_id: UUID
    name: str = Field(default="", max_length=160)


class JobPatch(BaseModel):
    name: str = Field(min_length=1, max_length=160)


Kind = Literal["verify", "find"]


class FilterIn(BaseModel):
    """The same filters in a query string and in a request body."""

    status: str = Field(default="", max_length=200)
    provider: str = Field(default="", max_length=400)
    gateway: str = Field(default="", max_length=400)
    days: int | None = Field(default=None, ge=1, le=3650, description="Checked within N days")
    q: str = Field(default="", max_length=200)

    def to_filter(self) -> ResultFilter:
        return ResultFilter(self.status, self.provider, self.gateway, self.days, self.q)

    def keeps(self, status: str) -> bool:
        """A row suppressed since the check no longer has the status asked for."""
        return not self.status or status in self.status.split(",")


class LookupPageIn(FilterIn):
    kind: Kind
    sort: str = Field(default="-checked", max_length=40)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=200)


class LookupExportIn(FilterIn):
    kind: Kind
    ids: str | None = Field(default=None, max_length=20_000)


class RowPageIn(FilterIn):
    sort: str = Field(default="row", max_length=40)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=500)


class RowExportIn(FilterIn):
    rows: str | None = Field(default=None, max_length=20_000, pattern=r"^\d{1,9}(,\d{1,9})*$")


class LookupSelection(BaseModel):
    """Chosen lookups, or everything of one kind that matches a filter."""

    ids: list[str] | None = Field(default=None, min_length=1, max_length=500)
    kind: Kind | None = None
    matching: FilterIn | None = None

    @model_validator(mode="after")
    def one_of(self):
        if bool(self.ids) == bool(self.matching):
            raise ValueError("Send either ids or matching")
        if self.matching and not self.kind:
            raise ValueError("Send kind with matching")
        return self


class RowSelection(BaseModel):
    """Chosen rows of a list, or every row that matches a filter."""

    rows: list[int] | None = Field(default=None, min_length=1, max_length=500)
    matching: FilterIn | None = None

    @model_validator(mode="after")
    def one_of(self):
        if bool(self.rows) == bool(self.matching):
            raise ValueError("Send either rows or matching")
        return self


class BouncesIn(BaseModel):
    emails: list[str] = Field(min_length=1, max_length=10_000)


class SuppressIn(BaseModel):
    emails: list[str] = Field(min_length=1, max_length=10_000)
    reason: Literal["opt_out", "complaint", "spam_trap", "data_request"]


class HistoryIn(BaseModel):
    """The address goes in the body so it never reaches access logs."""

    email: str = Field(max_length=320)
    limit: int = Field(default=50, ge=1, le=200)


def create_services_router(
    services, tenant_of: Callable, *, prefix: str, tags: list[str] | None = None
) -> APIRouter:
    router = APIRouter(
        prefix=prefix,
        tags=tags or ["Finder and verifier"],
        route_class=idempotent_route(lambda: services.store),
    )
    Tenant = Annotated[str, Depends(tenant_of)]

    def recorder(request: Request, tenant: Tenant) -> Callable:
        """Writes to the workspace's activity log on behalf of whoever sent the request."""

        def record(action: str, target: str = "", count: int | None = None) -> None:
            if services.store is not None:
                actor = getattr(request.state, "actor", "API")
                AuditStore(services.store, tenant).add(actor, action, target, count)

        return record

    Audit = Annotated[Callable, Depends(recorder)]

    def lists() -> ListStore:
        if services.store is None:
            raise HTTPException(503, "List jobs need the PostgreSQL job database")
        return ListStore(services.store)

    async def threaded(function, *args):
        try:
            return await asyncio.wait_for(run_in_threadpool(function, *args), SYNC_TIMEOUT_S)
        except TimeoutError:
            raise HTTPException(504, "Verification took too long; use a list job") from None

    async def spend(function, *args):
        """Run something that can cost credits; none left is 402, not an error."""
        try:
            return await threaded(function, *args)
        except NoCredits as shortage:
            raise HTTPException(402, str(shortage)) from None
        except LimitReached as limit:
            raise HTTPException(429, str(limit)) from None

    async def need_credits(tenant: str) -> None:
        credits = await run_in_threadpool(CreditStore(services.store, tenant).balance)
        if credits["enforced"] and not credits["balance"]:
            raise HTTPException(402, str(NoCredits(1, 0)))

    def database() -> None:
        if services.store is None:
            raise HTTPException(503, "This needs the PostgreSQL job database")

    # ----- verifier ----------------------------------------------------------

    @router.post("/verify", operation_id="verifyEmails")
    async def verify(body: VerifyIn, tenant: Tenant) -> dict:
        """One address answers within the time budget; `final: false` means the check goes
        on and `GET /lookups/{request_id}` returns the answer."""
        max_age = body.freshness()
        if services.store is None:
            emails = [body.email] if body.email else list(body.emails)
            found = await threaded(
                lambda: services.verifier(tenant).verify_many(emails, max_age_days=max_age)
            )
            payload = [{**r.to_dict(), "request_id": new_request_id()} for r in found]
        elif body.email:
            payload = [await spend(services.lookups().verify, tenant, body.email, max_age)]
        else:
            payload = await spend(services.lookups().verify_many, tenant, body.emails, max_age)
        if meter := services.usage():
            await run_in_threadpool(meter.add, tenant, "verifications", len(payload))
            billable = sum(1 for result in payload if result["billable"])
            await run_in_threadpool(meter.add, tenant, "credits", billable)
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
    async def bounces(body: BouncesIn, tenant: Tenant, audit: Audit) -> dict:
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
        await run_in_threadpool(audit, "bounces_reported", "", added)
        return {"recorded": added, "ignored": len(body.emails) - len(normalized)}

    @router.post("/outcomes", operation_id="reportOutcomes")
    async def outcomes(
        request: Request,
        tenant: Tenant,
        audit: Audit,
        filename: Annotated[str, Query(max_length=255)] = "",
        all_bounced: Annotated[
            bool, Query(description="The file only lists bounced addresses")
        ] = False,
    ) -> dict:
        """What happened to messages you sent: a file from the sending tool, or a JSON list of
        events, with at least `email` and `event`. Bounced addresses become invalid here, and
        people who unsubscribed or complained are blocked in this workspace."""
        database()
        content = bytes(await read_bounded_body(request, MAX_IMPORT))
        try:
            events = await run_in_threadpool(read_report, content, filename, all_bounced)
        except (IngestError, OutcomeFileError) as error:
            raise HTTPException(422, str(error)) from None
        if not events:
            raise HTTPException(422, "No bounces or deliveries were found in this file")
        done = await run_in_threadpool(OutcomeStore(services.store, tenant).add, events)
        await run_in_threadpool(audit, "send_results_added", "", done["addresses"])
        return done

    @router.get("/outcomes", operation_id="getOutcomes")
    async def outcome_summary(tenant: Tenant) -> dict:
        """Bounce rate per kind of answer, from the reports of this workspace."""
        database()
        return {"answers": await run_in_threadpool(OutcomeStore(services.store, tenant).summary)}

    def all_lookups(tenant: str, kind: str | None, filters: FilterIn, ids: list[str] | None):
        offset = 0
        while batch := services.lookups().search(
            tenant, kind, filters=filters.to_filter(), ids=ids, offset=offset, limit=500
        )["lookups"]:
            yield from (item for item in batch if filters.keeps(item["result"]["status"]))
            offset += len(batch)

    def all_rows(tenant: str, job_id: UUID, filters: FilterIn, numbers: list[int] | None):
        offset = 0
        while batch := lists().rows(
            tenant,
            job_id,
            filters=filters.to_filter(),
            row_numbers=numbers,
            offset=offset,
            limit=500,
        ):
            yield from (row for row in batch if filters.keeps(row["status"]))
            offset += len(batch)

    def block(tenant: str, results) -> dict:
        """Put result addresses on the workspace's own list."""
        from oikko_email.saas.store import AppStore

        emails = dict.fromkeys(
            address
            for result in results
            if (address := result.get("normalized") or result.get("email")) and "@" in address
        )
        return AppStore(services.store).add_suppressions(
            tenant, None, [("EMAIL", email, "") for email in emails], "results"
        )

    async def sorted_page(function):
        try:
            return await run_in_threadpool(function)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @router.get("/lookups", operation_id="listLookups")
    async def list_lookups(tenant: Tenant, page: Annotated[LookupPageIn, Query()]) -> dict:
        """The workspace's single lookups, newest first unless sorted otherwise."""
        database()
        return await sorted_page(
            lambda: services.lookups().search(
                tenant,
                page.kind,
                filters=page.to_filter(),
                sort=page.sort,
                offset=page.offset,
                limit=page.limit,
            )
        )

    @router.get("/lookups/facets", operation_id="countLookups")
    async def lookup_facets(tenant: Tenant, page: Annotated[LookupPageIn, Query()]) -> dict:
        """How many lookups each status, provider and gateway has."""
        database()
        return await run_in_threadpool(
            services.lookups().store.facets, tenant, page.kind, page.to_filter()
        )

    @router.get("/lookups/export", operation_id="exportLookups")
    async def export_lookups(
        tenant: Tenant, query: Annotated[LookupExportIn, Query()], audit: Audit
    ) -> StreamingResponse:
        database()
        columns = (
            ["email"]
            if query.kind == "verify"
            else ["full_name", "first_name", "last_name", "domain", "website", "company"]
        )
        ids = query.ids.split(",") if query.ids else None
        found = await run_in_threadpool(lambda: list(all_lookups(tenant, query.kind, query, ids)))
        target = "Email checks" if query.kind == "verify" else "Email searches"
        await run_in_threadpool(audit, "results_exported", target, len(found))
        table = [[item["query"].get(column, "") for column in columns] for item in found]
        results = ((index, item["result"]) for index, item in enumerate(found))
        return StreamingResponse(
            stream_csv(columns, table, results, query.kind),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="oikko-{query.kind}.csv"'},
        )

    @router.post("/lookups/delete", operation_id="deleteLookups")
    async def delete_lookups(body: LookupSelection, tenant: Tenant, audit: Audit) -> dict:
        database()
        filters = (body.matching or FilterIn()).to_filter()
        deleted = await run_in_threadpool(
            services.lookups().store.delete, tenant, body.kind, filters, body.ids
        )
        await run_in_threadpool(audit, "results_deleted", "", deleted)
        return {"deleted": deleted}

    @router.post("/lookups/block", operation_id="blockLookups")
    async def block_lookups(body: LookupSelection, tenant: Tenant, audit: Audit) -> dict:
        """Add the addresses of these results to the workspace's blocked list."""
        database()
        chosen = all_lookups(tenant, body.kind, body.matching or FilterIn(), body.ids)
        done = await run_in_threadpool(lambda: block(tenant, (i["result"] for i in chosen)))
        await run_in_threadpool(audit, "addresses_blocked", "", done["added"])
        return done

    @router.get("/lookups/{request_id}", operation_id="getLookup")
    async def lookup(request_id: str, tenant: Tenant) -> dict:
        """The latest answer of a lookup: pending, done or failed."""
        database()
        found = await run_in_threadpool(services.lookups().get, tenant, request_id)
        if found is None:
            raise HTTPException(404, "Lookup not found; it was deleted or has expired")
        return found

    @router.post("/verify/history", operation_id="getVerificationHistory")
    async def history(body: HistoryIn, tenant: Tenant) -> dict:
        """Every mailbox probe made for this address, newest first."""
        database()
        address = normalize(body.email)
        if address is None:
            raise HTTPException(422, "Invalid email address")
        attempts = await run_in_threadpool(
            AttemptStore(services.store, tenant).for_email, address, body.limit
        )
        return {"email": address, "attempts": attempts}

    @router.post("/suppressions", operation_id="suppressEmails")
    async def suppress(body: SuppressIn, tenant: Tenant, audit: Audit) -> dict:
        """Opt-outs, complaints and spam traps: never verified, found or exported again,
        in any workspace. Only a salted hash is stored."""
        database()
        done = await run_in_threadpool(
            SuppressionStore(services.store).add, body.emails, body.reason, f"api:{tenant}"
        )
        await run_in_threadpool(audit, "opt_outs_added", body.reason, done["added"])
        return done

    # ----- finder ------------------------------------------------------------

    @router.post("/find", operation_id="findEmails")
    async def find(body: FindIn, tenant: Tenant) -> dict:
        people = [body.person] if body.person else list(body.people)
        queries = [person.query() for person in people]
        if services.store is None:
            found = await threaded(services.finder(tenant).find_many, queries)
            payload = [{**r.to_dict(), "request_id": new_request_id()} for r in found]
        elif body.person:
            payload = [await spend(services.lookups().find, tenant, queries[0])]
        else:
            payload = await spend(services.lookups().find_many, tenant, queries)
        if meter := services.usage():
            await run_in_threadpool(meter.add, tenant, "finds_attempted", len(payload))
            found = sum(1 for result in payload if result["status"] == "valid")
            await run_in_threadpool(meter.add, tenant, "finds_valid", found)
            billable = sum(1 for result in payload if result["billable"])
            await run_in_threadpool(meter.add, tenant, "credits", billable)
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

    def chosen(imported: dict, body: PlanIn) -> Mapping:
        """The columns to use, or 422 when the job cannot be done with them."""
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
        if body.ignore_emails and mapping.can_find:
            mapping.fields["email"] = None
        if body.job_type == "find_missing" and not (mapping.can_find or mapping.can_verify):
            raise HTTPException(
                422,
                "Choose an email column, or a name column and a company, website or domain column",
            )
        return mapping

    @router.post("/imports/{import_id}/summary", operation_id="summarizeImport")
    async def import_summary(import_id: UUID, body: PlanIn, tenant: Tenant) -> dict:
        """What a list would cost at most, what is in it, and when it would be done."""
        imported = await run_in_threadpool(
            lambda: lists().get_import(tenant, import_id, content=True)
        )
        if imported is None:
            raise HTTPException(404, "Import not found")
        mapping = chosen(imported, body)
        found = await run_in_threadpool(
            summarize, services.store, tenant, bytes(imported["content"]), mapping, body.job_type
        )
        estimate = await run_in_threadpool(
            services.estimator().for_new, tenant, found["leads"], found["to_check"]
        )
        return {**found, "estimate": estimate if found["to_check"] else None}

    @router.post("/list-jobs", status_code=201, operation_id="createListJob")
    async def create_job(body: JobIn, tenant: Tenant, audit: Audit) -> dict:
        store = lists()
        imported = await run_in_threadpool(store.get_import, tenant, body.import_id)
        if imported is None:
            raise HTTPException(404, "Import not found")
        mapping = chosen(imported, body)
        await need_credits(tenant)
        name = body.name or imported["filename"] or "Untitled list"
        job = await spend(
            store.create_job,
            tenant,
            body.import_id,
            body.job_type,
            mapping.fields,
            imported["row_count"],
            name,
            {"max_age_days": max_age} if (max_age := body.freshness()) is not None else {},
        )
        await run_in_threadpool(audit, "list_created", job["name"], job["total"])
        return job

    @router.get("/list-jobs", operation_id="listListJobs")
    async def list_jobs(tenant: Tenant) -> list[dict]:
        return await run_in_threadpool(lists().list_jobs, tenant)

    def with_estimate(tenant: str, job: dict) -> dict:
        going = job["status"] in {"queued", "running"}
        estimate = services.estimator().for_list(tenant, job["id"]) if going else None
        return {**job, "estimate": estimate}

    async def owned(tenant: str, job_id: UUID) -> dict:
        job = await run_in_threadpool(lists().get_job, tenant, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return await run_in_threadpool(with_estimate, tenant, job)

    @router.get("/list-jobs/{job_id}", operation_id="getListJob")
    async def get_job(job_id: UUID, tenant: Tenant) -> dict:
        return await owned(tenant, job_id)

    @router.patch("/list-jobs/{job_id}", operation_id="renameListJob")
    async def rename_job(job_id: UUID, body: JobPatch, tenant: Tenant, audit: Audit) -> dict:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Enter a name")
        await run_in_threadpool(lists().rename, tenant, job_id, name)
        job = await owned(tenant, job_id)
        await run_in_threadpool(audit, "list_renamed", name)
        return job

    @router.post("/list-jobs/{job_id}/resume", operation_id="resumeListJob")
    async def resume_job(job_id: UUID, tenant: Tenant, audit: Audit) -> dict:
        """Continue a stopped or failed list, or check its unknown rows again."""
        await owned(tenant, job_id)
        await need_credits(tenant)
        try:
            status = await run_in_threadpool(lists().resume, tenant, job_id)
        except ListRefused as refused:
            raise HTTPException(409, str(refused)) from None
        if status is None:
            raise HTTPException(409, "Every row in this list already has a final result")
        job = await owned(tenant, job_id)
        await run_in_threadpool(audit, "list_resumed", job["name"])
        return job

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
                job = await run_in_threadpool(with_estimate, tenant, job)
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
    async def rows(job_id: UUID, tenant: Tenant, page: Annotated[RowPageIn, Query()]) -> dict:
        job = await owned(tenant, job_id)
        items = await sorted_page(
            lambda: lists().rows(
                tenant,
                job_id,
                filters=page.to_filter(),
                sort=page.sort,
                offset=page.offset,
                limit=page.limit,
            )
        )
        return {
            "job_id": job["id"],
            "offset": page.offset,
            "limit": page.limit,
            "total": await run_in_threadpool(lists().count_rows, tenant, job_id, page.to_filter()),
            "rows": items,
        }

    @router.get("/list-jobs/{job_id}/facets", operation_id="countListJobRows")
    async def row_facets(job_id: UUID, tenant: Tenant, page: Annotated[RowPageIn, Query()]) -> dict:
        """How many rows each status, provider and gateway has."""
        await owned(tenant, job_id)
        return await run_in_threadpool(lists().facets, tenant, job_id, page.to_filter())

    @router.post("/list-jobs/{job_id}/block", operation_id="blockListJobRows")
    async def block_rows(job_id: UUID, body: RowSelection, tenant: Tenant, audit: Audit) -> dict:
        """Add the addresses of these rows to the workspace's blocked list."""
        job = await owned(tenant, job_id)
        chosen = all_rows(tenant, job_id, body.matching or FilterIn(), body.rows)
        done = await run_in_threadpool(lambda: block(tenant, (row["result"] for row in chosen)))
        await run_in_threadpool(audit, "addresses_blocked", job["name"], done["added"])
        return done

    @router.get("/list-jobs/{job_id}/export", operation_id="exportListJob")
    async def export(
        job_id: UUID, tenant: Tenant, query: Annotated[RowExportIn, Query()], audit: Audit
    ) -> StreamingResponse:
        job = await owned(tenant, job_id)
        numbers = [int(number) for number in query.rows.split(",")] if query.rows else None
        imported = await run_in_threadpool(
            lists().get_import, tenant, UUID(job["import_id"]), content=True
        )
        table = await run_in_threadpool(read_table, bytes(imported["content"]))
        results = (
            (row["row_no"], row["result"]) for row in all_rows(tenant, job_id, query, numbers)
        )
        exported = (
            len(numbers)
            if numbers
            else await run_in_threadpool(lists().count_rows, tenant, job_id, query.to_filter())
        )
        await run_in_threadpool(audit, "list_exported", job["name"], exported)
        suffix = "-" + re.sub(r"[^a-z_]+", "-", query.status) if query.status else ""
        filename = f"oikko-{job['job_type']}-{job['id'][:8]}{suffix}.csv"
        return StreamingResponse(
            stream_csv(table.columns, table.rows, results, job["job_type"]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.post("/list-jobs/{job_id}/cancel", status_code=204, operation_id="cancelListJob")
    async def cancel(job_id: UUID, tenant: Tenant, audit: Audit) -> None:
        job = await owned(tenant, job_id)
        if not await run_in_threadpool(lists().cancel, tenant, job_id):
            raise HTTPException(409, "The job is no longer running")
        await run_in_threadpool(audit, "list_stopped", job["name"])

    @router.delete("/list-jobs/{job_id}", status_code=204, operation_id="deleteListJob")
    async def delete(job_id: UUID, tenant: Tenant, audit: Audit) -> None:
        job = await owned(tenant, job_id)
        if not await run_in_threadpool(lists().delete, tenant, job_id):
            raise HTTPException(404, "Job not found")
        await run_in_threadpool(audit, "list_deleted", job["name"], job["processed"])

    # ----- system ------------------------------------------------------------

    @router.get("/probe/health", operation_id="probeHealth")
    async def health(tenant: Tenant) -> dict:
        report = await run_in_threadpool(services.health)
        return {
            "mode": services.mode,
            "ready": report.ready,
            "summary": report.summary,
            "checks": [asdict(check) for check in report.checks],
            "open_circuits": await run_in_threadpool(services.pacer.open_circuits),
            "addresses": await run_in_threadpool(EgressStore(services.store).all)
            if services.store is not None and services.mode == "live"
            else [],
            "canaries": await run_in_threadpool(services.canaries().all)
            if services.store is not None
            else [],
        }

    @router.get("/probe/runs", operation_id="listHealthRuns")
    async def health_runs(tenant: Tenant, days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict:
        """Mail health over time: the score of each run and what changed."""
        database()
        return await run_in_threadpool(HealthStore(services.store).history, services.mode, days)

    @router.post("/probe/runs", status_code=201, operation_id="runHealthCheck")
    async def run_health_now(tenant: Tenant, audit: Audit) -> dict:
        """Run every check now. The checks are shared by all workspaces on this server."""
        from oikko_email.pipeline.maintenance import run_health

        database()
        if not await run_in_threadpool(claim_task, services.store, "health_manual", 60):
            raise HTTPException(429, "The checks ran less than a minute ago. Try again shortly.")
        await threaded(run_health, services, "manual")
        await run_in_threadpool(audit, "health_checked")
        return await run_in_threadpool(HealthStore(services.store).history, services.mode, 7)

    @router.get("/webhook", operation_id="getWebhook")
    async def webhook(tenant: Tenant) -> dict:
        """Where list events go, and how the last one went."""
        database()
        return await run_in_threadpool(WebhookStore(services.store, tenant).show)

    @router.put("/webhook", operation_id="setWebhook")
    async def set_webhook(body: WebhookIn, tenant: Tenant, audit: Audit) -> dict:
        """Returns a new signing secret. It is not shown again."""
        database()
        try:
            address = check_url(body.url)
            parts = urlsplit(address)
            await run_in_threadpool(public_address, parts.hostname, parts.port or 443)
        except WebhookError as error:
            raise HTTPException(422, str(error)) from None
        secret = await run_in_threadpool(WebhookStore(services.store, tenant).set, address)
        await run_in_threadpool(audit, "webhook_changed", parts.hostname)
        return {"url": address, "secret": secret}

    @router.delete("/webhook", status_code=204, operation_id="removeWebhook")
    async def remove_webhook(tenant: Tenant, audit: Audit) -> None:
        database()
        await run_in_threadpool(WebhookStore(services.store, tenant).remove)
        await run_in_threadpool(audit, "webhook_removed")

    @router.post("/webhook/test", status_code=202, operation_id="testWebhook")
    async def test_webhook(tenant: Tenant) -> dict:
        """Send a test event; `GET /webhook` shows how it went."""
        database()
        if not await run_in_threadpool(claim_task, services.store, f"webhook:{tenant}", 5):
            raise HTTPException(429, "A test was sent a moment ago. Try again shortly.")
        await run_in_threadpool(WebhookStore(services.store, tenant).test)
        return {"sent": True}

    @router.get("/limits", operation_id="getLimits")
    async def limits(tenant: Tenant) -> dict:
        """Leads per day and unfinished lists this workspace may have."""
        database()
        return await run_in_threadpool(LimitStore(services.store, tenant).show)

    @router.get("/credits", operation_id="getCredits")
    async def credits(tenant: Tenant) -> dict:
        """What is left, and how much of it running work has set aside."""
        database()
        return await run_in_threadpool(CreditStore(services.store, tenant).balance)

    @router.get("/credits/history", operation_id="listCredits")
    async def credit_history(
        tenant: Tenant,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict:
        """Credits added, and credits used per list and day."""
        database()
        return await run_in_threadpool(CreditStore(services.store, tenant).history, offset, limit)

    @router.get("/activity", operation_id="listActivity")
    async def activity(
        tenant: Tenant,
        action: Literal[("", *ACTIONS)] = "",  # type: ignore[valid-type]
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict:
        """Who did what in this workspace, newest first."""
        database()
        return await run_in_threadpool(
            AuditStore(services.store, tenant).search, action, offset, limit
        )

    @router.get("/activity/export", operation_id="exportActivity")
    async def export_activity(
        tenant: Tenant,
        action: Literal[("", *ACTIONS)] = "",  # type: ignore[valid-type]
    ) -> StreamingResponse:
        database()
        events = AuditStore(services.store, tenant).export(action)
        return StreamingResponse(
            csv_lines(["at", "who", "action", "target", "count"], events),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="oikko-activity.csv"'},
        )

    @router.get("/usage", operation_id="getUsage")
    async def usage(tenant: Tenant, days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict:
        meter = services.usage()
        if meter is None:
            return {"days": days, "totals": {}, "daily": []}
        return await run_in_threadpool(meter.summary, tenant, days)

    return router
