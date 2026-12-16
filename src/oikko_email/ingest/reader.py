"""Read CSV, TSV, semicolon/pipe files, XLSX, JSON or pasted text into a table.

The reader never assumes column names. It sniffs encoding and delimiter, detects
whether the first row is a header, and keeps every source row and column so
exports can pass them through unchanged.
"""

import csv
import io
import json
import re
from dataclasses import dataclass, field

MAX_COLUMNS = 512
MAX_CELL = 32_768
EMAIL_LIKE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
URL_LIKE = re.compile(r"^(https?://|www\.)", re.I)
DOMAIN_LIKE = re.compile(r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.I)
NUMBER_LIKE = re.compile(r"^[\d\s()+.,-]{3,}$")


def cell_kind(value: str) -> str:
    value = value.strip()
    if not value:
        return "empty"
    if EMAIL_LIKE.fullmatch(value):
        return "email"
    if DOMAIN_LIKE.match(value) and " " not in value:
        return "url"
    if NUMBER_LIKE.match(value):
        return "number"
    return "text"


class IngestError(ValueError):
    pass


@dataclass
class Table:
    columns: list[str]
    rows: list[list[str]]
    format: str
    encoding: str = "utf-8"
    delimiter: str | None = None
    has_header: bool = True
    warnings: list[str] = field(default_factory=list)

    def preview(self, limit: int = 20) -> list[list[str]]:
        return self.rows[:limit]


def _decode(data: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "utf-16"):
        if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        try:
            return data.decode(encoding), encoding.replace("-sig", "")
        except UnicodeDecodeError:
            continue
    try:
        return data.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def _looks_like_data(first: list[str], rest: list[list[str]]) -> bool:
    """A first row holding emails, URLs or numbers like the rows below it is data."""
    for index, cell in enumerate(first):
        kind = cell_kind(cell)
        if kind not in {"email", "url", "number"}:
            continue
        below = [cell_kind(row[index]) for row in rest[:50] if index < len(row) and row[index]]
        if not below or below.count(kind) / len(below) >= 0.5:
            return True
    return False


def _normalise(rows: list[list[str]], fmt: str, **meta) -> Table:
    rows = [
        [("" if cell is None else str(cell)).strip()[:MAX_CELL] for cell in row] for row in rows
    ]
    while rows and not any(rows[-1]):
        rows.pop()
    if not rows:
        raise IngestError("The input has no rows")
    width = max(len(row) for row in rows)
    if width > MAX_COLUMNS:
        raise IngestError(f"The input has more than {MAX_COLUMNS} columns")
    rows = [row + [""] * (width - len(row)) for row in rows]
    has_header = not _looks_like_data(rows[0], rows[1:])
    if has_header:
        columns = rows[0]
        body = rows[1:]
    else:
        columns = [""] * width
        body = rows
    seen: dict[str, int] = {}
    names = []
    for index, name in enumerate(columns, start=1):
        name = name or f"Column {index}"
        count = seen.get(name.lower(), 0)
        seen[name.lower()] = count + 1
        names.append(name if count == 0 else f"{name} ({count + 1})")
    body = [row for row in body if any(row)]
    return Table(names, body, fmt, has_header=has_header, **meta)


def _read_delimited(text: str, encoding: str, delimiter: str | None) -> Table:
    sample = text[:65_536]
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
            if "\t" in sample and "," not in sample:
                delimiter = "\t"
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        rows = list(reader)
    except csv.Error as error:
        raise IngestError(f"Could not parse the file: {error}") from error
    fmt = {"\t": "tsv", ",": "csv"}.get(delimiter, "delimited")
    return _normalise(rows, fmt, encoding=encoding, delimiter=delimiter)


def _read_xlsx(data: bytes) -> Table:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises many types for corrupt files
        raise IngestError("Could not open the spreadsheet") from error
    sheet = workbook.worksheets[0]
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    sheets, title = len(workbook.sheetnames), sheet.title
    workbook.close()
    table = _normalise(rows, "xlsx")
    if sheets > 1:
        table.warnings.append(f"Read the first sheet ({title}) only")
    return table


def _read_json(text: str) -> Table:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise IngestError("Invalid JSON") from error
    if isinstance(payload, dict):
        payload = payload.get("rows") or payload.get("data") or payload.get("items")
    if not isinstance(payload, list) or not payload:
        raise IngestError("JSON input must be a non-empty array")
    if all(isinstance(item, str) for item in payload):
        return _normalise([[item] for item in payload], "json")
    if not all(isinstance(item, dict) for item in payload):
        raise IngestError("JSON array items must all be objects or all be strings")
    columns: list[str] = []
    for item in payload:
        for key in item:
            if key not in columns:
                columns.append(str(key))
    rows = [[item.get(column, "") for column in columns] for item in payload]
    table = _normalise([columns, *rows], "json")
    return table


def read_table(data: bytes, filename: str | None = None, *, delimiter: str | None = None) -> Table:
    """Parse uploaded bytes or pasted text. The filename only hints at the format."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")) or data[:4] == b"PK\x03\x04":
        return _read_xlsx(data)
    if name.endswith(".xls"):
        raise IngestError("Legacy .xls files are not supported; save as .xlsx or CSV")
    text, encoding = _decode(data)
    stripped = text.lstrip()
    if name.endswith(".json") or stripped.startswith(("[", "{")):
        return _read_json(text)
    if name.endswith(".tsv"):
        delimiter = "\t"
    return _read_delimited(text, encoding, delimiter)
