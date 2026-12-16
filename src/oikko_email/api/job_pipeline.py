"""Pipeline totals and drilldowns for a verification job."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from oikko_email.api.contracts import ResultPage, State
from oikko_email.api.job_exports import current_suppression, job_csv, with_release
from oikko_email.jobs.bulk import MAX_BULK_ROWS
from oikko_email.jobs.pipeline import REVIEW_BLOCKERS, STAGES, PipelineStore
from oikko_email.jobs.store import JobStore


class OutcomeTotals(BaseModel):
    key: str
    label: str
    count: int


class StageTotals(BaseModel):
    key: str
    label: str
    outcomes: list[OutcomeTotals]


class ScoreCoverage(BaseModel):
    risk_scored: int
    mailbox_scored: int
    fit_explained: int


class PipelineSummary(BaseModel):
    job_id: UUID
    state: State
    updated_at: datetime
    submitted_rows: int | None
    processed_rows: int
    remaining_rows: int | None
    error_code: str | None
    next_attempt_at: datetime | None
    attempts: int
    profile: str
    campaign_rules_versions: list[str]
    score_coverage: ScoreCoverage
    review_blockers: list[OutcomeTotals]
    dns_requested: bool
    mailbox_route: str | None
    unique_targets: int
    stages: list[StageTotals]


def create_pipeline_router(store: JobStore, identity) -> APIRouter:
    router = APIRouter()
    pipeline = PipelineStore(store)

    def check_outcome(stage: str, outcome: str, review_blocker: str | None) -> None:
        if stage not in STAGES or outcome not in STAGES[stage][2]:
            raise HTTPException(422, "Unknown pipeline stage or outcome")
        if review_blocker is not None and (
            (stage, outcome) != ("decision", "review") or review_blocker not in REVIEW_BLOCKERS
        ):
            raise HTTPException(422, "Review reason filters apply to review rows")

    @router.get("/{job_id}/pipeline", operation_id="getJobPipeline", response_model=PipelineSummary)
    def summary(job_id: UUID, tenant: Annotated[str, Depends(identity)]) -> dict:
        result = pipeline.summary(tenant, job_id)
        if result is None:
            raise HTTPException(404, "Job not found")
        return result

    @router.get(
        "/{job_id}/pipeline/{stage}/rows", operation_id="getPipelineRows", response_model=ResultPage
    )
    def rows(
        job_id: UUID,
        stage: str,
        tenant: Annotated[str, Depends(identity)],
        outcome: str,
        after: Annotated[int, Query(ge=0, le=MAX_BULK_ROWS + 1)] = 0,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
        review_blocker: str | None = None,
        unique_targets: bool = False,
    ) -> dict:
        check_outcome(stage, outcome, review_blocker)
        if unique_targets and (stage, outcome) != ("decision", "target"):
            raise HTTPException(422, "Unique target filters apply to eligible addresses")
        result = pipeline.rows(
            tenant,
            job_id,
            stage,
            outcome,
            after,
            size,
            review_blocker=review_blocker,
            unique_targets=unique_targets,
        )
        if result is None:
            raise HTTPException(404, "Job not found")
        return result

    @router.get(
        "/{job_id}/pipeline/{stage}/export",
        operation_id="exportPipelineRows",
        response_class=StreamingResponse,
    )
    def export(
        job_id: UUID,
        stage: str,
        tenant: Annotated[str, Depends(identity)],
        outcome: str,
        review_blocker: str | None = None,
    ) -> StreamingResponse:
        check_outcome(stage, outcome, review_blocker)
        job = store.get_job(tenant, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        if job["state"] not in {"COMPLETED", "FAILED"}:
            raise HTTPException(409, "Export is available after the job stops processing")
        prefix = "oikko-synthetic" if job["mailbox_route"] == "synthetic-loopback-v1" else "oikko"
        records = with_release(
            pipeline.export(tenant, job_id, stage, outcome, review_blocker),
            current_suppression(store, tenant, job_id),
            job["mailbox_route"],
            targets_only=stage == "decision" and outcome == "target",
        )
        return job_csv(
            records,
            f"{prefix}-{stage}-{outcome}{f'-{review_blocker}' if review_blocker else ''}.csv",
        )

    return router
