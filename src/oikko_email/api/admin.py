"""Super-admin routes for the web app: /api/app/admin/*.

Only signed-in users whose email is in `OIKKO_SUPERADMIN_EMAILS` reach them; everyone else
gets 404, so the section's existence is not revealed. Every change is audited in the
operator's own workspace.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from oikko_email.saas.access_requests import AccessRequests
from oikko_email.saas.audit_store import AuditStore
from oikko_email.saas.credit_store import CreditStore
from oikko_email.saas.limits_store import LimitStore
from oikko_email.saas.operator_store import PROBING_PAUSED, OperatorStore, is_superadmin


class CreditGrant(BaseModel):
    amount: int = Field(gt=0, le=1_000_000)
    note: str = Field(default="", max_length=200)


class LimitChange(BaseModel):
    daily_leads: int | None = Field(default=None, ge=1, le=10_000_000)
    active_lists: int | None = Field(default=None, ge=1, le=10_000)


class Invite(BaseModel):
    value: str = Field(min_length=3, max_length=254, pattern=r"^[A-Za-z0-9.@_+-]+$")


class Pause(BaseModel):
    paused: bool
    reason: str = Field(default="", max_length=200)


def create_admin_router(jobs, user_dependency, services=None) -> APIRouter:
    router = APIRouter(prefix="/admin", tags=["Super-admin"])
    operators = OperatorStore(jobs)

    def operator(user: Annotated[dict, Depends(user_dependency)]) -> dict:
        if not is_superadmin(user.get("email")):
            raise HTTPException(404, "Not found")
        return user

    Operator = Annotated[dict, Depends(operator)]

    def audit(user: dict, action: str, target: str = "", count: int | None = None) -> None:
        AuditStore(jobs, user["tenant"]).add(user["name"], action, target, count)

    def tenant_exists(tenant: str) -> None:
        if not any(w["tenant"] == tenant for w in operators.workspaces()):
            raise HTTPException(404, "No such workspace")

    @router.get("/overview")
    def overview(user: Operator) -> dict:
        checking = _checking(services)
        return {
            **operators.overview(),
            "checking": checking,
            "version": _version(),
        }

    @router.get("/workspaces")
    def workspaces(user: Operator) -> list[dict]:
        rows = operators.workspaces()
        for row in rows:
            row["limits"] = LimitStore(jobs, row["tenant"]).show()
            row["credits"] = CreditStore(jobs, row["tenant"]).balance()["balance"]
        return rows

    @router.post("/workspaces/{tenant}/credits")
    def grant(tenant: str, body: CreditGrant, user: Operator) -> dict:
        tenant_exists(tenant)
        credits = CreditStore(jobs, tenant)
        credits.grant(body.amount, body.note or f"granted by {user['email']}")
        audit(user, "credits_granted", tenant, body.amount)
        return credits.balance()

    @router.put("/workspaces/{tenant}/limits")
    def limits(tenant: str, body: LimitChange, user: Operator) -> dict:
        tenant_exists(tenant)
        store = LimitStore(jobs, tenant)
        store.set(daily_leads=body.daily_leads, active_lists=body.active_lists)
        audit(user, "limits_changed", tenant)
        return store.show()

    @router.get("/requests")
    def requests(user: Operator) -> list[dict]:
        return AccessRequests(jobs).open()

    @router.post("/requests/{request_id}/done", status_code=204)
    def request_done(request_id: int, user: Operator) -> None:
        if not AccessRequests(jobs).done(request_id):
            raise HTTPException(404, "No such request")
        audit(user, "request_handled", str(request_id))

    @router.get("/invites")
    def invites(user: Operator) -> list[dict]:
        return operators.invites()

    @router.post("/invites", status_code=201)
    def invite(body: Invite, user: Operator) -> dict:
        operators.invite(body.value, user["email"])
        audit(user, "invite_added")
        return {"value": body.value.strip().lower()}

    @router.delete("/invites/{value}", status_code=204)
    def uninvite(value: str, user: Operator) -> None:
        if not operators.uninvite(value):
            raise HTTPException(404, "No such invite")
        audit(user, "invite_removed")

    @router.put("/checking")
    async def pause(body: Pause, user: Operator) -> dict:
        reason = (body.reason.strip() or f"paused by {user['email']}") if body.paused else None
        await run_in_threadpool(operators.set_setting, PROBING_PAUSED, reason, user["email"])
        audit(user, "checking_paused" if body.paused else "checking_resumed")
        return _checking(services, fresh=True)

    return router


def _checking(services, fresh: bool = False) -> dict:
    """Whether mail servers are asked, and why not."""
    if services is None:
        return {"active": False, "reason": "no checking service in this process"}
    if fresh and hasattr(services, "_listed"):
        services._listed = None  # recheck the blocklists now
    reason = services.probing_paused() if hasattr(services, "probing_paused") else None
    if getattr(services, "fixture", None) is not None:
        sample = "the built-in sample mail server (test mode)"
        return {"active": reason is None, "reason": reason, "helo": sample}
    identity = getattr(services, "identity", None)
    return {
        "active": identity is not None and reason is None,
        "reason": reason or ("no sending identity set" if identity is None else None),
        "helo": identity.helo if identity else None,
    }


def _version() -> str | None:
    from pathlib import Path

    for path in (Path("/opt/oikko/current/VERSION"), Path.cwd() / "VERSION"):
        if path.exists():
            return path.read_text().splitlines()[0][:12]
    return None
