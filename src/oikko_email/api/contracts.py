"""Typed public job API responses and request media types."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from oikko_email.campaigns.profile import CampaignFit
from oikko_email.verification.risk import Signal
from oikko_email.verification.routing import RoutingEvidence

Decision = Literal["TARGET", "REVIEW", "REJECT"]
State = Literal["UPLOADING", "QUEUED", "PROCESSING", "COMPLETED", "FAILED"]


class Evidence(BaseModel):
    verification_status: str
    campaign_decision: Decision
    recommended_action: str
    reason_codes: list[str]
    campaign_rules_version: str
    email_type: str
    targetability_score: int
    domain_category: str
    did_you_mean: str | None
    domain_dataset_version: str | None
    requires_smtputf8: bool
    routing_status: str | None
    dns: RoutingEvidence | None
    verification_substatus: str
    mailbox_status: str
    mailbox_confidence_score: int | None
    sender_risk_score: int | None
    spam_trap_status: str
    score_model_version: str
    risk_signals: list[Signal]
    score_inputs: list[str]
    campaign_fit_breakdown: CampaignFit | None = None


class InspectionResult(Evidence):
    normalized: str | None
    domain: str | None
    reason: str
    inspection_partial: bool
    inspection_incomplete_reason: str | None


class JobMetadata(BaseModel):
    id: UUID
    state: State
    profile: str
    attempts: int
    counts: dict[str, int] | None
    error_code: str | None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None
    dns_requested: bool
    mailbox_route: str | None
    bulk_mode: bool
    submitted_rows: int | None
    processed_rows: int
    campaign_rules_version: str | None = None


class ChunkReceipt(BaseModel):
    next_offset: int
    replayed: bool


class CallbackEvent(BaseModel):
    id: UUID
    attempts: int
    last_status: int | None
    outcome: Literal["DELIVERED", "EXHAUSTED", "REJECTED"] | None
    occurred_at: datetime
    next_attempt_at: datetime | None


class CallbackStatus(BaseModel):
    event: CallbackEvent | None


class ResultPage(BaseModel):
    rows: list[dict]
    next_after: int | None


class JobEvidenceSummary(BaseModel):
    processed_rows: int
    syntax_accepted: int
    routed: int
    dns_inconclusive: int
    mailbox_confirmed: int
    mailbox_unchecked: int


class PartialResults(BaseModel):
    rows: list[dict]
    resume_after: int
    has_more: bool
    processed_rows: int
    state: State
    terminal: bool


class Limits(BaseModel):
    max_active_jobs_per_tenant: int
    active_jobs_per_tenant: int
    remaining_active_jobs_per_tenant: int
    max_inflight_uploads_per_process: int
    inspection_concurrency_per_process: int
    max_inspection_deadline_ms: int
    max_legacy_upload_bytes: int
    max_legacy_rows: int
    max_bulk_rows: int
    max_chunk_bytes: int
    max_chunk_rows: int
    max_page_size: int


CSV_REQUEST = {
    "requestBody": {
        "required": True,
        "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
    }
}
INSPECTION_REQUEST = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["email"],
                    "properties": {"email": {"type": "string", "maxLength": 1024}},
                }
            }
        },
    }
}
