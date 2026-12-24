"""Session-authenticated API for the workspace application (`/api/app`)."""

import csv
import os
import time
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from datetime import datetime
from io import StringIO
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from oikko_email.api.admin import create_admin_router
from oikko_email.api.request_body import read_bounded_body
from oikko_email.features import campaigns_enabled
from oikko_email.jobs.store import JobStore, QueueFull
from oikko_email.lists.report import safe_cell
from oikko_email.saas.access_requests import AccessRequests, TooManyRequests
from oikko_email.saas.audit_store import AuditStore
from oikko_email.saas.auth import MIN_PASSWORD, Accounts, EmailTaken
from oikko_email.saas.operator_store import OperatorStore, is_superadmin
from oikko_email.saas.outcomes import OutcomeFileError
from oikko_email.saas.store import AppStore, Conflict, NotFound, profiles
from oikko_email.saas.vendors import SOURCES, EvidenceFileError
from oikko_email.verification.address import inspect_address

COOKIE = "oikko_app_session"
MAX_UPLOAD = 128 * 1024 * 1024
LOGIN_WINDOW = 15 * 60
LOGIN_ATTEMPTS = 10


class Signup(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254)
    password: str = Field(min_length=MIN_PASSWORD, max_length=256)
    workspace: str = Field(min_length=1, max_length=120)


class AccessRequestIn(BaseModel):
    kind: Literal["access", "question", "privacy"] = "access"
    email: str = Field(max_length=254)
    note: str = Field(default="", max_length=2000)
    website: str = Field(default="", max_length=200)  # left empty by people, filled by bots


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class ProfileUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class PasswordChange(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(min_length=MIN_PASSWORD, max_length=256)


class WorkspaceUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    sending_domain: str = Field(default="", max_length=253)


class ListUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)


