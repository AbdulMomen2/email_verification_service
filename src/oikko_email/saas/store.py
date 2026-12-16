"""Tenant-scoped persistence for lists, suppression, evidence, runs and campaigns.

Every query is scoped by the workspace tenant. Campaign rules stay in
`campaigns/`; this module only loads facts and applies those rules.
"""

import csv
import hashlib
import json
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import StringIO
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from oikko_email.campaigns.decision import ROUTABLE, decide
from oikko_email.campaigns.holds import POLICY_HOLD_CODES, describe
from oikko_email.campaigns.profile import PROFILES
from oikko_email.campaigns.release import (
    RELEASE_RULES_VERSION,
    ReleaseDecision,
    eligibility,
    gate,
    is_degraded,
    max_wave,
    release_blockers,
)
from oikko_email.campaigns.suppression import Suppression, tenant_suppression
from oikko_email.jobs.pipeline import PipelineStore
from oikko_email.jobs.store import JobStore
from oikko_email.lists.report import safe_cell
from oikko_email.saas.outcomes import (
    ATTEMPT_CLASSES,
    OUTCOME_RULES_VERSION,
    SUPPRESSING,
    parse_events,
    summarize,
)
from oikko_email.saas.suppression_store import SuppressionStore
from oikko_email.saas.vendors import MAPPING_VERSION, parse_vendor_csv
from oikko_email.verification.address import inspect_address
from oikko_email.verification.mailbox import MailboxEvidence
from oikko_email.verification.routing import RETRYABLE_ROUTING

MAX_LIST_ROWS = 250_000
EVIDENCE_ROUTE = "evidence-import-v1"
DEFAULT_EVIDENCE_DAYS = 30
VERIFY_PRICE_PER_1000 = 8.0  # Public Bouncer list price, Nov 2026; shown as an estimate only.


class NotFound(Exception):
    pass


class Conflict(Exception):
    def __init__(self, message: str, code: str = "CONFLICT") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


WAVE_COLUMNS = """id, campaign_id, wave, status, job_id, row_count, manifest, created_at, sent_at,
    approved_at, csv_sha256, handed_off_at, stale_reasons, esp_preview, reconciled_at,
    reconciliation"""


def _render_release(campaign: dict, rows: list[dict]) -> bytes:
    """The exact handoff file: current contact details, one line per recipient, sorted."""
    columns = campaign.get("list_columns") or sorted(
        {key for row in rows for key in (row["live_fields"] or {})}
    )
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(["email", *columns])
    for row in sorted(rows, key=lambda row: row["normalized_email"]):
        fields = row["live_fields"] or {}
        writer.writerow(
            [safe_cell(row["live_email"] or ""), *(safe_cell(fields.get(c, "")) for c in columns)]
        )
    return buffer.getvalue().encode()


def _stale_message(problems: Counter) -> str:
    detail = ", ".join(
        f"{describe(code)['label'].lower()} ({count})" for code, count in problems.most_common()
    )
    return f"This wave is no longer current and was invalidated: {detail}. Prepare a new wave."


def _normalize_suppression(scope: str, value: str) -> str | None:
    value = value.strip()
    if scope == "EMAIL":
        return inspect_address(value).normalized
    if scope == "DOMAIN" and value and "@" not in value:
        return inspect_address(f"suppression@{value.lstrip('@')}").domain
    return None


def _csv_rows(text: str) -> tuple[list[str], Iterator[list[str]]]:
    reader = csv.reader(StringIO(text.lstrip("﻿")), strict=True)
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("The file is empty") from None
    return [name.strip() for name in header], reader


SUPPRESSED = """EXISTS (SELECT 1 FROM app_suppressions s WHERE s.tenant = %(tenant)s AND (
    (s.scope = 'EMAIL' AND s.value = c.normalized_email) OR
    (s.scope = 'DOMAIN' AND s.value = split_part(c.normalized_email, '@', 2))))"""


