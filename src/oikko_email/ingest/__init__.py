"""Any-format list input: parse files or pasted text and detect column roles."""

from oikko_email.ingest.mapping import (
    FIELDS,
    Mapping,
    Record,
    detect_mapping,
    record_of,
    records,
)
from oikko_email.ingest.reader import IngestError, Table, read_table

__all__ = [
    "FIELDS",
    "IngestError",
    "Mapping",
    "Record",
    "Table",
    "detect_mapping",
    "read_table",
    "record_of",
    "records",
]
