"""Serve the React build and authenticated read-only report APIs."""

import csv
import logging
import os
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from io import StringIO
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles

from oikko_email.api.jobs import create_jobs_router, parse_tenants
from oikko_email.api.local_workspace import create_local_workspace_router
from oikko_email.api.middleware import ReportRequestMiddleware
from oikko_email.api.reports import DECISIONS, open_snapshot, result_record, snapshot_projection
from oikko_email.api.security import create_security_router, operator_digests
from oikko_email.api.services import create_services_router
from oikko_email.api.workspace_app import create_workspace_app_router
from oikko_email.jobs.database import DatabaseSettings
from oikko_email.jobs.store import JobStore
from oikko_email.lists.report import PUBLIC_FIELDS, safe_cell
from oikko_email.pipeline.services import Services
from oikko_email.pipeline.store import ListStore
from oikko_email.pipeline.worker import start_list_worker
from oikko_email.security.deployment import DeploymentPolicy
from oikko_email.security.evidence import SecurityRegister, register_from_environment
from oikko_email.verification.risk import configured_catalog

Decision = Literal["TARGET", "REVIEW", "REJECT"]
Status = Literal["VALID", "INVALID", "UNKNOWN", "ACCEPT_ALL"]
security = HTTPBasic(auto_error=False)
logger = logging.getLogger("uvicorn.error")


