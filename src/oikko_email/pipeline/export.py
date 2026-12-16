"""CSV exports: every source column, then Oikko result columns (spreadsheet-safe)."""

import csv
import io
from collections.abc import Iterator

from oikko_email.lists.report import safe_cell
from oikko_email.pipeline.advice import advice

VERIFY_COLUMNS = (
    ("oikko_status", "status"),
    ("oikko_sub_status", "sub_status"),
    ("oikko_confidence", "confidence"),
    ("oikko_is_catch_all", "is_catch_all"),
    ("oikko_free_provider", "free_provider"),
    ("oikko_role", "role"),
    ("oikko_disposable", "disposable"),
    ("oikko_did_you_mean", "did_you_mean"),
    ("oikko_mx_host", "mx_host"),
    ("oikko_provider_class", "provider_class"),
    ("oikko_reasons", "reasons"),
    ("oikko_final", "final"),
    ("oikko_verified_at", "verified_at"),
    ("oikko_send", "send"),
    ("oikko_credits", "credits"),
)
FIND_COLUMNS = (
    ("oikko_found_email", "email"),
    ("oikko_find_status", "status"),
    ("oikko_find_sub_status", "sub_status"),
    ("oikko_confidence", "confidence"),
    ("oikko_pattern", "pattern"),
    ("oikko_source", "source"),
    ("oikko_mail_domain", "mail_domain"),
    ("oikko_evidence", "evidence"),
)


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        parts = [
            item.get("source_url") or item.get("source_type", "")
            if isinstance(item, dict)
            else item
            for item in value
        ]
        return safe_cell("; ".join(str(part) for part in parts if part))
    return safe_cell(str(value))


def result_cells(result: dict, job_type: str) -> list[str]:
    result = {**result, "credits": int(bool(result.get("billable"))),
              "send": advice(result.get("status", ""))}  # fmt: skip
    if job_type == "verify":
        return [_cell(result.get(key)) for _, key in VERIFY_COLUMNS]
    if result.get("mode") == "verify":
        # find_missing rows that already had an email were verified instead.
        find = {"email": result.get("normalized"), "status": "existing_email",
                "sub_status": "", "confidence": result.get("confidence"), "pattern": None,
                "source": "input", "mail_domain": result.get("mail_domain")}  # fmt: skip
        verification = result
    else:
        find = result
        verification = result.get("verification") or {}
    cells = [_cell(find.get(key)) for _, key in FIND_COLUMNS]
    cells.append(_cell(verification.get("status")))
    cells.append(_cell(verification.get("sub_status")))
    cells.append(_cell(result["send"]))
    cells.append(_cell(result["credits"]))
    return cells


def header(columns: list[str], job_type: str) -> list[str]:
    if job_type == "verify":
        extra = [name for name, _ in VERIFY_COLUMNS]
    else:
        extra = [name for name, _ in FIND_COLUMNS] + [
            "oikko_verifier_status",
            "oikko_verifier_sub_status",
            "oikko_send",
            "oikko_credits",
        ]
    return [_cell(column) for column in columns] + extra


def stream_csv(
    columns: list[str], source_rows: list[list[str]], results, job_type: str
) -> Iterator[str]:
    """`results` yields (row_no, result) in row order."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header(columns, job_type))
    yield buffer.getvalue()
    for row_no, result in results:
        buffer.seek(0)
        buffer.truncate()
        source = source_rows[row_no] if row_no < len(source_rows) else []
        writer.writerow([_cell(value) for value in source] + result_cells(result, job_type))
        yield buffer.getvalue()


def csv_lines(columns: list[str], rows) -> Iterator[str]:
    """Plain rows as CSV text, with the same protection against spreadsheet formulas."""
    yield ",".join(columns) + "\r\n"
    for row in rows:
        buffer = io.StringIO()
        csv.writer(buffer).writerow([_cell(value) for value in row])
        yield buffer.getvalue()
