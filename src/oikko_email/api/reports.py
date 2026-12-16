"""Build and query a read-only snapshot of completed verification results."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from oikko_email.lists.report import CAMPAIGN_FIELDS, FIELDS

PROJECTIONS = ", ".join(CAMPAIGN_FIELDS)


def snapshot_projection(connection: sqlite3.Connection) -> str:
    available = {row["name"] for row in connection.execute("PRAGMA table_info(report)")}
    return ", ".join(
        field if field in available else f"NULL AS {field}" for field in CAMPAIGN_FIELDS
    )


DECISIONS = ("TARGET", "REVIEW", "REJECT")


def open_snapshot(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True, check_same_thread=False
    )
    connection.row_factory = sqlite3.Row
    return connection


def import_report(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        snapshot = Path(directory) / "report.sqlite3"
        snapshot.touch(mode=0o600)
        with closing(sqlite3.connect(snapshot)) as connection:
            connection.execute("""
                CREATE TABLE report (
                    source_row INTEGER PRIMARY KEY CHECK (source_row > 0),
                    original_email TEXT NOT NULL, normalized_email TEXT,
                    verification_status TEXT NOT NULL
                      CHECK (verification_status IN ('VALID','INVALID','UNKNOWN','ACCEPT_ALL')),
                    campaign_decision TEXT NOT NULL
                      CHECK (campaign_decision IN ('TARGET','REVIEW','REJECT')),
                    recommended_action TEXT NOT NULL, reason_codes TEXT NOT NULL,
                    campaign_rules_version TEXT NOT NULL,
                    email_type TEXT, targetability_score INTEGER, domain_category TEXT,
                    did_you_mean TEXT, domain_dataset_version TEXT,
                    requires_smtputf8 INTEGER, routing_status TEXT,
                    verification_substatus TEXT, mailbox_status TEXT,
                    mailbox_confidence_score INTEGER,
                    sender_risk_score INTEGER, spam_trap_status TEXT, score_model_version TEXT
                )
            """)
            with source.open(encoding="utf-8-sig") as handle, connection:
                for line_number, line in enumerate(handle, 1):
                    try:
                        record = json.loads(line)
                        codes = record["reason_codes"]
                        if not isinstance(codes, list) or not all(
                            isinstance(code, str) for code in codes
                        ):
                            raise ValueError
                        record["reason_codes"] = json.dumps(codes)
                        connection.execute(
                            f"INSERT INTO report ({PROJECTIONS}) VALUES "
                            f"({', '.join('?' for _ in CAMPAIGN_FIELDS)})",
                            [
                                record[field] if field in FIELDS else record.get(field)
                                for field in CAMPAIGN_FIELDS
                            ],
                        )
                    except (KeyError, TypeError, ValueError, sqlite3.IntegrityError):
                        raise ValueError(f"Invalid report record on line {line_number}") from None
                connection.execute(
                    "CREATE INDEX report_decision ON report (campaign_decision, source_row)"
                )
                connection.execute(
                    "CREATE INDEX report_status ON report (verification_status, source_row)"
                )
        snapshot.replace(destination)


def result_record(row: sqlite3.Row) -> dict:
    record = dict(row)
    record.pop("normalized_email", None)
    record["reason_codes"] = json.loads(record["reason_codes"])
    if record.get("requires_smtputf8") is not None:
        record["requires_smtputf8"] = bool(record["requires_smtputf8"])
    return record