class ContactIn(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    fields: dict[str, str] = Field(default_factory=dict)


class ContactPatch(BaseModel):
    email: str | None = Field(default=None, min_length=1, max_length=320)
    fields: dict[str, str] | None = None


class Ids(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class RunIn(BaseModel):
    profile: str


class SuppressionIn(BaseModel):
    scope: Literal["EMAIL", "DOMAIN"]
    value: str = Field(min_length=1, max_length=320)
    reason: str = Field(default="", max_length=500)


class SuppressionPatch(BaseModel):
    reason: str = Field(max_length=500)


class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    list_id: UUID | None = None
    profile: str = "logistics-outreach"
    sending_domain: str = Field(default="", max_length=253)
    notes: str = Field(default="", max_length=4000)
    pause_owner: str = Field(default="", max_length=160)


class CampaignPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    list_id: UUID | None = None
    profile: str | None = None
    status: Literal["DRAFT", "ACTIVE", "PAUSED", "COMPLETED"] | None = None
    sending_domain: str | None = Field(default=None, max_length=253)
    notes: str | None = Field(default=None, max_length=4000)
    pause_owner: str | None = Field(default=None, max_length=160)


class ReleaseIn(BaseModel):
    limit: int = Field(ge=1, le=250_000)


class ReleaseStatus(BaseModel):
    status: Literal["SENT", "CANCELLED"]


class Reconcile(BaseModel):
    accept_missing: bool = False
    note: str = Field(default="", max_length=1000)


def csv_response(header: list[str], rows: Iterable[list], filename: str) -> StreamingResponse:
    def stream() -> Iterator[str]:
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(header)
        for row in rows:
            writer.writerow(safe_cell(str(value)) if value is not None else "" for value in row)
            if buffer.tell() >= 64 * 1024:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
        yield buffer.getvalue()

    safe_name = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in filename)
    return StreamingResponse(
        stream(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


async def read_text(request: Request) -> str:
    content = await read_bounded_body(request, MAX_UPLOAD, timeout=300)
    try:
        return content.decode("utf-8-sig")
    except UnicodeError:
        raise HTTPException(400, "Upload must be a UTF-8 CSV file") from None


def may_sign_up(email: str) -> bool:
    """OIKKO_SIGNUP_ALLOW lists addresses and whole domains; unset lets everyone in."""
    allowed = {item.strip().lower() for item in os.getenv("OIKKO_SIGNUP_ALLOW", "").split(",")}
    allowed.discard("")
    email = email.strip().lower()
    return not allowed or bool(allowed & {email, email.rpartition("@")[2]})


def create_workspace_app_router(jobs: JobStore, services=None) -> APIRouter:
    router = APIRouter(prefix="/api/app", tags=["Workspace app"])
    # The campaign add-on (campaigns, waves, releases, outcomes) is optional.
    campaign_router = APIRouter(tags=["Campaign add-on"])
    accounts = Accounts(jobs)
    store = AppStore(jobs)
    attempts: dict[str, deque] = defaultdict(deque)

    def set_session(request: Request, response: Response, raw: str) -> None:
        response.set_cookie(
            COOKIE,
            raw,
            max_age=14 * 86400,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            path="/",
        )

    async def identity(request: Request) -> dict:
        if request.method not in {"GET", "HEAD"} and request.headers.get("x-oikko-client") != "web":
            raise HTTPException(403, "Missing client header")
        user = await run_in_threadpool(accounts.identity, request.cookies.get(COOKIE, ""))
        if user is None:
            raise HTTPException(401, "Sign in to continue")
        request.state.actor = user["name"]
        return user

    User = Annotated[dict, Depends(identity)]
    router.include_router(create_admin_router(jobs, identity, services))

    def record(user: dict, action: str, target: str = "", count: int | None = None) -> None:
        AuditStore(jobs, user["tenant"]).add(user["name"], action, target, count)

    def client_guard(request: Request) -> None:
        if request.headers.get("x-oikko-client") != "web":
            raise HTTPException(403, "Missing client header")

    def throttle(key: str) -> None:
        now = time.monotonic()
        recent = attempts[key]
        while recent and now - recent[0] > LOGIN_WINDOW:
            recent.popleft()
        if len(recent) >= LOGIN_ATTEMPTS:
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        recent.append(now)

    def found(call, *args):
        try:
            return call(*args)
        except NotFound:
            raise HTTPException(404, "Not found") from None
        except Conflict as error:
            raise HTTPException(409, error.message, headers={"X-Oikko-Code": error.code}) from None
        except (ValueError, EvidenceFileError, OutcomeFileError) as error:
            raise HTTPException(422, str(error)) from None

    # ----- accounts -----------------------------------------------------------

    @router.post("/auth/signup", status_code=201, dependencies=[Depends(client_guard)])
    def signup(body: Signup, request: Request, response: Response) -> dict:
        address = inspect_address(body.email.strip())
        if address.normalized is None:
            raise HTTPException(422, "Enter a valid email address")
        throttle(f"signup:{request.client.host if request.client else ''}")
        if not may_sign_up(body.email) and not OperatorStore(jobs).invited(body.email):
            raise HTTPException(403, "Accounts are by invitation. This email is not invited.")
        try:
            created = accounts.signup(body.name, body.email, body.password, body.workspace)
        except EmailTaken:
            raise HTTPException(409, "An account with this email already exists") from None
        set_session(
            request,
            response,
            accounts.start_session(created["user_id"], created["workspace_id"]),
        )
        return {"ok": True}

    @router.post("/auth/request-access", status_code=201, dependencies=[Depends(client_guard)])
    def request_access(body: AccessRequestIn, request: Request) -> dict:
        """Public: ask to be invited, ask a question, or ask about your own data."""
        address = inspect_address(body.email.strip())
        if address.normalized is None:
            raise HTTPException(422, "Enter a valid email address")
        throttle(f"request:{request.client.host if request.client else ''}")
        if body.website:
            return {"ok": True}
        try:
            AccessRequests(jobs).add(body.kind, body.email, body.note)
        except TooManyRequests:
            raise HTTPException(503, "Requests are paused. Try again later.") from None
        return {"ok": True}

    @router.post("/auth/login", dependencies=[Depends(client_guard)])
    def login(body: Login, request: Request, response: Response) -> dict:
        throttle(f"login:{body.email.strip().lower()}")
        found_user = accounts.authenticate(body.email, body.password)
        if found_user is None:
            raise HTTPException(401, "Email or password is incorrect")
        attempts.pop(f"login:{body.email.strip().lower()}", None)
        session = accounts.start_session(found_user["user_id"], found_user["workspace_id"])
        set_session(request, response, session)
        record(accounts.identity(session), "sign_in")
        return {"ok": True}

    @router.post("/auth/logout", status_code=204, dependencies=[Depends(client_guard)])
    def logout(request: Request) -> Response:
        raw = request.cookies.get(COOKIE, "")
        if raw:
            accounts.end_session(raw)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, path="/")
        return response

    @router.get("/features")
    def features() -> dict:
        return {"campaigns": campaigns_enabled()}

    @router.get("/me")
    def me(user: User) -> dict:
        return {**user, "superadmin": is_superadmin(user.get("email"))}

    @router.patch("/me")
    def update_me(body: ProfileUpdate, user: User) -> dict:
        accounts.update_profile(user["user_id"], body.name.strip())
        return {"ok": True}

    @router.post("/me/password", status_code=204)
    def change_password(body: PasswordChange, user: User) -> Response:
        if not accounts.change_password(user["user_id"], body.current, body.new):
            raise HTTPException(422, "The current password is incorrect")
        record(user, "password_changed")
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, path="/")
        return response

    @router.patch("/workspace")
    def update_workspace(body: WorkspaceUpdate, user: User) -> dict:
        accounts.update_workspace(
            user["workspace_id"], body.name.strip(), body.sending_domain.strip().lower()
        )
        record(user, "workspace_updated")
        return {"ok": True}

    # ----- reference data -----------------------------------------------------

    @router.get("/profiles")
    def list_profiles(user: User) -> list[dict]:
        return profiles()

    @router.get("/overview")
    def overview(user: User) -> dict:
        return store.overview(user["tenant"])

    # ----- lists and contacts -------------------------------------------------

    @router.get("/lists")
    def lists(user: User) -> list[dict]:
        return store.lists(user["tenant"])

    @router.post("/lists", status_code=201)
    async def create_list(
        request: Request,
        user: User,
        name: Annotated[str, Query(min_length=1, max_length=160)],
        email_column: Annotated[str, Query(min_length=1, max_length=200)],
        filename: Annotated[str, Query(max_length=255)] = "",
        description: Annotated[str, Query(max_length=2000)] = "",
    ) -> dict:
        text = await read_text(request)
        return await run_in_threadpool(
            found,
            store.create_list,
            user["tenant"],
            name.strip(),
            description,
            filename,
            email_column,
            text,
        )

    @router.get("/lists/{list_id}")
    def get_list(list_id: UUID, user: User) -> dict:
        return found(store.get_list, user["tenant"], list_id)

    @router.patch("/lists/{list_id}")
    def update_list(list_id: UUID, body: ListUpdate, user: User) -> dict:
        return found(
            store.update_list, user["tenant"], list_id, body.name.strip(), body.description
        )

    @router.delete("/lists/{list_id}", status_code=204)
    def delete_list(list_id: UUID, user: User) -> Response:
        found(store.delete_list, user["tenant"], list_id)
        return Response(status_code=204)

    @router.get("/lists/{list_id}/contacts")
    def contacts(
        list_id: UUID,
        user: User,
        q: Annotated[str, Query(max_length=200)] = "",
        decision: Literal["TARGET", "REVIEW", "REJECT", "UNVERIFIED", "SUPPRESSED"] | None = None,
        sort: Literal["row_asc", "row_desc", "email_asc", "score_desc", "updated_desc"] = "row_asc",
        page: Annotated[int, Query(ge=1, le=100_000)] = 1,
        size: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict:
        def load():
            return store.contacts(
                user["tenant"], list_id, q=q, decision=decision, sort=sort, page=page, size=size
            )

        return found(load)

    @router.post("/lists/{list_id}/contacts", status_code=201)
    def add_contact(list_id: UUID, body: ContactIn, user: User) -> dict:
        return found(store.add_contact, user["tenant"], list_id, body.email, body.fields)

    @router.patch("/contacts/{contact_id}")
    def update_contact(contact_id: int, body: ContactPatch, user: User) -> dict:
        return found(store.update_contact, user["tenant"], contact_id, body.email, body.fields)

    @router.post("/lists/{list_id}/contacts/delete")
    def delete_contacts(list_id: UUID, body: Ids, user: User) -> dict:
        return {"deleted": found(store.delete_contacts, user["tenant"], list_id, body.ids)}

    @router.get("/lists/{list_id}/export")
    def export_list(list_id: UUID, user: User) -> StreamingResponse:
        header, rows = found(store.export_contacts, user["tenant"], list_id)
        return csv_response(header, rows, "oikko-contacts.csv")

    # ----- verification runs --------------------------------------------------

    @router.get("/runs")
    def runs(user: User, list_id: UUID | None = None) -> list[dict]:
        return store.runs(user["tenant"], list_id)

    @router.post("/lists/{list_id}/runs", status_code=202)
    def start_run(list_id: UUID, body: RunIn, user: User) -> dict:
        try:
            return found(store.start_run, user["tenant"], user["user_id"], list_id, body.profile)
        except QueueFull:
            raise HTTPException(429, "Too many runs are queued. Wait for one to finish.") from None

    @router.get("/runs/{run_id}")
    def get_run(run_id: UUID, user: User) -> dict:
        return found(store.run, user["tenant"], run_id)

    @router.delete("/runs/{run_id}", status_code=204)
    def delete_run(run_id: UUID, user: User) -> Response:
        found(store.delete_run, user["tenant"], run_id)
        return Response(status_code=204)

    @router.get("/runs/{run_id}/export")
    def export_run(
        run_id: UUID,
        user: User,
        decision: Literal["TARGET", "REVIEW", "REJECT"] | None = None,
    ) -> StreamingResponse:
        try:
            header, rows = found(store.export_run, user["tenant"], run_id, decision)
        except (OSError, csv.Error):
            raise HTTPException(
                503, "The suppression list is unavailable. Export refused."
            ) from None
        name = (decision or "all").lower()
        return csv_response(header, rows, f"oikko-run-{name}.csv")

    @router.get("/runs/{run_id}/needs-verification")
    def needs_verification(run_id: UUID, user: User) -> StreamingResponse:
        emails = found(store.candidates, user["tenant"], run_id)
        return csv_response(["email"], ([email] for email in emails), "oikko-verify-these.csv")

    # ----- suppression --------------------------------------------------------

    @router.get("/suppressions")
    def suppressions(
        user: User,
        q: Annotated[str, Query(max_length=200)] = "",
        scope: Literal["EMAIL", "DOMAIN"] | None = None,
        page: Annotated[int, Query(ge=1, le=100_000)] = 1,
        size: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict:
        return store.list_suppressions(user["tenant"], q, scope, page, size)

    @router.post("/suppressions", status_code=201)
    def add_suppression(body: SuppressionIn, user: User) -> dict:
        result = store.add_suppressions(
            user["tenant"], user["user_id"], [(body.scope, body.value, body.reason)], "manual"
        )
        if result["invalid"]:
            raise HTTPException(422, f"That is not a valid {body.scope.lower()}")
        record(user, "addresses_blocked", body.scope.lower(), result["added"])
        return result

    @router.post("/suppressions/import")
    async def import_suppressions(request: Request, user: User) -> dict:
        text = await read_text(request)
        result = await run_in_threadpool(
            found, store.import_suppressions, user["tenant"], user["user_id"], text
        )
        await run_in_threadpool(record, user, "addresses_blocked", "CSV file", result["added"])
        return result

    @router.patch("/suppressions/{entry_id}", status_code=204)
    def update_suppression(entry_id: int, body: SuppressionPatch, user: User) -> Response:
        found(store.update_suppression, user["tenant"], entry_id, body.reason)
        return Response(status_code=204)

    @router.post("/suppressions/delete")
    def delete_suppressions(body: Ids, user: User) -> dict:
        deleted = store.delete_suppressions(user["tenant"], body.ids)
        record(user, "addresses_unblocked", "", deleted)
        return {"deleted": deleted}

    @router.get("/suppressions/export")
    def export_suppressions(user: User) -> StreamingResponse:
        record(user, "blocked_exported")
        return csv_response(
            ["scope", "value", "reason", "source", "created_at"],
            store.export_suppressions(user["tenant"]),
            "oikko-suppression.csv",
        )

    # ----- mailbox evidence ---------------------------------------------------

    @router.get("/evidence")
    def evidence_imports(user: User) -> list[dict]:
        return store.evidence_imports(user["tenant"])

    @router.post("/evidence", status_code=201)
    async def import_evidence(
        request: Request,
        user: User,
        source: Literal[SOURCES],  # type: ignore[valid-type]
        filename: Annotated[str, Query(max_length=255)] = "",
        observed_at: datetime | None = None,
        valid_days: Annotated[int, Query(ge=1, le=90)] = 30,
    ) -> dict:
        text = await read_text(request)
        return await run_in_threadpool(
            found,
            store.import_evidence,
            user["tenant"],
            user["user_id"],
            source,
            filename,
            text,
            observed_at,
            valid_days,
        )

    @router.delete("/evidence/{import_id}", status_code=204)
    def delete_evidence(import_id: UUID, user: User) -> Response:
        found(store.delete_evidence_import, user["tenant"], import_id)
        return Response(status_code=204)

    # ----- campaigns ----------------------------------------------------------

    @campaign_router.get("/campaigns")
    def campaigns(user: User) -> list[dict]:
        return store.campaigns(user["tenant"])

    @campaign_router.post("/campaigns", status_code=201)
    def create_campaign(body: CampaignIn, user: User) -> dict:
        return found(store.create_campaign, user["tenant"], body.model_dump())

    @campaign_router.get("/campaigns/{campaign_id}")
    def get_campaign(campaign_id: UUID, user: User) -> dict:
        return found(store.campaign, user["tenant"], campaign_id)

    @campaign_router.patch("/campaigns/{campaign_id}")
    def update_campaign(campaign_id: UUID, body: CampaignPatch, user: User) -> dict:
        return found(
            store.update_campaign, user["tenant"], campaign_id, body.model_dump(exclude_unset=True)
        )

    @campaign_router.delete("/campaigns/{campaign_id}", status_code=204)
    def delete_campaign(campaign_id: UUID, user: User) -> Response:
        found(store.delete_campaign, user["tenant"], campaign_id)
        return Response(status_code=204)

    @campaign_router.get("/campaigns/{campaign_id}/release-preview")
    def release_preview(campaign_id: UUID, user: User) -> dict:
        return found(store.preview_release, user["tenant"], campaign_id)

    @campaign_router.post("/campaigns/{campaign_id}/releases", status_code=201)
    def create_release(campaign_id: UUID, body: ReleaseIn, user: User) -> dict:
        return found(store.create_release, user["tenant"], user["user_id"], campaign_id, body.limit)

    @router.post("/runs/{job_id}/dns-recheck")
    async def dns_recheck(job_id: UUID, user: User) -> dict:
        from oikko_email.jobs import worker

        lookup = worker.make_lookup()
        return await run_in_threadpool(found, store.recheck_dns, user["tenant"], job_id, lookup)

    @router.post("/runs/{job_id}/acknowledge-degraded")
    def acknowledge_degraded(job_id: UUID, user: User) -> dict:
        return found(store.acknowledge_degraded, user["tenant"], user["user_id"], job_id)

    @campaign_router.post("/campaigns/{campaign_id}/setup-approval")
    def approve_setup(campaign_id: UUID, user: User) -> dict:
        return found(store.approve_setup, user["tenant"], user["user_id"], campaign_id)

    @campaign_router.get("/campaigns/{campaign_id}/reconciliation.csv")
    def campaign_reconciliation(campaign_id: UUID, user: User) -> StreamingResponse:
        header, rows = found(store.reconciliation, user["tenant"], campaign_id)
        return csv_response(header, rows, "oikko-reconciliation.csv")

    @campaign_router.patch("/releases/{release_id}")
    def update_release(release_id: UUID, body: ReleaseStatus, user: User) -> dict:
        return found(store.set_release_status, user["tenant"], release_id, body.status)

    @campaign_router.post("/releases/{release_id}/approve")
    def approve_release(release_id: UUID, user: User) -> dict:
        return found(store.approve_release, user["tenant"], user["user_id"], release_id)

    @campaign_router.get("/releases/{release_id}/download")
    def download_release(release_id: UUID, user: User) -> Response:
        body, release = found(store.release_file, user["tenant"], release_id)
        return Response(
            body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="wave-{release["wave"]}.csv"',
                "X-Oikko-CSV-SHA256": release["csv_sha256"],
                "Cache-Control": "no-store",
            },
        )

    @campaign_router.post("/releases/{release_id}/esp-preview")
    async def esp_preview(release_id: UUID, request: Request, user: User) -> dict:
        text = await read_text(request)
        return await run_in_threadpool(
            found, store.compare_esp_preview, user["tenant"], release_id, text
        )

    @campaign_router.post("/releases/{release_id}/reconcile")
    def reconcile_release(release_id: UUID, body: Reconcile, user: User) -> dict:
        return found(
            store.reconcile_release,
            user["tenant"],
            user["user_id"],
            release_id,
            body.accept_missing,
            body.note,
        )

    @campaign_router.get("/releases/{release_id}/audit-sample")
    def audit_sample(
        release_id: UUID, user: User, n: Annotated[int, Query(ge=1, le=200)] = 50
    ) -> list[dict]:
        return found(store.audit_sample, user["tenant"], release_id, n)

    @campaign_router.post("/campaigns/{campaign_id}/outcomes")
    async def import_outcomes(campaign_id: UUID, request: Request, user: User) -> dict:
        text = await read_text(request)
        return await run_in_threadpool(
            found, store.import_outcomes, user["tenant"], user["user_id"], campaign_id, text
        )

    if campaigns_enabled():
        router.include_router(campaign_router)
    if services is not None:
        from oikko_email.api.services import create_services_router

        async def session_tenant(user: User) -> str:
            return user["tenant"]

        router.include_router(create_services_router(services, session_tenant, prefix="/svc"))
    return router