def create_app(
    database: Path | None = None,
    static: Path | None = None,
    password: str | None = None,
    request_limit: int = 16,
    jobs: JobStore | None = None,
    tenants: dict[str, str] | None = None,
    *,
    deployment: DeploymentPolicy | None = None,
    security_register: SecurityRegister | None = None,
    security_credentials: frozenset[str] = frozenset(),
    local_workspace_setup: bool = False,
    services=None,
    list_workers: int = 0,
) -> FastAPI:
    policy = deployment or (jobs.deployment if jobs else DeploymentPolicy())
    if jobs and policy != jobs.deployment:
        raise ValueError("The API and job store must share the deployment policy")
    if security_credentials.intersection(tenants or {}):
        raise ValueError("Operator credentials must be independent of tenant tokens")
    if local_workspace_setup and (jobs is None or policy.region is not None):
        raise ValueError("Local workspace setup requires a private, non-regional job database")
    app = FastAPI(
        title="Oikko Verification API",
        version="1.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
    )
    if database is not None and (not password or not password.isascii() or len(password) < 24):
        raise RuntimeError("Configure OIKKO_DASHBOARD_PASSWORD with at least 24 ASCII characters")

    if not 1 <= request_limit <= 256:
        raise ValueError("Report request limit must be between 1 and 256")

    if jobs is not None:
        configured_catalog()
        services = services or Services(jobs, web=False)
        # Signed-in workspace users; independent of API tokens.
        app.include_router(create_workspace_app_router(jobs, services))
        jobs_router = create_jobs_router(jobs, tenants or {}, local_setup=local_workspace_setup)
        app.include_router(jobs_router)
        app.include_router(create_services_router(services, jobs_router.identity, prefix="/api/v1"))
        for number in range(list_workers):
            start_list_worker(ListStore(jobs), services, f"api-{number}")
        from oikko_email.api.oauth import create_oauth_router
        from oikko_email.mcp_server.http import mount_mcp

        # MCP accepts API keys and OAuth tokens (Claude, ChatGPT and other connectors).
        app.include_router(create_oauth_router(jobs))
        mount_mcp(app, services, tenants or {}, oauth=jobs)
        if local_workspace_setup:
            app.include_router(
                create_local_workspace_router(jobs, security_credentials.union(tenants or {}))
            )
    app.include_router(
        create_security_router(
            policy, security_register or SecurityRegister(), security_credentials
        )
    )

    @app.exception_handler(psycopg.Error)
    async def job_database_error(request, error):
        logger.error(
            "job_database_failure request_id=%s error_type=%s",
            getattr(request.state, "request_id", None),
            type(error).__name__,
        )
        return JSONResponse(
            {"detail": "Job database unavailable"}, status_code=503, headers={"Retry-After": "2"}
        )

    @app.exception_handler(sqlite3.Error)
    async def database_error(request, error):
        logger.error("report_database_failure error_type=%s", type(error).__name__)
        return JSONResponse({"detail": "Report unavailable"}, status_code=503)

    @app.middleware("http")
    async def response_headers(request, call_next):
        if (
            policy.require_https
            and request.scope["scheme"] != "https"
            and request.url.path
            not in {
                "/healthz",
                "/readyz",
            }
        ):
            response = JSONResponse(
                {"detail": "HTTPS required"}, status_code=403, headers={"Cache-Control": "no-store"}
            )
        else:
            response = await call_next(request)
        if policy.require_https and request.scope["scheme"] == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers.setdefault(  # a page may set a stricter or more specific one
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; font-src 'self'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'",
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def authorize(credentials: Annotated[HTTPBasicCredentials | None, Depends(security)]) -> None:
        if database is None:
            raise HTTPException(404, "No server report configured")
        supplied = credentials.password.encode() if credentials else b""
        valid_password = secrets.compare_digest(supplied, (password or "").encode())
        if credentials is None or credentials.username != "oikko" or not valid_password:
            raise HTTPException(401, "Authentication required", {"WWW-Authenticate": "Basic"})

    guarded = [Depends(authorize)]

    def snapshot():
        if database is None:
            raise HTTPException(404, "No server report configured")
        try:
            return open_snapshot(database)
        except sqlite3.OperationalError:
            raise HTTPException(503, "Report unavailable") from None

    @app.get("/healthz")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/readyz")
    def ready() -> Response:
        if jobs is not None:
            try:
                with jobs.connect() as connection:
                    connection.execute("SELECT id FROM verification_jobs LIMIT 1")
            except psycopg.Error:
                return Response(status_code=503)
        if database is not None:
            try:
                with closing(snapshot()) as connection:
                    connection.execute("SELECT source_row FROM report LIMIT 1").fetchone()
            except sqlite3.Error:
                return Response(status_code=503)
        return Response(status_code=204)

    @app.get("/api/v1/report", dependencies=guarded)
    def summary() -> dict:
        with closing(snapshot()) as connection:
            decisions = dict.fromkeys(DECISIONS, 0)
            for key, count in connection.execute(
                "SELECT campaign_decision, count(*) FROM report GROUP BY campaign_decision"
            ):
                decisions[key] = count
            markers = {
                "syntax": ("SYNTAX_OK", "INVALID_SYNTAX", "EMAIL_MISSING"),
                "routing": (
                    "MX_PRESENT",
                    "IMPLICIT_MX",
                    "NULL_MX",
                    "DOMAIN_NOT_FOUND",
                    "NO_MAIL_SERVER",
                ),
                "mailbox": ("MAILBOX_ACCEPTED", "MAILBOX_NOT_FOUND", "ACCEPT_ALL_CONFIRMED"),
                "suppressed": ("SUPPRESSED_EMAIL", "SUPPRESSED_DOMAIN"),
            }
            evidence = {}
            for name, codes in markers.items():
                checks = " OR ".join("instr(reason_codes, ?) > 0" for _ in codes)
                evidence[name] = connection.execute(
                    f"SELECT count(*) FROM report WHERE {checks}",
                    [f'"{code}"' for code in codes],
                ).fetchone()[0]
            return {"total": sum(decisions.values()), "decisions": decisions, "evidence": evidence}

    @app.get("/api/v1/report/rows", dependencies=guarded)
    def rows(
        q: Annotated[str, Query(max_length=256)] = "",
        decision: Decision | None = None,
        status: Status | None = None,
        min_risk: Annotated[int | None, Query(ge=0, le=100)] = None,
        sort: Literal["source_asc", "source_desc", "risk_desc", "confidence_desc"] = "source_asc",
        page: Annotated[int, Query(ge=1, le=250_000)] = 1,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict:
        clauses = []
        parameters: list[str | int] = []
        if decision:
            clauses.append("campaign_decision = ?")
            parameters.append(decision)
        if status:
            clauses.append("verification_status = ?")
            parameters.append(status)
        if min_risk is not None:
            clauses.append("sender_risk_score >= ?")
            parameters.append(min_risk)
        term = q.strip().lower()
        if term:
            clauses.append(
                "instr(unicode_lower(original_email || ' ' || coalesce(normalized_email, '') "
                "|| ' ' || reason_codes), ?) > 0"
            )
            parameters.append(term)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        order = {
            "source_asc": "source_row ASC",
            "source_desc": "source_row DESC",
            "risk_desc": "sender_risk_score DESC NULLS LAST, source_row ASC",
            "confidence_desc": "mailbox_confidence_score DESC NULLS LAST, source_row ASC",
        }[sort]
        with closing(snapshot()) as connection:
            if term:
                connection.create_function("unicode_lower", 1, str.lower, deterministic=True)
            records = f"WITH records AS (SELECT {snapshot_projection(connection)} FROM report)"
            total = connection.execute(
                f"{records} SELECT count(*) FROM records{where}", parameters
            ).fetchone()[0]
            result = connection.execute(
                f"{records} SELECT * FROM records{where} ORDER BY {order} LIMIT ? OFFSET ?",
                [*parameters, size, (page - 1) * size],
            )
            return {"total": total, "rows": [result_record(row) for row in result]}

    @app.get("/api/v1/report/export", dependencies=guarded)
    def export(decision: Decision | None = None) -> StreamingResponse:
        connection = snapshot()

        def generate() -> Iterator[str]:
            with closing(connection):
                where = " WHERE campaign_decision = ?" if decision else ""
                if decision == "TARGET":
                    where += (
                        " AND source_row IN (SELECT min(source_row) FROM report "
                        "WHERE campaign_decision = 'TARGET' "
                        "GROUP BY coalesce(normalized_email, original_email))"
                    )
                rows = connection.execute(
                    f"SELECT {snapshot_projection(connection)} FROM report{where} "
                    "ORDER BY source_row",
                    [decision] if decision else [],
                )
                buffer = StringIO()
                writer = csv.writer(buffer)
                writer.writerow(PUBLIC_FIELDS)
                for row in rows:
                    record = result_record(row)
                    record["reason_codes"] = "|".join(record["reason_codes"])
                    writer.writerow(
                        [
                            safe_cell(str(record[field])) if record[field] is not None else ""
                            for field in PUBLIC_FIELDS
                        ]
                    )
                    if buffer.tell() >= 64 * 1024:
                        yield buffer.getvalue()
                        buffer.seek(0)
                        buffer.truncate()
                if buffer.tell():
                    yield buffer.getvalue()

        name = decision.lower() if decision else "full"
        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="oikko-{name}.csv"'},
        )

    app.add_middleware(ReportRequestMiddleware, limit=request_limit, hsts=policy.require_https)
    if static and static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True))
    return app


def app_from_env() -> FastAPI:
    db = os.environ.get("OIKKO_REPORT_DB")
    jobs_settings = DatabaseSettings.from_environment()
    local_setup = os.environ.get("OIKKO_LOCAL_WORKSPACE_SETUP", "false").lower() == "true"
    deployment = DeploymentPolicy.from_environment()
    jobs = JobStore.from_settings(jobs_settings, deployment=deployment) if jobs_settings else None
    return create_app(
        Path(db) if db else None,
        Path(os.environ.get("OIKKO_FRONTEND_DIST", "frontend/dist")),
        os.environ.get("OIKKO_DASHBOARD_PASSWORD"),
        int(os.environ.get("OIKKO_REPORT_REQUEST_LIMIT", "16")),
        jobs,
        # API tokens are optional: the workspace app uses signed-in sessions.
        parse_tenants(os.environ.get("OIKKO_JOB_TOKENS", "{}"), allow_empty=True)
        if jobs_settings
        else None,
        deployment=deployment,
        security_register=register_from_environment(),
        security_credentials=operator_digests(),
        local_workspace_setup=local_setup,
        services=Services.from_environment(jobs) if jobs else None,
        list_workers=int(os.environ.get("OIKKO_LIST_WORKERS", "1")),
    )
