"""Stream one input column into email-only decision reports."""

import csv
import json
import logging
from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from oikko_email.campaigns.decision import Decision
from oikko_email.campaigns.profile import PROFILES, Profile
from oikko_email.campaigns.suppression import Suppression
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxLookup
from oikko_email.verification.routing import RoutingLookup
from oikko_email.workflow import evaluate_address

FIELDS = (
    "source_row",
    "original_email",
    "normalized_email",
    "verification_status",
    "campaign_decision",
    "recommended_action",
    "reason_codes",
    "campaign_rules_version",
)
CAMPAIGN_FIELDS = (
    *FIELDS,
    "email_type",
    "targetability_score",
    "domain_category",
    "did_you_mean",
    "domain_dataset_version",
    "requires_smtputf8",
    "routing_status",
    "verification_substatus",
    "mailbox_status",
    "mailbox_confidence_score",
    "sender_risk_score",
    "spam_trap_status",
    "score_model_version",
)
# Customer-facing CSV and API columns. Canonical addresses stay internal to deduplication.
PUBLIC_FIELDS = tuple(field for field in CAMPAIGN_FIELDS if field != "normalized_email")
RELEASE_FIELDS = ("release_status", "release_reasons")
REPORTS = ("full", "targets", "review", "rejected")
MAX_ROWS = 250_000
MAX_BYTES = 128 * 1024 * 1024
logger = logging.getLogger(__name__)


def safe_cell(value: str) -> str:
    stripped = value.lstrip(" ")
    if stripped.startswith(tuple("=+-@\t\r\n＝＋－＠")):
        return "'" + value
    return value


def verify_file(
    source: Path,
    column: str,
    output: Path,
    lookup: RoutingLookup | None = None,
    suppression: Suppression | None = None,
    mailbox_lookup: MailboxLookup | None = None,
    profile: Profile = PROFILES["conservative"],
) -> dict[str, int]:
    if source.stat().st_size > MAX_BYTES:
        raise ValueError("Input exceeds 128 MiB")
    if output.exists():
        raise ValueError("Output directory already exists. Choose a new directory.")

    started = monotonic()
    parse_address = lru_cache(maxsize=16_384)(inspect_address)
    observations: dict[str, Decision] = {}
    exported_targets: set[str] = set()

    counts: Counter[str] = Counter(dict.fromkeys(REPORTS, 0))
    output.parent.mkdir(parents=True, exist_ok=True)
    with (
        TemporaryDirectory(dir=output.parent) as temporary,
        source.open(encoding="utf-8-sig", newline="") as handle,
    ):
        work = Path(temporary) / "reports"
        work.mkdir()

        reader = csv.reader(handle, strict=True)
        header = next(reader, [])
        if header.count(column) != 1:
            raise ValueError("The email column must appear exactly once in the header")
        index = header.index(column)
        with ExitStack() as stack:
            writers = {
                kind: csv.DictWriter(
                    stack.enter_context(
                        (work / f"{kind}.csv").open("w", encoding="utf-8", newline="")
                    ),
                    fieldnames=PUBLIC_FIELDS,
                )
                for kind in REPORTS
            }
            for writer in writers.values():
                writer.writeheader()
            lossless = stack.enter_context((work / "full.jsonl").open("w", encoding="utf-8"))
            for number, values in enumerate(reader, start=2):
                if number > MAX_ROWS + 1:
                    raise ValueError("Input exceeds 250,000 data rows")
                raw = values[index] if index < len(values) else ""
                address = parse_address(raw)
                if address.normalized and address.normalized in observations:
                    decision = observations[address.normalized]
                else:
                    decision = evaluate_address(
                        address, lookup, suppression, mailbox_lookup, profile
                    )
                    if mailbox_lookup and address.normalized:
                        observations[address.normalized] = decision
                record = {
                    "source_row": number,
                    "original_email": raw,
                    "normalized_email": address.normalized,
                    **asdict(decision),
                }
                lossless.write(json.dumps(record, ensure_ascii=False) + "\n")
                export = {
                    **{key: record[key] for key in PUBLIC_FIELDS},
                    "original_email": safe_cell(raw),
                    "reason_codes": "|".join(decision.reason_codes),
                    "did_you_mean": safe_cell(decision.did_you_mean or ""),
                }
                kind = {"TARGET": "targets", "REVIEW": "review", "REJECT": "rejected"}[
                    decision.campaign_decision
                ]
                writers["full"].writerow(export)
                counts["full"] += 1
                if kind == "targets" and address.normalized:
                    if address.normalized in exported_targets:
                        continue
                    exported_targets.add(address.normalized)
                writers[kind].writerow(export)
                counts[kind] += 1
        work.rename(output)
    logger.info(
        "report_complete rows=%d targets=%d review=%d rejected=%d elapsed_ms=%d",
        counts["full"],
        counts["targets"],
        counts["review"],
        counts["rejected"],
        int((monotonic() - started) * 1000),
    )
    return dict(counts)
