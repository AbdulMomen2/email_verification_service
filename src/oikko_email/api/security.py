"""Restricted security evidence and a deliberately non-notifying tabletop tool."""

import hashlib
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, model_validator

from oikko_email.security.deployment import DeploymentPolicy
from oikko_email.security.evidence import (
    DATA_FLOWS,
    SecurityRegister,
    assess_register,
    public_inventory,
)

operator_bearer = HTTPBearer(auto_error=False, scheme_name="SecurityOperatorBearer")


def operator_digests() -> frozenset[str]:
    values = frozenset(
        token.strip()
        for token in os.getenv("OIKKO_SECURITY_TOKEN_DIGESTS", "").split(",")
        if token.strip()
    )
    if any(not re.fullmatch(r"[0-9a-f]{64}", token) for token in values):
        raise ValueError("Security operator credentials must be stored as SHA-256 digests")
    return values


class TabletopInput(BaseModel):
    awareness_at: AwareDatetime
    escalation_at: AwareDatetime

    @model_validator(mode="after")
    def validate_sequence(self):
        if self.escalation_at < self.awareness_at:
            raise ValueError("Exercise escalation must follow awareness")
        return self


def create_security_router(
    deployment: DeploymentPolicy, register: SecurityRegister, credentials: frozenset[str]
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/security", tags=["Security"])

    async def operator(
        bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    ) -> None:
        if not credentials:
            raise HTTPException(503, "Operator security access is not configured")
        digest = hashlib.sha256((bearer.credentials if bearer else "").encode()).hexdigest()
        if not any(secrets.compare_digest(digest, candidate) for candidate in credentials):
            raise HTTPException(
                401, "Operator authentication required", {"WWW-Authenticate": "Bearer"}
            )

    @router.get("/status", dependencies=[Depends(operator)])
    def status() -> dict:
        return {
            "assurance": "operator_reviewed_metadata",
            "deployment": {
                "https_required": deployment.require_https,
                "verified_db_tls_required": deployment.require_db_tls,
                "region": deployment.region,
                "regional_admission": deployment.region is not None,
            },
            "controls": assess_register(register),
            "data_flows": [
                {"flow": flow, "boundary": boundary, "data": data, "requirement": requirement}
                for flow, boundary, data, requirement in DATA_FLOWS
            ],
            "vendors": register.vendors,
            "publication": public_inventory(register, datetime.now(UTC).date()),
            "baa_applicability": register.baa_applicability,
            "incident": register.incident,
        }

    @router.get("/subprocessors")
    def subprocessors() -> dict:
        return public_inventory(register, datetime.now(UTC).date())

    @router.post("/tabletop", dependencies=[Depends(operator)])
    def tabletop(payload: TabletopInput) -> dict:
        if register.incident is None:
            raise HTTPException(409, "Configure an incident owner and exercise target first")
        target = timedelta(minutes=register.incident.exercise_target_minutes)
        try:
            awareness = payload.awareness_at.astimezone(UTC)
            elapsed = payload.escalation_at.astimezone(UTC) - awareness
            due = awareness + target
        except OverflowError:
            raise HTTPException(422, "Exercise timestamp is out of range") from None
        return {
            "exercise_only": True,
            "awareness_at": awareness,
            "exercise_due_at": due,
            "elapsed_seconds": elapsed.total_seconds(),
            "within_exercise_target": elapsed <= target,
        }

    return router
