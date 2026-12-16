"""Any-format list input: parse files or pasted text and detect column roles."""

from oikko_email.ingest.mapping import FIELDS, Mapping, detect_mapping, records
from oikko_email.ingest.reader import IngestError, Table, read_table

__all__ = ["FIELDS", "IngestError", "Mapping", "Table", "detect_mapping", "read_table", "records"]
