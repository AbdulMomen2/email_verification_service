"""Read reviewed evidence metadata from an operator-managed register."""

import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceRecord(StrictModel):
    artifact_reference: str = Field(min_length=1, max_length=180)
    owner: str = Field(min_length=1, max_length=100)
    reviewed_on: date | None = None
    expires_on: date | None = None
    issued_on: date | None = None

    @model_validator(mode="after")
    def dates_are_ordered(self):
        if self.issued_on and self.reviewed_on and self.issued_on > self.reviewed_on:
            raise ValueError("Evidence issuance must precede review")
        if self.expires_on and self.reviewed_on and self.expires_on < self.reviewed_on:
            raise ValueError("Evidence expiry must follow review")
        return self


class Vendor(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    purpose: str = Field(min_length=1, max_length=200)
    data_categories: list[str] = Field(min_length=1, max_length=12)
    processing_regions: list[str] = Field(min_length=1, max_length=12)
    terms_url: HttpUrl
    reviewed_on: date
    approved_for_publication: bool = False

    @model_validator(mode="after")
    def require_safe_terms_link(self):
        if self.terms_url.scheme != "https" or self.terms_url.username or self.terms_url.password:
            raise ValueError("Use an HTTPS URL without credentials")
        return self


class IncidentPolicy(StrictModel):
    owner_role: str = Field(min_length=1, max_length=100)
    contact_reference: str = Field(min_length=1, max_length=150)
    exercise_target_minutes: int = Field(ge=1, le=10_080)
    agreement_reference: str | None = Field(default=None, min_length=1, max_length=180)
    committed_notification_minutes: int | None = Field(default=None, ge=1, le=10_080)

    @model_validator(mode="after")
    def commitment_requires_reference(self):
        if self.committed_notification_minutes is not None and not self.agreement_reference:
            raise ValueError("Notification commitment requires signed agreement reference")
        return self


class SecurityRegister(StrictModel):
    evidence: dict[str, EvidenceRecord] = Field(default_factory=dict)
    vendors: list[Vendor] = Field(default_factory=list, max_length=100)
    published_on: date | None = None
    baa_applicability: Literal["undetermined", "required", "not_applicable"] = "undetermined"
    incident: IncidentPolicy | None = None

    @model_validator(mode="after")
    def validate_gates(self):
        known = {key for group in CONTROLS.values() for key, _ in group}
        if unknown := self.evidence.keys() - known:
            raise ValueError("Unknown evidence gates: " + ", ".join(sorted(unknown)))
        if self.published_on and not any(
            vendor.approved_for_publication for vendor in self.vendors
        ):
            raise ValueError("A published register must have approved vendors")
        return self


# The two independent assurance artifacts use the checklist's one-year recency window.
CONTROLS = {
    "13": (
        ("scope", "Defined audit scope and assigned owners"),
        ("operating_evidence", "Control operating evidence and remediation"),
        ("attestation", "Independent SOC 2 Type II report or ISO/IEC 27001 certificate"),
        ("penetration_test", "Independent penetration-test summary"),
    ),
    "14": (
        ("data_flows", "Approved data flow inventory"),
        ("dpa", "Signed data processing agreement and applicable transfer terms"),
        ("residency", "Regional placement, failover, and restore evidence"),
        ("baa", "Signed BAA or counsel-reviewed applicability decision"),
    ),
    "15": (
        ("transport_tls", "Staging API and database TLS tests"),
        ("at_rest", "AES-256 storage, snapshot, export and backup encryption"),
        ("key_access", "Least-privilege key and secrets policy"),
        ("rotation_restore", "Successful rotation and restore drill"),
    ),
    "17": (
        ("inventory", "Reviewed and published subprocessor register"),
        ("signed_terms", "Signed terms and counsel-approved notification commitments"),
        ("incident_plan", "Assigned incident owner, contacts and escalation plan"),
        ("tabletop", "Timed tabletop and corrective actions"),
    ),
}

DATA_FLOWS = (
    (
        "CSV intake",
        "API and worker",
        "Selected email and source position",
        "Use the tenant region. Bulk jobs discard processed input after committing a row.",
    ),
    (
        "Verification jobs",
        "PostgreSQL",
        "Addresses, evidence and decisions",
        "Pin database, replicas, snapshots and restore targets to the approved region.",
    ),
    (
        "Mail routing",
        "DNS resolver",
        "Recipient domain",
        "Inventory resolver location, logging and subprocessors.",
    ),
    (
        "Job callbacks",
        "Configured HTTPS receiver",
        "Job ID, counts and state",
        "Approve receiver location. Callback payloads omit recipient addresses.",
    ),
    (
        "Result exports",
        "Customer browser or API client",
        "Selected email and decision data",
        "Account for destination access and client retention.",
    ),
    (
        "Telemetry and support",
        "Logs and privileged support",
        "Operational metadata and authorized access",
        "Document log region, support locations and access reviews.",
    ),
    (
        "Report snapshots",
        "Optional SQLite report service",
        "Selected emails and campaign evidence",
        "Include mounted snapshot, copies, backups and retention in the regional inventory.",
    ),
)


def register_from_environment() -> SecurityRegister:
    filename = os.getenv("OIKKO_SECURITY_REGISTER")
    if not filename:
        return SecurityRegister()
    try:
        with Path(filename).open("rb") as source:
            document = source.read(256 * 1024 + 1)
        if len(document) > 256 * 1024:
            raise ValueError
        return SecurityRegister.model_validate_json(document)
    except (OSError, ValueError):
        raise ValueError("Security register is unreadable or invalid") from None


def public_inventory(register: SecurityRegister, today: date) -> dict:
    published = register.published_on
    if published is None or published > today:
        return {"published_on": None, "vendors": []}
    vendors = [
        vendor.model_dump(mode="json", exclude={"approved_for_publication"})
        for vendor in register.vendors
        if vendor.approved_for_publication and vendor.reviewed_on <= published
    ]
    return {"published_on": published if vendors else None, "vendors": vendors}


def assess_register(register: SecurityRegister, today: date | None = None) -> list[dict]:
    today = today or datetime.now(UTC).date()
    blocks = []
    for number, controls in CONTROLS.items():
        gates = []
        for key, label in controls:
            record = register.evidence.get(key)
            status = "missing"
            if record:
                minimum_date = (
                    (today - timedelta(days=365))
                    if key in {"attestation", "penetration_test"}
                    else None
                )
                if (
                    not record.reviewed_on
                    or record.reviewed_on > today
                    or (minimum_date and (not record.issued_on or record.issued_on > today))
                ):
                    status = "pending_review"
                elif (record.expires_on and record.expires_on < today) or (
                    minimum_date and record.issued_on and record.issued_on < minimum_date
                ):
                    status = "expired"
                else:
                    status = "reviewed"
                if status == "reviewed" and (
                    (key == "baa" and register.baa_applicability == "undetermined")
                    or (key == "inventory" and not public_inventory(register, today)["vendors"])
                    or (key == "incident_plan" and not register.incident)
                    or (
                        key == "signed_terms"
                        and not (
                            register.incident
                            and register.incident.agreement_reference
                            and register.incident.committed_notification_minutes is not None
                        )
                    )
                ):
                    status = "pending_review"
            gates.append({"key": key, "label": label, "status": status, "record": record})
        blocks.append({"number": number, "gates": gates})
    return blocks