class AppStore:
    def __init__(self, jobs: JobStore) -> None:
        self.jobs = jobs
        self.pipeline = PipelineStore(jobs)

    # ----- lists and contacts -------------------------------------------------

    def create_list(
        self, tenant: str, name: str, description: str, filename: str, email_column: str, text: str
    ) -> dict:
        header, rows = _csv_rows(text)
        if header.count(email_column) != 1:
            raise ValueError("Choose a column that appears exactly once in the header")
        index = header.index(email_column)
        others = [(i, column) for i, column in enumerate(header) if i != index and column]
        list_id = uuid4()
        count = 0
        with self.jobs.connect() as connection:
            connection.execute(
                """INSERT INTO app_lists (id, tenant, name, description, source_filename,
                   email_column, columns) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (
                    list_id,
                    tenant,
                    name,
                    description,
                    filename,
                    email_column,
                    Jsonb([column for _, column in others]),
                ),
            )
            with connection.cursor().copy(
                "COPY app_contacts (list_id, row_number, email, normalized_email, fields) "
                "FROM STDIN"
            ) as copy:
                try:
                    for values in rows:
                        if not any(value.strip() for value in values):
                            continue
                        count += 1
                        if count > MAX_LIST_ROWS:
                            raise ValueError("Lists are limited to 250,000 rows")
                        raw = values[index].strip() if index < len(values) else ""
                        fields = {
                            column: values[i].strip() for i, column in others if i < len(values)
                        }
                        copy.write_row(
                            (list_id, count, raw, inspect_address(raw).normalized, Jsonb(fields))
                        )
                except csv.Error as error:
                    raise ValueError(f"Malformed CSV near line {count + 2}") from error
            if count == 0:
                raise ValueError("The file has no data rows")
            connection.execute(
                "UPDATE app_lists SET next_row = %s WHERE id = %s", (count + 1, list_id)
            )
        return self.get_list(tenant, list_id)

    def lists(self, tenant: str) -> list[dict]:
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT l.id, l.name, l.description, l.source_filename, l.email_column,
                       l.created_at, l.updated_at,
                       (SELECT count(*) FROM app_contacts c WHERE c.list_id = l.id) AS contacts,
                       run.job_id AS latest_run_id, run.profile AS latest_run_profile,
                       job.state AS latest_run_state, job.counts AS latest_run_counts,
                       run.created_at AS latest_run_at
                   FROM app_lists l
                   LEFT JOIN LATERAL (SELECT * FROM app_runs r WHERE r.list_id = l.id
                       ORDER BY r.created_at DESC LIMIT 1) run ON true
                   LEFT JOIN verification_jobs job ON job.id = run.job_id
                   WHERE l.tenant = %s ORDER BY l.created_at DESC""",
                (tenant,),
            ).fetchall()

    def get_list(self, tenant: str, list_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            row = connection.execute(
                """SELECT l.*, count(c.id) AS contacts,
                       count(DISTINCT c.normalized_email) AS unique_emails,
                       count(c.id) FILTER (WHERE c.normalized_email IS NULL) AS invalid_syntax,
                       max(c.updated_at) AS contacts_updated_at
                   FROM app_lists l LEFT JOIN app_contacts c ON c.list_id = l.id
                   WHERE l.tenant = %s AND l.id = %s GROUP BY l.id""",
                (tenant, list_id),
            ).fetchone()
            if row is None:
                raise NotFound
            row["suppressed"] = connection.execute(
                f"SELECT count(*) AS n FROM app_contacts c WHERE c.list_id = %(list)s "
                f"AND {SUPPRESSED}",
                {"list": list_id, "tenant": tenant},
            ).fetchone()["n"]
        row["duplicates"] = row["contacts"] - row["invalid_syntax"] - row["unique_emails"]
        row.pop("tenant", None)
        return row

    def update_list(self, tenant: str, list_id: UUID, name: str, description: str) -> dict:
        with self.jobs.connect() as connection:
            updated = connection.execute(
                """UPDATE app_lists SET name = %s, description = %s, updated_at = now()
                   WHERE tenant = %s AND id = %s""",
                (name, description, tenant, list_id),
            ).rowcount
        if not updated:
            raise NotFound
        return self.get_list(tenant, list_id)

    def delete_list(self, tenant: str, list_id: UUID) -> None:
        with self.jobs.connect() as connection:
            connection.execute(
                """DELETE FROM verification_jobs WHERE tenant = %s AND id IN
                   (SELECT job_id FROM app_runs WHERE list_id = %s)""",
                (tenant, list_id),
            )
            if not connection.execute(
                "DELETE FROM app_lists WHERE tenant = %s AND id = %s", (tenant, list_id)
            ).rowcount:
                raise NotFound

    def _owned_list(self, connection, tenant: str, list_id: UUID, lock: bool = False) -> dict:
        row = connection.execute(
            "SELECT * FROM app_lists WHERE tenant = %s AND id = %s"
            + (" FOR UPDATE" if lock else ""),
            (tenant, list_id),
        ).fetchone()
        if row is None:
            raise NotFound
        return row

    def latest_run(
        self,
        connection,
        tenant: str,
        list_id: UUID,
        profile: str | None = None,
        *,
        completed: bool = True,
    ) -> dict | None:
        return connection.execute(
            """SELECT r.*, j.state, j.counts, j.mailbox_route, j.campaign_rules_version,
                      j.updated_at AS finished_at
               FROM app_runs r JOIN verification_jobs j ON j.id = r.job_id
               WHERE r.tenant = %s AND r.list_id = %s
                 AND (%s::text IS NULL OR r.profile = %s)
                 AND (NOT %s OR j.state = 'COMPLETED')
               ORDER BY r.created_at DESC LIMIT 1""",
            (tenant, list_id, profile, profile, completed),
        ).fetchone()

    def contacts(
        self,
        tenant: str,
        list_id: UUID,
        *,
        q: str = "",
        decision: str | None = None,
        sort: str = "row_asc",
        page: int = 1,
        size: int = 50,
    ) -> dict:
        with self.jobs.connect() as connection:
            listing = self._owned_list(connection, tenant, list_id)
            run = self.latest_run(connection, tenant, list_id)
            params = {
                "tenant": tenant,
                "list": list_id,
                "job": run["job_id"] if run else None,
                "q": f"%{q.strip().lower()}%",
                "decision": decision,
                "limit": size,
                "offset": (page - 1) * size,
            }
            filters = ["c.list_id = %(list)s"]
            if q.strip():
                filters.append("(lower(c.email) LIKE %(q)s OR lower(c.fields::text) LIKE %(q)s)")
            if decision == "UNVERIFIED":
                filters.append("res.decision IS NULL")
            elif decision == "SUPPRESSED":
                filters.append(SUPPRESSED)
            elif decision:
                filters.append("res.decision = %(decision)s")
            order = {
                "row_asc": "c.row_number ASC",
                "row_desc": "c.row_number DESC",
                "email_asc": "c.email ASC, c.row_number",
                "score_desc": "(res.payload->>'targetability_score')::int DESC NULLS LAST, "
                "c.row_number",
                "updated_desc": "c.updated_at DESC, c.row_number",
            }.get(sort, "c.row_number ASC")
            joins = """FROM app_contacts c
                LEFT JOIN app_run_rows rr ON rr.job_id = %(job)s AND rr.contact_id = c.id
                LEFT JOIN verification_job_rows res
                    ON res.job_id = rr.job_id AND res.source_row = rr.source_row"""
            where = " AND ".join(filters)
            total = connection.execute(
                f"SELECT count(*) AS n {joins} WHERE {where}", params
            ).fetchone()["n"]
            rows = connection.execute(
                f"""SELECT c.id, c.row_number, c.email, c.fields, c.created_at, c.updated_at,
                       res.decision, res.payload - 'normalized_email' AS result,
                       {SUPPRESSED} AS suppressed,
                       ev.mailbox AS evidence_mailbox, ev.vendor_status AS evidence_status,
                       ev.expires_at AS evidence_expires_at
                   {joins}
                   LEFT JOIN LATERAL (SELECT e.mailbox, e.vendor_status, e.expires_at
                       FROM app_evidence e WHERE e.tenant = %(tenant)s
                       AND e.normalized_email = c.normalized_email
                       ORDER BY e.observed_at DESC LIMIT 1) ev ON true
                   WHERE {where} ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s""",
                params,
            ).fetchall()
        run_at = run["created_at"] if run else None
        for row in rows:
            row["changed_since_run"] = bool(run_at and row["updated_at"] > run_at)
        return {
            "total": total,
            "page": page,
            "size": size,
            "columns": listing["columns"],
            "run": _run_brief(run),
            "rows": rows,
        }

    def add_contact(self, tenant: str, list_id: UUID, email: str, fields: dict) -> dict:
        with self.jobs.connect() as connection:
            listing = self._owned_list(connection, tenant, list_id, lock=True)
            fields = {key: str(value) for key, value in fields.items() if key in listing["columns"]}
            row = connection.execute(
                """INSERT INTO app_contacts (list_id, row_number, email, normalized_email, fields)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id, row_number, email, fields""",
                (
                    list_id,
                    listing["next_row"],
                    email.strip(),
                    inspect_address(email.strip()).normalized,
                    Jsonb(fields),
                ),
            ).fetchone()
            connection.execute(
                "UPDATE app_lists SET next_row = next_row + 1, updated_at = now() WHERE id = %s",
                (list_id,),
            )
        return row

    def update_contact(
        self, tenant: str, contact_id: int, email: str | None, fields: dict | None
    ) -> dict:
        with self.jobs.connect() as connection:
            current = connection.execute(
                """SELECT c.*, l.columns FROM app_contacts c JOIN app_lists l ON l.id = c.list_id
                   WHERE l.tenant = %s AND c.id = %s FOR UPDATE OF c""",
                (tenant, contact_id),
            ).fetchone()
            if current is None:
                raise NotFound
            new_email = email.strip() if email is not None else current["email"]
            new_fields = dict(current["fields"])
            if fields is not None:
                new_fields.update({k: str(v) for k, v in fields.items() if k in current["columns"]})
            return connection.execute(
                """UPDATE app_contacts SET email = %s, normalized_email = %s, fields = %s,
                   updated_at = now() WHERE id = %s
                   RETURNING id, row_number, email, fields, updated_at""",
                (new_email, inspect_address(new_email).normalized, Jsonb(new_fields), contact_id),
            ).fetchone()

    def delete_contacts(self, tenant: str, list_id: UUID, ids: list[int]) -> int:
        with self.jobs.connect() as connection:
            self._owned_list(connection, tenant, list_id)
            deleted = connection.execute(
                "DELETE FROM app_contacts WHERE list_id = %s AND id = ANY(%s)", (list_id, ids)
            ).rowcount
            connection.execute("UPDATE app_lists SET updated_at = now() WHERE id = %s", (list_id,))
            return deleted

    def export_contacts(self, tenant: str, list_id: UUID) -> tuple[list[str], Iterator[list]]:
        with self.jobs.connect() as connection:
            listing = self._owned_list(connection, tenant, list_id)
            run = self.latest_run(connection, tenant, list_id)
        columns = listing["columns"]

        def rows() -> Iterator[list]:
            with self.jobs.connect() as connection, connection.cursor(name="contacts") as cursor:
                cursor.execute(
                    """SELECT c.row_number, c.email, c.fields, res.decision,
                           res.payload->>'recommended_action' AS action,
                           res.payload->'reason_codes' AS reasons
                       FROM app_contacts c
                       LEFT JOIN app_run_rows rr ON rr.job_id = %s AND rr.contact_id = c.id
                       LEFT JOIN verification_job_rows res
                           ON res.job_id = rr.job_id AND res.source_row = rr.source_row
                       WHERE c.list_id = %s ORDER BY c.row_number""",
                    (run["job_id"] if run else None, list_id),
                )
                for row in cursor:
                    yield [
                        row["row_number"],
                        row["email"],
                        *(row["fields"].get(column, "") for column in columns),
                        row["decision"] or "UNVERIFIED",
                        row["action"] or "",
                        "|".join(row["reasons"] or []),
                    ]

        return ["row", "email", *columns, "decision", "next_action", "reason_codes"], rows()

    # ----- verification runs --------------------------------------------------

    def start_run(self, tenant: str, user_id: UUID | None, list_id: UUID, profile: str) -> dict:
        if profile not in PROFILES:
            raise ValueError("Unknown campaign profile")
        with self.jobs.connect() as connection:
            self._owned_list(connection, tenant, list_id)
            contacts = connection.execute(
                "SELECT id, email FROM app_contacts WHERE list_id = %s ORDER BY row_number",
                (list_id,),
            ).fetchall()
        if not contacts:
            raise ValueError("Add contacts before running verification")
        buffer = StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["email"])
        for contact in contacts:
            writer.writerow([contact["email"]])
        content = buffer.getvalue().encode()
        digest = hashlib.sha256(profile.encode() + b"\0" + content).hexdigest()
        job = self.jobs.enqueue(
            tenant,
            f"app-run-{uuid4()}",
            digest,
            profile,
            content,
            dns_requested=True,
            submitted_rows=len(contacts),
            campaign_rules_version=PROFILES[profile].version,
            retain=True,
        )
        with self.jobs.connect() as connection:
            connection.execute(
                """INSERT INTO app_runs (job_id, list_id, tenant, profile, contact_count,
                   created_by) VALUES (%s, %s, %s, %s, %s, %s)""",
                (job["id"], list_id, tenant, profile, len(contacts), user_id),
            )
            with connection.cursor().copy(
                "COPY app_run_rows (job_id, source_row, contact_id) FROM STDIN"
            ) as copy:
                for position, contact in enumerate(contacts, start=2):
                    copy.write_row((job["id"], position, contact["id"]))
        return self.run(tenant, job["id"])

    def runs(self, tenant: str, list_id: UUID | None = None) -> list[dict]:
        with self.jobs.connect() as connection:
            rows = connection.execute(
                """SELECT r.job_id AS id, r.list_id, l.name AS list_name, r.profile,
                       r.contact_count, r.created_at, j.state, j.counts, j.processed_rows,
                       j.submitted_rows, j.error_code, j.updated_at, j.mailbox_route
                   FROM app_runs r JOIN verification_jobs j ON j.id = r.job_id
                   JOIN app_lists l ON l.id = r.list_id
                   WHERE r.tenant = %s AND (%s::uuid IS NULL OR r.list_id = %s)
                   ORDER BY r.created_at DESC LIMIT 200""",
                (tenant, list_id, list_id),
            ).fetchall()
        return rows

    def run(self, tenant: str, job_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            row = connection.execute(
                """SELECT r.job_id AS id, r.list_id, l.name AS list_name, r.profile,
                       r.contact_count, r.created_at, j.state, j.counts, j.processed_rows,
                       j.submitted_rows, j.error_code, j.updated_at, j.mailbox_route,
                       (SELECT max(created_at) FROM app_evidence_imports e
                        WHERE e.tenant = r.tenant) AS latest_evidence_at,
                       (SELECT max(updated_at) FROM app_contacts c
                        WHERE c.list_id = r.list_id) AS contacts_updated_at
                   FROM app_runs r JOIN verification_jobs j ON j.id = r.job_id
                   JOIN app_lists l ON l.id = r.list_id
                   WHERE r.tenant = %s AND r.job_id = %s""",
                (tenant, job_id),
            ).fetchone()
        if row is None:
            raise NotFound
        row["pipeline"] = self.pipeline.summary(tenant, job_id)
        row["stale_reasons"] = [
            reason
            for reason, changed in (
                ("EVIDENCE_IMPORTED_AFTER_RUN", row.pop("latest_evidence_at")),
                ("CONTACTS_CHANGED_AFTER_RUN", row.pop("contacts_updated_at")),
            )
            if changed and changed > row["created_at"]
        ]
        if row["state"] == "COMPLETED":
            row["needs_verification"] = self.candidate_count(tenant, job_id)
            row["operator_summary"] = self._operator_summary(
                tenant, job_id, row["needs_verification"]["addresses"]
            )
        return row

    def _operator_summary(self, tenant: str, job_id: UUID, evidence_candidates: int) -> dict:
        """Unique addresses per next step, each with an owner and a next action."""
        with self.jobs.connect() as connection:
            run = connection.execute(
                "SELECT job_id, degraded_ack_at FROM app_runs WHERE tenant = %s AND job_id = %s",
                (tenant, job_id),
            ).fetchone()
            groups = connection.execute(
                """SELECT
                     count(DISTINCT payload->>'normalized_email') FILTER (
                       WHERE decision <> 'TARGET' AND payload->>'routing_status' = ANY(%(dns)s)
                     ) AS dns_addresses,
                     count(DISTINCT split_part(payload->>'normalized_email', '@', 2)) FILTER (
                       WHERE decision <> 'TARGET' AND payload->>'routing_status' = ANY(%(dns)s)
                     ) AS dns_domains,
                     count(DISTINCT payload->>'normalized_email') FILTER (
                       WHERE decision <> 'TARGET'
                         AND payload->>'routing_retry_state' = 'RETRY_EXHAUSTED'
                     ) AS dns_exhausted,
                     count(DISTINCT payload->>'normalized_email') FILTER (
                       WHERE decision <> 'TARGET' AND payload->'reason_codes' ?| %(policy)s
                     ) AS policy_addresses
                   FROM verification_job_rows WHERE job_id = %(job)s""",
                {
                    "job": job_id,
                    "dns": [str(status) for status in RETRYABLE_ROUTING],
                    "policy": sorted(POLICY_HOLD_CODES),
                },
            ).fetchone()
            health = self._run_health(connection, run)
        return {
            "groups": [
                describe("NEEDS_MAILBOX_EVIDENCE", evidence_candidates),
                {
                    **describe("NEEDS_DNS_RECHECK", groups["dns_addresses"]),
                    "domains": groups["dns_domains"],
                    "exhausted": groups["dns_exhausted"],
                },
                describe("HELD_BY_POLICY", groups["policy_addresses"]),
            ],
            "health": health,
        }

    def delete_run(self, tenant: str, job_id: UUID) -> None:
        if not self.jobs.delete_job(tenant, job_id):
            raise NotFound

    def recheck_dns(self, tenant: str, job_id: UUID, lookup, **retry_options) -> dict:
        from oikko_email.jobs.dns_recheck import RecheckUnavailable, recheck_run
        from oikko_email.jobs.worker import load_evidence

        with self.jobs.connect() as connection:
            if not connection.execute(
                "SELECT 1 FROM app_runs WHERE tenant = %s AND job_id = %s", (tenant, job_id)
            ).fetchone():
                raise NotFound
        try:
            result = recheck_run(
                self.jobs,
                tenant,
                job_id,
                lookup,
                suppression=self.suppression(tenant),
                evidence=load_evidence(self.jobs, tenant),
                **retry_options,
            )
        except RecheckUnavailable as error:
            raise Conflict(str(error), "RUN_NOT_COMPLETED") from None
        return {**result, "run": self.run(tenant, job_id)}

    def acknowledge_degraded(self, tenant: str, user_id: UUID | None, job_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            if not connection.execute(
                "UPDATE app_runs SET degraded_ack_by = %s, degraded_ack_at = now() "
                "WHERE tenant = %s AND job_id = %s",
                (user_id, tenant, job_id),
            ).rowcount:
                raise NotFound
        return self.run(tenant, job_id)

    @staticmethod
    def _run_health(connection, run: dict) -> dict:
        """Transient DNS share of a run. Above the threshold the run is degraded."""
        row = connection.execute(
            """SELECT count(*) AS total, count(*) FILTER (
                   WHERE payload->>'routing_status' = ANY(%s)) AS transient
               FROM verification_job_rows WHERE job_id = %s""",
            ([str(status) for status in RETRYABLE_ROUTING], run["job_id"]),
        ).fetchone()
        return {
            "rows": row["total"],
            "transient": row["transient"],
            "degraded": is_degraded(row["transient"], row["total"]),
            "acknowledged": run.get("degraded_ack_at") is not None,
        }

    def _candidate_rows(self, tenant: str, job_id: UUID) -> Iterator[str]:
        """Unique addresses that would become Targets if a mailbox check confirmed them."""
        with self.jobs.connect() as connection:
            run = connection.execute(
                "SELECT profile FROM app_runs WHERE tenant = %s AND job_id = %s",
                (tenant, job_id),
            ).fetchone()
            if run is None:
                raise NotFound
            profile = PROFILES[run["profile"]]
            rows = connection.execute(
                """SELECT DISTINCT ON (res.payload->>'normalized_email')
                       res.payload->>'normalized_email' AS email,
                       res.payload->>'routing_status' AS routing,
                       res.payload->'risk_signals' AS signals
                   FROM verification_job_rows res
                   WHERE res.job_id = %s AND res.decision = 'REVIEW'
                     AND res.payload->>'mailbox_status' = 'MAILBOX_UNCHECKED'
                     AND res.payload->>'routing_status' IN ('MX_PRESENT', 'IMPLICIT_MX')
                     AND NOT EXISTS (SELECT 1 FROM app_evidence e WHERE e.tenant = %s
                         AND e.normalized_email = res.payload->>'normalized_email'
                         AND e.expires_at > now())
                   ORDER BY res.payload->>'normalized_email', res.source_row""",
                (job_id, tenant),
            ).fetchall()
            suppression = self.suppression(tenant, connection)
        for row in rows:
            if any(signal.get("points", 0) >= 15 for signal in row["signals"] or []):
                continue
            address = inspect_address(row["email"])
            if suppression and suppression.match(address):
                continue
            if row["routing"] not in ROUTABLE:
                continue
            outcome = decide(address, row["routing"], None, MailboxEvidence.ACCEPTED, profile)
            if outcome.campaign_decision == "TARGET":
                yield row["email"]

    def candidate_count(self, tenant: str, job_id: UUID) -> dict:
        count = sum(1 for _ in self._candidate_rows(tenant, job_id))
        return {
            "addresses": count,
            "estimated_cost_usd": round(count * VERIFY_PRICE_PER_1000 / 1000, 2),
            "price_basis": "Bouncer public list price, $8 per 1,000 (estimate)",
        }

    def candidates(self, tenant: str, job_id: UUID) -> Iterator[str]:
        return self._candidate_rows(tenant, job_id)

    def export_run(
        self, tenant: str, job_id: UUID, decision: str | None
    ) -> tuple[list[str], Iterator[list]]:
        with self.jobs.connect() as connection:
            run = connection.execute(
                """SELECT r.*, l.columns, j.mailbox_route FROM app_runs r
                   JOIN app_lists l ON l.id = r.list_id
                   JOIN verification_jobs j ON j.id = r.job_id
                   WHERE r.tenant = %s AND r.job_id = %s""",
                (tenant, job_id),
            ).fetchone()
            if run is None:
                raise NotFound
            suppression = self.suppression(tenant, connection)
        columns = run["columns"]
        now = datetime.now(UTC)

        def rows() -> Iterator[list]:
            with self.jobs.connect() as connection, connection.cursor(name="run_export") as cur:
                cur.execute(
                    """SELECT c.row_number, c.email, c.fields, res.payload
                       FROM verification_job_rows res
                       JOIN app_run_rows rr ON rr.job_id = res.job_id
                           AND rr.source_row = res.source_row
                       JOIN app_contacts c ON c.id = rr.contact_id
                       WHERE res.job_id = %s AND (%s::text IS NULL OR res.decision = %s)
                       ORDER BY res.source_row""",
                    (job_id, decision, decision),
                )
                for row in cur:
                    payload = row["payload"]
                    release = gate(
                        payload, suppression, now=now, evidence_route=run["mailbox_route"]
                    )
                    yield [
                        row["row_number"],
                        row["email"],
                        *(row["fields"].get(column, "") for column in columns),
                        payload.get("campaign_decision"),
                        payload.get("recommended_action"),
                        "|".join(payload.get("reason_codes") or []),
                        payload.get("routing_status") or "",
                        payload.get("mailbox_status") or "",
                        payload.get("email_type") or "",
                        payload.get("targetability_score"),
                        release.status,
                        "|".join(release.reasons),
                    ]

        header = [
            "row",
            "email",
            *columns,
            "decision",
            "next_action",
            "reason_codes",
            "routing_status",
            "mailbox_status",
            "email_type",
            "fit_score",
            "release_status",
            "release_reasons",
        ]
        return header, rows()

    # ----- suppression --------------------------------------------------------

    def suppression(self, tenant: str, connection=None) -> Suppression | None:
        """Current list: database entries, any operator file, and the list shared by
        every workspace. Raises if unreadable."""
        if connection is None:
            with self.jobs.connect() as own:
                return self.suppression(tenant, own)
        file_list = tenant_suppression(tenant)
        rows = connection.execute(
            "SELECT scope, value FROM app_suppressions WHERE tenant = %s", (tenant,)
        ).fetchall()
        shared = SuppressionStore(self.jobs).snapshot(connection)
        if not rows and file_list is None and shared is None:
            return None
        emails = {row["value"] for row in rows if row["scope"] == "EMAIL"}
        domains = {row["value"] for row in rows if row["scope"] == "DOMAIN"}
        if file_list:
            emails |= file_list.emails
            domains |= file_list.domains
        return Suppression(frozenset(emails), frozenset(domains), shared)

    def list_suppressions(
        self, tenant: str, q: str = "", scope: str | None = None, page: int = 1, size: int = 50
    ) -> dict:
        params = {
            "tenant": tenant,
            "q": f"%{q.strip().lower()}%",
            "scope": scope,
            "limit": size,
            "offset": (page - 1) * size,
        }
        where = "tenant = %(tenant)s AND (%(scope)s::text IS NULL OR scope = %(scope)s)"
        if q.strip():
            where += " AND (value LIKE %(q)s OR lower(reason) LIKE %(q)s)"
        with self.jobs.connect() as connection:
            total = connection.execute(
                f"SELECT count(*) AS n FROM app_suppressions WHERE {where}", params
            ).fetchone()["n"]
            rows = connection.execute(
                f"""SELECT id, scope, value, reason, source, created_at FROM app_suppressions
                    WHERE {where} ORDER BY created_at DESC, id DESC
                    LIMIT %(limit)s OFFSET %(offset)s""",
                params,
            ).fetchall()
            by_source = connection.execute(
                "SELECT source, count(*) AS n FROM app_suppressions WHERE tenant = %s "
                "GROUP BY source ORDER BY n DESC",
                (tenant,),
            ).fetchall()
        return {"total": total, "rows": rows, "by_source": by_source}

    def add_suppressions(
        self, tenant: str, user_id: UUID | None, entries: list[tuple[str, str, str]], source: str
    ) -> dict:
        counts = Counter()
        with self.jobs.connect() as connection:
            for scope, value, reason in entries:
                scope = scope.strip().upper()
                key = _normalize_suppression(scope, value)
                if key is None:
                    counts["invalid"] += 1
                    continue
                inserted = connection.execute(
                    """INSERT INTO app_suppressions (tenant, scope, value, reason, source,
                       created_by) VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (tenant, scope, value) DO NOTHING""",
                    (tenant, scope, key, reason.strip()[:500], source, user_id),
                ).rowcount
                counts["added" if inserted else "already_present"] += 1
        return {name: counts[name] for name in ("added", "already_present", "invalid")}

    def import_suppressions(self, tenant: str, user_id: UUID | None, text: str) -> dict:
        header, rows = _csv_rows(text)
        keys = [name.lower() for name in header]
        entries = []
        try:
            for values in rows:
                if not any(v.strip() for v in values):
                    continue
                record = dict(zip(keys, values, strict=False))
                if "scope" in record and "value" in record:
                    entries.append((record["scope"], record["value"], record.get("reason", "")))
                elif "email" in record:
                    entries.append(("EMAIL", record["email"], record.get("reason", "")))
                elif "domain" in record:
                    entries.append(("DOMAIN", record["domain"], record.get("reason", "")))
                else:
                    raise ValueError("Use scope,value[,reason] or an email or domain column")
        except csv.Error as error:
            raise ValueError("Malformed CSV") from error
        return self.add_suppressions(tenant, user_id, entries, "import")

    def update_suppression(self, tenant: str, entry_id: int, reason: str) -> None:
        with self.jobs.connect() as connection:
            if not connection.execute(
                "UPDATE app_suppressions SET reason = %s WHERE tenant = %s AND id = %s",
                (reason.strip()[:500], tenant, entry_id),
            ).rowcount:
                raise NotFound

    def delete_suppressions(self, tenant: str, ids: list[int]) -> int:
        with self.jobs.connect() as connection:
            return connection.execute(
                "DELETE FROM app_suppressions WHERE tenant = %s AND id = ANY(%s)", (tenant, ids)
            ).rowcount

    def export_suppressions(self, tenant: str) -> Iterator[list]:
        with self.jobs.connect() as connection:
            rows = connection.execute(
                "SELECT scope, value, reason, source, created_at FROM app_suppressions "
                "WHERE tenant = %s ORDER BY scope, value",
                (tenant,),
            ).fetchall()
        for row in rows:
            yield [
                row["scope"],
                row["value"],
                row["reason"],
                row["source"],
                row["created_at"].isoformat(),
            ]

    # ----- mailbox evidence ---------------------------------------------------

    def import_evidence(
        self,
        tenant: str,
        user_id: UUID | None,
        source: str,
        filename: str,
        text: str,
        observed_at: datetime | None = None,
        valid_days: int = DEFAULT_EVIDENCE_DAYS,
    ) -> dict:
        sha = hashlib.sha256(text.encode()).hexdigest()
        results = {}
        lines = 0
        for result in parse_vendor_csv(source, text):  # raises before anything is stored
            lines += 1
            results[result.normalized_email] = result
        if not results:
            raise ValueError("No valid email rows were found in the file")
        observed = observed_at or datetime.now(UTC)
        expires = observed + timedelta(days=valid_days)
        mailbox_counts = Counter(result.mailbox.value for result in results.values())
        strong = [email for email, result in results.items() if result.strong_risk]
        with self.jobs.connect() as connection:
            existing = connection.execute(
                "SELECT id FROM app_evidence_imports WHERE tenant = %s AND sha256 = %s",
                (tenant, sha),
            ).fetchone()
            if existing:
                return {**self.evidence_import(tenant, existing["id"]), "duplicate_file": True}
            matched = connection.execute(
                """SELECT count(DISTINCT c.normalized_email) AS n FROM app_contacts c
                   JOIN app_lists l ON l.id = c.list_id
                   WHERE l.tenant = %s AND c.normalized_email = ANY(%s)""",
                (tenant, list(results)),
            ).fetchone()["n"]
            counts = {
                "rows": lines,
                "unique_addresses": len(results),
                "duplicates_in_file": lines - len(results),
                "matched_contacts": matched,
                "unmatched": len(results) - matched,
                "strong_risk_suppressed": len(strong),
                "by_mailbox": dict(mailbox_counts),
            }
            import_id = uuid4()
            connection.execute(
                """INSERT INTO app_evidence_imports (id, tenant, source, filename, sha256,
                   mapping_version, observed_at, expires_at, counts, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    import_id,
                    tenant,
                    source,
                    filename,
                    sha,
                    MAPPING_VERSION,
                    observed,
                    expires,
                    Jsonb(counts),
                    user_id,
                ),
            )
            with connection.cursor().copy(
                "COPY app_evidence (import_id, tenant, normalized_email, mailbox, vendor_status, "
                "vendor_reason, flags, observed_at, expires_at) FROM STDIN"
            ) as copy:
                for email, result in results.items():
                    copy.write_row(
                        (
                            import_id,
                            tenant,
                            email,
                            result.mailbox.value,
                            result.vendor_status,
                            result.vendor_reason,
                            Jsonb(result.flags),
                            observed,
                            expires,
                        )
                    )
        if strong:
            self.add_suppressions(
                tenant,
                user_id,
                [("EMAIL", email, f"{source}: high-risk address") for email in strong],
                f"evidence:{source}",
            )
        return self.evidence_import(tenant, import_id)

    def evidence_imports(self, tenant: str) -> list[dict]:
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT id, source, filename, mapping_version, observed_at, expires_at, counts,
                       created_at, expires_at <= now() AS expired
                   FROM app_evidence_imports WHERE tenant = %s ORDER BY created_at DESC""",
                (tenant,),
            ).fetchall()

    def evidence_import(self, tenant: str, import_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            row = connection.execute(
                """SELECT id, source, filename, mapping_version, observed_at, expires_at, counts,
                       created_at, expires_at <= now() AS expired
                   FROM app_evidence_imports WHERE tenant = %s AND id = %s""",
                (tenant, import_id),
            ).fetchone()
        if row is None:
            raise NotFound
        return row

    def delete_evidence_import(self, tenant: str, import_id: UUID) -> None:
        with self.jobs.connect() as connection:
            if not connection.execute(
                "DELETE FROM app_evidence_imports WHERE tenant = %s AND id = %s",
                (tenant, import_id),
            ).rowcount:
                raise NotFound

    # ----- campaigns, releases and outcomes ----------------------------------

    def campaigns(self, tenant: str) -> list[dict]:
        with self.jobs.connect() as connection:
            return connection.execute(
                """SELECT c.id, c.name, c.list_id, l.name AS list_name, c.profile, c.status,
                       c.sending_domain, c.notes, c.created_at, c.updated_at,
                       (SELECT count(*) FROM app_releases r WHERE r.campaign_id = c.id
                        AND r.status NOT IN ('CANCELLED', 'STALE')) AS releases,
                       (SELECT coalesce(sum(row_count), 0) FROM app_releases r
                        WHERE r.campaign_id = c.id AND r.status IN ('SENT', 'RECONCILED'))
                        AS sent
                   FROM app_campaigns c LEFT JOIN app_lists l ON l.id = c.list_id
                   WHERE c.tenant = %s ORDER BY c.created_at DESC""",
                (tenant,),
            ).fetchall()

    def create_campaign(self, tenant: str, data: dict) -> dict:
        if data["profile"] not in PROFILES:
            raise ValueError("Unknown campaign profile")
        campaign_id = uuid4()
        with self.jobs.connect() as connection:
            if data.get("list_id"):
                self._owned_list(connection, tenant, data["list_id"])
            connection.execute(
                """INSERT INTO app_campaigns (id, tenant, name, list_id, profile, profile_version,
                   sending_domain, notes, pause_owner)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    campaign_id,
                    tenant,
                    data["name"],
                    data.get("list_id"),
                    data["profile"],
                    PROFILES[data["profile"]].version,
                    data.get("sending_domain", ""),
                    data.get("notes", ""),
                    data.get("pause_owner", ""),
                ),
            )
        return self.campaign(tenant, campaign_id)

    def update_campaign(self, tenant: str, campaign_id: UUID, data: dict) -> dict:
        allowed = {"name", "list_id", "profile", "status", "sending_domain", "notes", "pause_owner"}
        changes = {key: value for key, value in data.items() if key in allowed}
        if "profile" in changes and changes["profile"] not in PROFILES:
            raise ValueError("Unknown campaign profile")
        with self.jobs.connect() as connection:
            self._lock_campaign(connection, campaign_id)
            current = self._campaign_row(connection, tenant, campaign_id)
            changes = {key: value for key, value in changes.items() if current[key] != value}
            if changes.get("list_id"):
                self._owned_list(connection, tenant, changes["list_id"])
            if {"list_id", "profile"} & changes.keys() and self._live_waves(
                connection, campaign_id
            ):
                raise Conflict(
                    "The list and profile are pinned once a wave exists. "
                    "Create a new campaign to change them.",
                    "CAMPAIGN_POLICY_PINNED",
                )
            if "profile" in changes:
                changes["profile_version"] = PROFILES[changes["profile"]].version
            if {"list_id", "profile", "sending_domain", "pause_owner"} & changes.keys():
                # Setup sign-off covers these facts; a change needs a fresh approval.
                changes["setup_approved_at"] = None
                changes["setup_approved_by"] = None
            if changes:
                assignments = ", ".join(f"{key} = %({key})s" for key in changes)
                connection.execute(
                    f"UPDATE app_campaigns SET {assignments}, updated_at = now() "
                    "WHERE tenant = %(tenant)s AND id = %(id)s",
                    {**changes, "tenant": tenant, "id": campaign_id},
                )
        return self.campaign(tenant, campaign_id)

    def delete_campaign(self, tenant: str, campaign_id: UUID) -> None:
        with self.jobs.connect() as connection:
            if not connection.execute(
                "DELETE FROM app_campaigns WHERE tenant = %s AND id = %s", (tenant, campaign_id)
            ).rowcount:
                raise NotFound

    @staticmethod
    def _lock_campaign(connection, campaign_id: UUID) -> None:
        """Serialize every state change of one campaign: waves, approval, handoff."""
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (str(campaign_id),)
        )

    @staticmethod
    def _live_waves(connection, campaign_id: UUID) -> int:
        return connection.execute(
            "SELECT count(*) AS n FROM app_releases WHERE campaign_id = %s "
            "AND status NOT IN ('CANCELLED', 'STALE')",
            (campaign_id,),
        ).fetchone()["n"]

    def _campaign_row(self, connection, tenant: str, campaign_id: UUID) -> dict:
        row = connection.execute(
            """SELECT c.*, l.name AS list_name, l.columns AS list_columns FROM app_campaigns c
               LEFT JOIN app_lists l ON l.id = c.list_id
               WHERE c.tenant = %s AND c.id = %s""",
            (tenant, campaign_id),
        ).fetchone()
        if row is None:
            raise NotFound
        return row

    def _campaign_state(self, connection, tenant: str, campaign: dict) -> dict:
        """Facts the readiness checklist and the release blockers are computed from."""
        run = pending = None
        if campaign["list_id"]:
            run = self.latest_run(connection, tenant, campaign["list_id"], campaign["profile"])
            pending = self.latest_run(
                connection, tenant, campaign["list_id"], campaign["profile"], completed=False
            )
        waves = connection.execute(
            f"SELECT {WAVE_COLUMNS} FROM app_releases WHERE campaign_id = %s ORDER BY wave DESC",
            (campaign["id"],),
        ).fetchall()
        suppressions = connection.execute(
            "SELECT count(*) AS n FROM app_suppressions WHERE tenant = %s", (tenant,)
        ).fetchone()["n"]
        latest_evidence = connection.execute(
            "SELECT max(created_at) AS at FROM app_evidence_imports WHERE tenant = %s",
            (tenant,),
        ).fetchone()["at"]
        health = self._run_health(connection, run) if run else None
        return {
            "run": run,
            "waves": waves,
            "health": health,
            "stats": self._stats(connection, tenant, campaign["id"]),
            "checklist": _checklist(campaign, run, pending, suppressions, latest_evidence),
        }

    def _blockers(self, campaign: dict, state: dict, limit: int | None = None) -> list[str]:
        health = state["health"]
        return release_blockers(
            campaign,
            state["waves"],
            state["stats"]["stop_reasons"],
            state["checklist"],
            limit,
            run_degraded=bool(health and health["degraded"] and not health["acknowledged"]),
        )

    def campaign(self, tenant: str, campaign_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            row = self._campaign_row(connection, tenant, campaign_id)
            state = self._campaign_state(connection, tenant, row)
            for wave in state["waves"]:
                if wave["status"] in {"READY", "APPROVED"}:
                    problems, body = self._check_wave(connection, tenant, row, wave)
                    if not problems and wave["status"] == "APPROVED":
                        if hashlib.sha256(body).hexdigest() != wave["csv_sha256"]:
                            problems["FILE_CHANGED_SINCE_APPROVAL"] = 1
                    wave["is_current"] = not problems
                    wave["current_problems"] = dict(problems)
        row.pop("tenant", None)
        row.pop("list_columns", None)
        row["run"] = _run_brief(state["run"])
        row["run_health"] = state["health"]
        row["releases"] = state["waves"]
        row["stats"] = state["stats"]
        row["profile_details"] = _profile_details(row["profile"])
        row["checklist"] = state["checklist"]
        row["blockers"] = [describe(code) for code in self._blockers(row, state)]
        row["max_wave"] = max_wave(state["waves"])
        return row

    def approve_setup(self, tenant: str, user_id: UUID | None, campaign_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            self._lock_campaign(connection, campaign_id)
            campaign = self._campaign_row(connection, tenant, campaign_id)
            state = self._campaign_state(connection, tenant, campaign)
            open_items = [item["label"] for item in state["checklist"] if item["state"] != "done"]
            if open_items:
                raise Conflict(
                    "Finish the readiness checklist first: " + ", ".join(open_items),
                    "SETUP_INCOMPLETE",
                )
            connection.execute(
                "UPDATE app_campaigns SET setup_approved_at = now(), setup_approved_by = %s, "
                "updated_at = now() WHERE id = %s",
                (user_id, campaign_id),
            )
        return self.campaign(tenant, campaign_id)

    # Release rows are evaluated with the facts as they are now: the contact, the newest
    # evidence row for the recorded address, and the suppression list.
    _CURRENT_FACTS = """
        LEFT JOIN app_contacts live ON live.id = {contact}
        LEFT JOIN LATERAL (SELECT e.import_id, e.mailbox, e.observed_at, e.expires_at, i.source
            FROM app_evidence e JOIN app_evidence_imports i ON i.id = e.import_id
            WHERE e.tenant = %(tenant)s AND e.normalized_email = {address}
            ORDER BY e.observed_at DESC LIMIT 1) ev ON true"""
    _FACT_COLUMNS = """live.id AS live_contact_id, live.email AS live_email,
        live.normalized_email AS live_normalized, live.fields AS live_fields,
        ev.import_id AS evidence_import_id, ev.mailbox AS evidence_mailbox,
        ev.observed_at AS evidence_observed_at, ev.expires_at AS evidence_expires_at,
        ev.source AS evidence_source"""

    @staticmethod
    def _evaluate(row: dict, job: dict | None, campaign: dict, suppression, now: datetime):
        if job is None:
            return ReleaseDecision(False, ("RUN_DELETED",))
        contact = (
            None if row["live_contact_id"] is None else {"normalized_email": row["live_normalized"]}
        )
        evidence = (
            None
            if row["evidence_mailbox"] is None
            else {"mailbox": row["evidence_mailbox"], "expires_at": row["evidence_expires_at"]}
        )
        return eligibility(
            row["payload"] or {},
            contact=contact,
            evidence=evidence,
            suppression=suppression,
            now=now,
            evidence_route=job["mailbox_route"],
            run_policy_version=job["campaign_rules_version"],
            pinned_policy_version=campaign.get("profile_version"),
        )

    def _release_candidates(self, connection, tenant: str, campaign: dict, run: dict):
        suppression = self.suppression(tenant, connection)
        released = {
            row["normalized_email"]
            for row in connection.execute(
                "SELECT normalized_email FROM app_release_rows WHERE campaign_id = %s",
                (campaign["id"],),
            )
        }
        now = datetime.now(UTC)
        facts = self._CURRENT_FACTS.format(
            contact="rr.contact_id", address="res.payload->>'normalized_email'"
        )
        rows = connection.execute(
            f"""SELECT DISTINCT ON (res.payload->>'normalized_email')
                   res.source_row, res.payload, rr.contact_id, {self._FACT_COLUMNS}
               FROM verification_job_rows res
               LEFT JOIN app_run_rows rr ON rr.job_id = res.job_id
                   AND rr.source_row = res.source_row
               {facts}
               WHERE res.job_id = %(job)s AND res.decision = 'TARGET'
               ORDER BY res.payload->>'normalized_email', res.source_row""",
            {"job": run["job_id"], "tenant": tenant},
        ).fetchall()
        rows.sort(key=lambda row: row["source_row"])
        held = Counter()
        ready = []
        for row in rows:
            reasons = list(self._evaluate(row, run, campaign, suppression, now).reasons)
            if row["payload"].get("normalized_email") in released:
                reasons.append("ALREADY_RELEASED")
            if reasons:
                held.update(reasons)
            else:
                ready.append(row)
        return ready, held, len(rows)

    def _wave_rows(self, connection, tenant: str, release: dict) -> list[dict]:
        facts = self._CURRENT_FACTS.format(contact="rr.contact_id", address="rr.normalized_email")
        return connection.execute(
            f"""SELECT rr.normalized_email, rr.contact_id, res.payload, {self._FACT_COLUMNS}
               FROM app_release_rows rr
               LEFT JOIN LATERAL (SELECT r.payload FROM verification_job_rows r
                   WHERE r.job_id = %(job)s AND (r.source_row = rr.source_row OR
                     (rr.source_row IS NULL
                      AND r.payload->>'normalized_email' = rr.normalized_email))
                   ORDER BY r.source_row LIMIT 1) res ON true
               {facts}
               WHERE rr.release_id = %(release)s ORDER BY rr.normalized_email""",
            {"job": release["job_id"], "tenant": tenant, "release": release["id"]},
        ).fetchall()

    def _check_wave(self, connection, tenant: str, campaign: dict, release: dict):
        """Re-run eligibility for every recipient of a prepared wave and render its file.

        Returns (problem counts, CSV bytes). Any problem means the file must not leave.
        """
        job = connection.execute(
            "SELECT id AS job_id, mailbox_route, campaign_rules_version FROM verification_jobs "
            "WHERE id = %s",
            (release["job_id"],),
        ).fetchone()
        rows = self._wave_rows(connection, tenant, release)
        suppression = self.suppression(tenant, connection)
        now = datetime.now(UTC)
        problems = Counter()
        for row in rows:
            problems.update(self._evaluate(row, job, campaign, suppression, now).reasons)
        if len(rows) != release["row_count"]:
            problems["RECIPIENTS_CHANGED"] += 1
        return problems, _render_release(campaign, rows)

    def _mark_stale(self, connection, release_id: UUID, problems: Counter) -> None:
        connection.execute(
            "UPDATE app_releases SET status = 'STALE', stale_reasons = %s WHERE id = %s",
            (Jsonb(dict(problems)), release_id),
        )
        # Free the addresses so a fresh wave can re-evaluate them.
        connection.execute("DELETE FROM app_release_rows WHERE release_id = %s", (release_id,))

    def preview_release(self, tenant: str, campaign_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            campaign = self._campaign_row(connection, tenant, campaign_id)
            state = self._campaign_state(connection, tenant, campaign)
            run = self._release_run(connection, tenant, campaign)
            ready, held, targets = self._release_candidates(connection, tenant, campaign, run)
        return {
            "run": _run_brief(run),
            "targets_in_run": targets,
            "releasable": len(ready),
            "held": dict(held),
            "held_details": [describe(code, count) for code, count in held.most_common()],
            "stop_reasons": state["stats"]["stop_reasons"],
            "blockers": [describe(code) for code in self._blockers(campaign, state)],
            "max_wave": max_wave(state["waves"]),
        }

    def _release_run(self, connection, tenant: str, campaign: dict) -> dict:
        if not campaign["list_id"]:
            raise Conflict("Attach a contact list to this campaign first", "NO_LIST")
        run = self.latest_run(connection, tenant, campaign["list_id"], campaign["profile"])
        if run is None:
            raise Conflict(
                f"Run verification on the list with the {campaign['profile']} profile first",
                "NO_RUN",
            )
        return run

    def create_release(
        self, tenant: str, user_id: UUID | None, campaign_id: UUID, limit: int
    ) -> dict:
        with self.jobs.connect() as connection:
            self._lock_campaign(connection, campaign_id)
            campaign = self._campaign_row(connection, tenant, campaign_id)
            state = self._campaign_state(connection, tenant, campaign)
            run = self._release_run(connection, tenant, campaign)
            blockers = self._blockers(campaign, state, limit)
            if blockers:
                raise Conflict(
                    "Release blocked: " + "; ".join(describe(code)["label"] for code in blockers),
                    blockers[0],
                )
            ready, held, targets = self._release_candidates(connection, tenant, campaign, run)
            chosen = ready[:limit]
            if not chosen:
                raise Conflict(
                    "No Targets are releasable right now. See the held reasons.", "NONE_RELEASABLE"
                )
            wave = connection.execute(
                "SELECT coalesce(max(wave), 0) + 1 AS wave FROM app_releases "
                "WHERE campaign_id = %s",
                (campaign_id,),
            ).fetchone()["wave"]
            digest = hashlib.sha256()
            for row in sorted(chosen, key=lambda row: row["payload"]["normalized_email"]):
                digest.update((row["payload"]["normalized_email"] + "\n").encode())
            suppression_size = connection.execute(
                "SELECT count(*) AS n FROM app_suppressions WHERE tenant = %s", (tenant,)
            ).fetchone()["n"]
            manifest = {
                "wave": wave,
                "created_at": datetime.now(UTC).isoformat(),
                "campaign": campaign["name"],
                "profile_version": campaign["profile_version"]
                or PROFILES[campaign["profile"]].version,
                "release_rules_version": RELEASE_RULES_VERSION,
                "evidence_mapping_version": MAPPING_VERSION,
                "verification_run": str(run["job_id"]),
                "verification_run_at": run["created_at"].isoformat(),
                "evidence_route": run["mailbox_route"],
                "suppression_entries_at_release": suppression_size,
                "targets_in_run": targets,
                "releasable_before_limit": len(ready),
                "wave_limit": max_wave(state["waves"]),
                "released": len(chosen),
                "held": dict(held),
                "recipients_sha256": digest.hexdigest(),
            }
            release_id = uuid4()
            connection.execute(
                """INSERT INTO app_releases (id, campaign_id, tenant, wave, job_id, row_count,
                   manifest, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    release_id,
                    campaign_id,
                    tenant,
                    wave,
                    run["job_id"],
                    len(chosen),
                    Jsonb(manifest),
                    user_id,
                ),
            )
            with connection.cursor().copy(
                "COPY app_release_rows (release_id, campaign_id, contact_id, email, "
                "normalized_email, fields, source_row, evidence_import_id, evidence_observed_at) "
                "FROM STDIN"
            ) as copy:
                for row in chosen:
                    copy.write_row(
                        (
                            release_id,
                            campaign_id,
                            row["live_contact_id"],
                            row["live_email"],
                            row["payload"]["normalized_email"],
                            Jsonb(row["live_fields"]),
                            row["source_row"],
                            row["evidence_import_id"],
                            row["evidence_observed_at"],
                        )
                    )
            connection.execute(
                "UPDATE app_campaigns SET status = CASE WHEN status = 'DRAFT' THEN 'ACTIVE' "
                "ELSE status END, updated_at = now() WHERE id = %s",
                (campaign_id,),
            )
        return self.release(tenant, release_id)

    def release(self, tenant: str, release_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            row = connection.execute(
                f"SELECT {WAVE_COLUMNS} FROM app_releases WHERE tenant = %s AND id = %s",
                (tenant, release_id),
            ).fetchone()
        if row is None:
            raise NotFound
        return row

    def _locked_release(self, connection, tenant: str, release_id: UUID) -> tuple[dict, dict]:
        """Lock the release's campaign, then return (release, campaign) as they are now."""
        found = connection.execute(
            "SELECT campaign_id FROM app_releases WHERE tenant = %s AND id = %s",
            (tenant, release_id),
        ).fetchone()
        if found is None:
            raise NotFound
        self._lock_campaign(connection, found["campaign_id"])
        release = connection.execute(
            f"SELECT {WAVE_COLUMNS} FROM app_releases WHERE id = %s FOR UPDATE", (release_id,)
        ).fetchone()
        return release, self._campaign_row(connection, tenant, found["campaign_id"])

    @staticmethod
    def _require_running(campaign: dict) -> None:
        if campaign["status"] in {"PAUSED", "COMPLETED"}:
            raise Conflict(
                f"The campaign is {campaign['status'].lower()}. Nothing can be handed off.",
                f"CAMPAIGN_{campaign['status']}",
            )

    def approve_release(self, tenant: str, user_id: UUID | None, release_id: UUID) -> dict:
        stale = None
        with self.jobs.connect() as connection:
            release, campaign = self._locked_release(connection, tenant, release_id)
            self._require_running(campaign)
            if release["status"] != "READY":
                raise Conflict(f"This wave is {release['status'].lower()}", "WAVE_NOT_READY")
            problems, body = self._check_wave(connection, tenant, campaign, release)
            if problems:
                self._mark_stale(connection, release_id, problems)
                stale = problems
            else:
                connection.execute(
                    "UPDATE app_releases SET status = 'APPROVED', approved_at = now(), "
                    "approved_by = %s, csv_sha256 = %s WHERE id = %s",
                    (user_id, hashlib.sha256(body).hexdigest(), release_id),
                )
        if stale:
            raise Conflict(_stale_message(stale), "RELEASE_STALE")
        return self.release(tenant, release_id)

    def release_file(self, tenant: str, release_id: UUID) -> tuple[bytes, dict]:
        """The approved file, re-checked now. Refuses and invalidates the wave if anything moved."""
        stale = None
        with self.jobs.connect() as connection:
            release, campaign = self._locked_release(connection, tenant, release_id)
            if release["status"] != "APPROVED":
                raise Conflict("Approve this wave before downloading it", "WAVE_NOT_APPROVED")
            self._require_running(campaign)
            problems, body = self._check_wave(connection, tenant, campaign, release)
            if not problems and hashlib.sha256(body).hexdigest() != release["csv_sha256"]:
                problems["FILE_CHANGED_SINCE_APPROVAL"] = 1
            if problems:
                self._mark_stale(connection, release_id, problems)
                stale = problems
            else:
                connection.execute(
                    "UPDATE app_releases SET handed_off_at = coalesce(handed_off_at, now()) "
                    "WHERE id = %s",
                    (release_id,),
                )
        if stale:
            raise Conflict(_stale_message(stale), "RELEASE_STALE")
        return body, release

    def set_release_status(self, tenant: str, release_id: UUID, status: str) -> dict:
        if status not in {"SENT", "CANCELLED"}:
            raise ValueError("Status must be SENT or CANCELLED")
        stale = None
        with self.jobs.connect() as connection:
            release, campaign = self._locked_release(connection, tenant, release_id)
            current = release["status"]
            if status == "CANCELLED":
                if current not in {"READY", "APPROVED"}:
                    raise Conflict(f"This wave is already {current.lower()}", "WAVE_CLOSED")
                connection.execute(
                    "UPDATE app_releases SET status = 'CANCELLED' WHERE id = %s", (release_id,)
                )
                # Free the addresses so a later wave can include them again.
                connection.execute(
                    "DELETE FROM app_release_rows WHERE release_id = %s", (release_id,)
                )
            else:
                if current != "APPROVED":
                    raise Conflict(
                        "Only an approved, downloaded wave can be marked sent", "WAVE_NOT_APPROVED"
                    )
                self._require_running(campaign)
                if release["handed_off_at"] is None:
                    raise Conflict("Download the approved file first", "WAVE_NOT_HANDED_OFF")
                if not (release["esp_preview"] or {}).get("matches"):
                    raise Conflict(
                        "Upload the ESP import preview and confirm it matches the approved file",
                        "ESP_PREVIEW_REQUIRED",
                    )
                problems, body = self._check_wave(connection, tenant, campaign, release)
                if not problems and hashlib.sha256(body).hexdigest() != release["csv_sha256"]:
                    problems["FILE_CHANGED_SINCE_APPROVAL"] = 1
                if problems:
                    self._mark_stale(connection, release_id, problems)
                    stale = problems
                else:
                    connection.execute(
                        "UPDATE app_releases SET status = 'SENT', sent_at = now() WHERE id = %s",
                        (release_id,),
                    )
        if stale:
            raise Conflict(
                _stale_message(stale) + " Remove this file from the sending platform.",
                "RELEASE_STALE",
            )
        return self.release(tenant, release_id)

    def compare_esp_preview(self, tenant: str, release_id: UUID, text: str) -> dict:
        """Diff the sending platform's import preview against the approved recipients."""
        header, reader = _csv_rows(text)
        keys = ["_".join(name.lower().split()) for name in header]
        column = next(
            (keys.index(k) for k in ("email", "email_address", "recipient") if k in keys), None
        )
        if column is None:
            raise ValueError("The preview needs an email column")
        seen = Counter()
        invalid = 0
        try:
            for values in reader:
                if not any(value.strip() for value in values):
                    continue
                address = inspect_address(values[column].strip() if column < len(values) else "")
                if address.normalized is None:
                    invalid += 1
                else:
                    seen[address.normalized] += 1
        except csv.Error as error:
            raise ValueError(f"Malformed CSV near line {reader.line_num}") from error
        with self.jobs.connect() as connection:
            release, _ = self._locked_release(connection, tenant, release_id)
            if release["status"] != "APPROVED":
                raise Conflict("Compare the preview of an approved wave", "WAVE_NOT_APPROVED")
            approved = {
                row["normalized_email"]
                for row in connection.execute(
                    "SELECT normalized_email FROM app_release_rows WHERE release_id = %s",
                    (release_id,),
                )
            }
            result = {
                "rows": sum(seen.values()) + invalid,
                "approved": len(approved),
                "missing_in_esp": len(approved - seen.keys()),
                "extra_in_esp": len(seen.keys() - approved),
                "duplicates_in_esp": sum(n - 1 for n in seen.values() if n > 1),
                "invalid_in_esp": invalid,
                "file_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "compared_at": datetime.now(UTC).isoformat(),
            }
            result["matches"] = not (
                result["missing_in_esp"]
                or result["extra_in_esp"]
                or result["duplicates_in_esp"]
                or invalid
            )
            connection.execute(
                "UPDATE app_releases SET esp_preview = %s WHERE id = %s",
                (Jsonb(result), release_id),
            )
        return result

    def reconcile_release(
        self, tenant: str, user_id: UUID | None, release_id: UUID, accept_missing: bool, note: str
    ) -> dict:
        with self.jobs.connect() as connection:
            release, campaign = self._locked_release(connection, tenant, release_id)
            if release["status"] != "SENT":
                raise Conflict("Only a sent wave can be reconciled", "WAVE_NOT_SENT")
            matched = connection.execute(
                """SELECT count(*) AS n FROM app_release_rows rr
                   WHERE rr.release_id = %s AND EXISTS (SELECT 1 FROM app_campaign_events e
                       WHERE e.campaign_id = rr.campaign_id
                       AND e.normalized_email = rr.normalized_email
                       AND e.classification = ANY(%s))""",
                (release_id, list(ATTEMPT_CLASSES)),
            ).fetchone()["n"]
            missing = release["row_count"] - matched
            if missing and not accept_missing:
                raise Conflict(
                    f"{missing} recipients have no sending-platform outcome yet. Import the "
                    "events, or accept the gap with a note.",
                    "WAVE_OUTCOMES_MISSING",
                )
            if missing and not note.strip():
                raise ValueError("Explain why the missing outcomes are acceptable")
            stats = self._stats(connection, tenant, campaign["id"])
            summary = {
                "matched": matched,
                "missing": missing,
                "unmatched_events": stats["unmatched_events"],
                "note": note.strip()[:1000],
            }
            connection.execute(
                "UPDATE app_releases SET status = 'RECONCILED', reconciled_at = now(), "
                "reconciled_by = %s, reconciliation = %s WHERE id = %s",
                (user_id, Jsonb(summary), release_id),
            )
        return self.release(tenant, release_id)

    def audit_sample(self, tenant: str, release_id: UUID, size: int) -> list[dict]:
        """A repeatable sample of a wave's recipients with their evidence, for a hand audit."""
        with self.jobs.connect() as connection:
            release, campaign = self._locked_release(connection, tenant, release_id)
            job = connection.execute(
                "SELECT id AS job_id, mailbox_route, campaign_rules_version "
                "FROM verification_jobs WHERE id = %s",
                (release["job_id"],),
            ).fetchone()
            rows = self._wave_rows(connection, tenant, release)
            suppression = self.suppression(tenant, connection)
        now = datetime.now(UTC)
        rows.sort(
            key=lambda row: hashlib.sha256(
                f"{release_id}:{row['normalized_email']}".encode()
            ).hexdigest()
        )
        sample = []
        for row in rows[:size]:
            payload = row["payload"] or {}
            decision = self._evaluate(row, job, campaign, suppression, now)
            sample.append(
                {
                    "email": row["live_email"],
                    "decision": payload.get("campaign_decision"),
                    "routing_status": payload.get("routing_status"),
                    "mailbox_status": payload.get("mailbox_status"),
                    "evidence_source": row["evidence_source"],
                    "evidence_observed_at": row["evidence_observed_at"],
                    "evidence_expires_at": row["evidence_expires_at"],
                    "eligible_now": decision.released,
                    "reasons": list(decision.reasons),
                }
            )
        return sample

    def reconciliation(self, tenant: str, campaign_id: UUID) -> tuple[list[str], list[list]]:
        """One line per source row: what was decided and where it went."""
        with self.jobs.connect() as connection:
            campaign = self._campaign_row(connection, tenant, campaign_id)
            run = self._release_run(connection, tenant, campaign)
            suppression = self.suppression(tenant, connection)
            facts = self._CURRENT_FACTS.format(contact="c.id", address="c.normalized_email")
            rows = connection.execute(
                f"""SELECT c.row_number, c.email, c.fields, c.id AS contact_id,
                       res.decision, res.payload, rel.wave, rel.status AS wave_status,
                       rel_row.contact_id AS released_contact, {self._FACT_COLUMNS}
                   FROM app_contacts c
                   LEFT JOIN app_run_rows rr ON rr.job_id = %(job)s AND rr.contact_id = c.id
                   LEFT JOIN verification_job_rows res
                       ON res.job_id = rr.job_id AND res.source_row = rr.source_row
                   LEFT JOIN app_release_rows rel_row ON rel_row.campaign_id = %(campaign)s
                       AND rel_row.normalized_email = c.normalized_email
                   LEFT JOIN app_releases rel ON rel.id = rel_row.release_id
                   {facts}
                   WHERE c.list_id = %(list)s ORDER BY c.row_number""",
                {
                    "job": run["job_id"],
                    "tenant": tenant,
                    "campaign": campaign_id,
                    "list": campaign["list_id"],
                },
            ).fetchall()
        columns = campaign["list_columns"] or []
        now = datetime.now(UTC)
        out = []
        for row in rows:
            reasons: list[str] = []
            wave = ""
            if row["decision"] is None:
                status = "UNVERIFIED"
                reasons = ["NOT_IN_LATEST_RUN"]
            elif row["wave"] is not None and row["released_contact"] == row["contact_id"]:
                status = f"WAVE_{row['wave_status']}"
                wave = row["wave"]
            elif row["wave"] is not None:
                status = "DUPLICATE_ADDRESS"
                reasons = [f"RELEASED_IN_WAVE_{row['wave']}"]
                wave = row["wave"]
            elif row["decision"] != "TARGET":
                status = row["decision"]
                reasons = list((row["payload"] or {}).get("reason_codes") or [])
            else:
                decision = self._evaluate(row, run, campaign, suppression, now)
                status = "RELEASABLE" if decision.released else "HELD"
                reasons = list(decision.reasons)
            out.append(
                [
                    row["row_number"],
                    row["email"],
                    *(row["fields"].get(column, "") for column in columns),
                    row["decision"] or "UNVERIFIED",
                    status,
                    "|".join(reasons),
                    wave,
                    row["evidence_source"] or "",
                    row["evidence_observed_at"].isoformat() if row["evidence_observed_at"] else "",
                ]
            )
        header = [
            "row",
            "email",
            *columns,
            "run_decision",
            "release_status",
            "reasons",
            "wave",
            "evidence_source",
            "evidence_observed_at",
        ]
        return header, out

    def import_outcomes(
        self, tenant: str, user_id: UUID | None, campaign_id: UUID, text: str
    ) -> dict:
        outcomes = list(parse_events(text))
        counts = Counter()
        with self.jobs.connect() as connection:
            campaign = self._campaign_row(connection, tenant, campaign_id)
            for outcome in outcomes:
                inserted = connection.execute(
                    """INSERT INTO app_campaign_events (campaign_id, tenant, normalized_email,
                       classification, occurred_at, smtp_code, enhanced_status, message_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                    (
                        campaign_id,
                        tenant,
                        outcome.normalized_email,
                        outcome.classification,
                        outcome.occurred_at,
                        outcome.smtp_code,
                        outcome.enhanced_status,
                        outcome.message_id,
                    ),
                ).rowcount
                counts["imported" if inserted else "duplicates"] += 1
                if inserted:
                    counts[outcome.classification] += 1
            sent = {
                row["normalized_email"]
                for row in connection.execute(
                    """SELECT rr.normalized_email FROM app_release_rows rr
                       JOIN app_releases r ON r.id = rr.release_id
                       WHERE r.campaign_id = %s AND r.status IN ('SENT', 'RECONCILED')""",
                    (campaign_id,),
                )
            }
        suppress = {
            (outcome.normalized_email, outcome.classification)
            for outcome in outcomes
            if outcome.classification in SUPPRESSING
        }
        added = self.add_suppressions(
            tenant,
            user_id,
            [("EMAIL", email, kind.replace("_", " ")) for email, kind in sorted(suppress)],
            f"campaign:{campaign['name']}"[:120],
        )
        # LAW-5: an opt-out or complaint removes the person for every workspace.
        everywhere = {"unsubscribe": "opt_out", "complaint": "complaint"}
        for kind, reason in everywhere.items():
            emails = sorted(email for email, found in suppress if found == kind)
            if emails:
                SuppressionStore(self.jobs).add(emails, reason, "campaign")
        return {
            "rows": len(outcomes),
            "imported": counts["imported"],
            "duplicates": counts["duplicates"],
            "unmatched": sum(1 for outcome in outcomes if outcome.normalized_email not in sent),
            "by_class": {k: v for k, v in counts.items() if k not in {"imported", "duplicates"}},
            "suppressions_added": added["added"],
            "rules_version": OUTCOME_RULES_VERSION,
        }

    def campaign_stats(self, tenant: str, campaign_id: UUID) -> dict:
        with self.jobs.connect() as connection:
            return self._stats(connection, tenant, campaign_id)

    @staticmethod
    def _stats(connection, tenant: str, campaign_id: UUID) -> dict:
        """Attempts come from matched sending-platform records, never from 'marked sent'."""
        sent_rows = """SELECT rr.normalized_email FROM app_release_rows rr
            JOIN app_releases r ON r.id = rr.release_id
            WHERE r.tenant = %(tenant)s AND r.campaign_id = %(campaign)s
              AND r.status IN ('SENT', 'RECONCILED')"""
        params = {"tenant": tenant, "campaign": campaign_id, "attempts": list(ATTEMPT_CLASSES)}
        handed_off = connection.execute(
            f"SELECT count(*) AS n FROM ({sent_rows}) s", params
        ).fetchone()["n"]
        matched = f"""FROM app_campaign_events e
            WHERE e.tenant = %(tenant)s AND e.campaign_id = %(campaign)s
              AND e.normalized_email IN ({sent_rows})"""
        attempted = connection.execute(
            f"SELECT count(DISTINCT e.normalized_email) AS n {matched} "
            "AND e.classification = ANY(%(attempts)s)",
            params,
        ).fetchone()["n"]
        counts = {
            row["classification"]: row["n"]
            for row in connection.execute(
                f"SELECT e.classification, count(DISTINCT e.normalized_email) AS n {matched} "
                "GROUP BY e.classification",
                params,
            )
        }
        unmatched = connection.execute(
            f"""SELECT count(*) AS n FROM app_campaign_events e
               WHERE e.tenant = %(tenant)s AND e.campaign_id = %(campaign)s
                 AND e.normalized_email NOT IN ({sent_rows})""",
            params,
        ).fetchone()["n"]
        return {**summarize(attempted, counts, handed_off), "unmatched_events": unmatched}

    # ----- overview ------------------------------------------------------------

    def overview(self, tenant: str) -> dict:
        with self.jobs.connect() as connection:
            totals = connection.execute(
                """SELECT
                     (SELECT count(*) FROM app_lists WHERE tenant = %(t)s) AS lists,
                     (SELECT count(*) FROM app_contacts c JOIN app_lists l ON l.id = c.list_id
                      WHERE l.tenant = %(t)s) AS contacts,
                     (SELECT count(*) FROM app_suppressions WHERE tenant = %(t)s) AS suppressions,
                     (SELECT count(*) FROM app_evidence WHERE tenant = %(t)s
                      AND expires_at > now()) AS fresh_evidence,
                     (SELECT count(*) FROM app_campaigns WHERE tenant = %(t)s) AS campaigns,
                     (SELECT count(*) FROM app_runs r JOIN verification_jobs j ON j.id = r.job_id
                      WHERE r.tenant = %(t)s AND j.state IN ('QUEUED', 'PROCESSING'))
                      AS active_runs""",
                {"t": tenant},
            ).fetchone()
        return {
            "totals": totals,
            "lists": self.lists(tenant)[:5],
            "runs": self.runs(tenant)[:5],
            "campaigns": self.campaigns(tenant)[:5],
        }


def _run_brief(run: dict | None) -> dict | None:
    if run is None:
        return None
    return {
        "id": run["job_id"],
        "profile": run["profile"],
        "state": run.get("state"),
        "counts": run.get("counts"),
        "created_at": run["created_at"],
        "mailbox_route": run.get("mailbox_route"),
    }


PROFILE_NOTES = {
    "conservative": "Personal business addresses only. Holds role inboxes and free providers.",
    "business-roles": "Allows info@/sales@ style role inboxes. Holds free providers.",
    "logistics-outreach": (
        "For logistics prospecting: allows role inboxes and free providers (owner-operators), "
        "still excludes system addresses, catch-all and unconfirmed mailboxes."
    ),
}


def _profile_details(name: str) -> dict:
    profile = PROFILES[name]
    return {
        "name": name,
        "version": profile.version,
        "minimum_score": profile.minimum_score,
        "allow_role_based": profile.allow_role_based,
        "allow_free_email": profile.allow_free_email,
        "description": PROFILE_NOTES.get(name, ""),
    }


def profiles() -> list[dict]:
    return [_profile_details(name) for name in PROFILES]


def _checklist(campaign, run, pending, suppressions, latest_evidence) -> list[dict]:
    def item(key, label, state, detail):
        return {"key": key, "label": label, "state": state, "detail": detail}

    counts = (run or {}).get("counts") or {}
    items = [
        item(
            "list",
            "Contact list attached",
            "done" if campaign["list_id"] else "todo",
            campaign["list_name"] or "Choose the list this campaign sends to.",
        ),
        item(
            "run",
            "Verification run with this profile",
            "done" if run else ("waiting" if pending else "todo"),
            f"{pending['state'].title()} run in progress."
            if pending and not run
            else (
                f"Latest run: {counts.get('targets', 0):,} Targets of {counts.get('full', 0):,}."
                if run
                else f"Run the list with the {campaign['profile']} profile."
            ),
        ),
        item(
            "evidence",
            "Mailbox evidence imported",
            "done" if latest_evidence else "todo",
            "Targets need confirmed mailboxes from a verifier import."
            if not latest_evidence
            else (
                "Evidence was imported after the latest run. Re-run to apply it."
                if run and latest_evidence > run["created_at"]
                else "Evidence is applied in the latest run."
            ),
        ),
        item(
            "suppression",
            "Suppression list loaded",
            "done" if suppressions else "warn",
            f"{suppressions:,} entries are re-checked at every release."
            if suppressions
            else "Add past unsubscribes and do-not-contact entries before releasing.",
        ),
        item(
            "pause_owner",
            "Pause owner named",
            "done" if campaign.get("pause_owner") else "todo",
            campaign.get("pause_owner") or "Name who can pause this campaign at any time.",
        ),
        item(
            "domain",
            "Sending domain set",
            "done" if campaign["sending_domain"] else "warn",
            campaign["sending_domain"]
            or "Use a separate, authenticated (SPF, DKIM, DMARC) sending domain.",
        ),
    ]
    if run and latest_evidence and latest_evidence > run["created_at"]:
        items[2]["state"] = "warn"
    return items


def dump(value) -> str:
    return json.dumps(value, default=str)
