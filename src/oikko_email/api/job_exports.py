"""Shared spreadsheet-safe streaming for job exports."""

import csv
import logging
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from io import StringIO
from uuid import UUID

import psycopg
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from oikko_email.campaigns.release import gate, is_synthetic
from oikko_email.campaigns.suppression import Suppression
from oikko_email.lists.report import PUBLIC_FIELDS, RELEASE_FIELDS, safe_cell

EXPORT_FIELDS = (*PUBLIC_FIELDS, *RELEASE_FIELDS)

logger = logging.getLogger(__name__)


def current_suppression(store, tenant: str, job_id: UUID) -> Suppression | None:
    """Load the tenant's list at export time. Refuse the export when it is unreadable."""
    from oikko_email.saas.store import AppStore

    try:
        return AppStore(store).suppression(tenant)
    except (ValueError, OSError, csv.Error):
        logger.error("verification_export_suppression_unavailable job=%s", job_id)
        raise HTTPException(
            503, "The current suppression list is unavailable. Export refused."
        ) from None


def with_release(
    records: Iterable[dict],
    suppression: Suppression | None,
    route: str | None,
    *,
    targets_only: bool,
) -> Iterator[dict]:
    """Annotate rows with the current release decision and drop held rows from Target files."""
    now = datetime.now(UTC)
    for record in records:
        result = gate(record, suppression, now=now, evidence_route=route)
        # Synthetic lab Targets stay downloadable in synthetic-named files, marked HELD.
        lab_only = is_synthetic(route) and result.reasons == ("SYNTHETIC_EVIDENCE",)
        if targets_only and not (result.released or lab_only):
            continue
        yield {
            **record,
            "release_status": result.status,
            "release_reasons": "|".join(result.reasons),
        }


def job_csv(records: Iterable[dict], filename: str) -> StreamingResponse:
    def stream() -> Iterator[str]:
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(EXPORT_FIELDS)
        try:
            for record in records:
                row = {**record, "reason_codes": "|".join(record["reason_codes"])}
                writer.writerow(
                    safe_cell(str(row[field])) if row.get(field) is not None else ""
                    for field in EXPORT_FIELDS
                )
                if buffer.tell() >= 64 * 1024:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate()
        except psycopg.Error as error:
            logger.error("verification_export_failed type=%s", type(error).__name__)
            raise RuntimeError("Export interrupted") from None
        if buffer.tell():
            yield buffer.getvalue()

    return StreamingResponse(
        stream(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
