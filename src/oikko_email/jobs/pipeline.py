"""Tenant-scoped pipeline reporting over committed verification evidence."""

from collections import Counter
from uuid import UUID

from oikko_email.jobs.store import FIRST_TARGET_ROWS, LIVE, METADATA, JobStore

# The same fixed expressions are used for counts, filtered pages and exports.
# Older rows can recover mailbox and DNS evidence from recorded reason codes.
REASONS = "payload->'reason_codes'"
DNS = """(CASE WHEN payload ? 'routing_status' THEN payload->>'routing_status' ELSE
    (SELECT reason FROM jsonb_array_elements_text(payload->'reason_codes') AS reason
     WHERE reason IN ('MX_PRESENT','IMPLICIT_MX','NULL_MX','NO_MAIL_SERVER','DOMAIN_NOT_FOUND',
       'MALFORMED_MX','MX_NO_ADDRESS','DNS_DESTINATION_BLOCKED','DNS_TIMEOUT',
       'DNS_TEMPORARY_FAILURE','DNS_BUDGET_EXHAUSTED') LIMIT 1) END)"""
MAILBOX = """(CASE WHEN payload ? 'mailbox_status' THEN payload->>'mailbox_status' ELSE
    (SELECT reason FROM jsonb_array_elements_text(payload->'reason_codes') AS reason
     WHERE (starts_with(reason, 'MAILBOX_') AND reason <> 'MAILBOX_EVIDENCE_REQUIRED')
        OR reason IN ('ACCEPT_ALL_CONFIRMED','SMTPUTF8_UNSUPPORTED')
     LIMIT 1) END)"""

REVIEW_BLOCKERS = {
    "routing": "Domain routing unresolved",
    "mailbox_missing": "Mailbox evidence missing",
    "mailbox_inconclusive": "Mailbox evidence inconclusive",
    "policy": "Campaign policy or risk review",
    "input": "Address or domain needs review",
    "other": "Other recorded review reasons",
}
REVIEW_BLOCKER = f"""CASE WHEN decision <> 'REVIEW' THEN NULL
    WHEN {DNS} IN ('DNS_TIMEOUT','DNS_TEMPORARY_FAILURE','DNS_BUDGET_EXHAUSTED',
        'DNS_DESTINATION_BLOCKED','MALFORMED_MX','MX_NO_ADDRESS') THEN 'routing'
    WHEN {REASONS} ?| array['DOMAIN_LITERAL_UNSUPPORTED','DOMAIN_TYPO_SUGGESTION',
        'PRIVACY_RELAY_DOMAIN'] THEN 'input'
    WHEN {REASONS} ?| array['DOMAIN_RISK_REVIEW','PROFILE_FREE_EMAIL','PROFILE_ROLE_ADDRESS',
        'BELOW_MINIMUM_SCORE'] THEN 'policy'
    WHEN {MAILBOX} = 'MAILBOX_UNCHECKED' THEN 'mailbox_missing'
    WHEN {MAILBOX} IS NOT NULL THEN 'mailbox_inconclusive'
    ELSE 'other' END"""

# Labels and identifiers are stable across client versions.
STAGES = {
    "syntax": (
        "Syntax and IDNA",
        f"""CASE WHEN {REASONS} ? 'SYNTAX_OK' THEN 'accepted'
             WHEN {REASONS} ? 'EMAIL_MISSING' THEN 'missing'
             WHEN {REASONS} ? 'INVALID_SYNTAX' THEN 'invalid'
             WHEN {REASONS} ? 'DOMAIN_LITERAL_UNSUPPORTED' THEN 'unsupported'
             ELSE 'unknown' END""",
        {
            "accepted": "Syntax accepted",
            "missing": "Missing address",
            "invalid": "Invalid syntax",
            "unsupported": "Unsupported domain literal",
            "unknown": "No syntax evidence",
        },
    ),
    "suppression": (
        "Suppression",
        f"""CASE WHEN {REASONS} ?| array['SUPPRESSED_EMAIL','SUPPRESSED_DOMAIN'] THEN 'matched'
             ELSE 'no_match' END""",
        {"matched": "Suppression match", "no_match": "No recorded match"},
    ),
    "classification": (
        "Address classification and risk",
        f"""CASE WHEN {REASONS} ? 'DISPOSABLE_DOMAIN' THEN 'disposable'
             WHEN {REASONS} ? 'SYSTEM_ROLE_ADDRESS' THEN 'system_role'
             WHEN {REASONS} ? 'DOMAIN_TYPO_SUGGESTION' THEN 'typo'
             WHEN {REASONS} ? 'PRIVACY_RELAY_DOMAIN' THEN 'relay'
             WHEN {REASONS} ?| array['DOMAIN_RISK_REVIEW','TOXIC_DOMAIN_FEED_MATCH']
                  OR payload->>'spam_trap_status' = 'MATCHED_FEED'
                  OR (jsonb_typeof(payload->'risk_signals') = 'array'
                      AND payload->'risk_signals' <> '[]'::jsonb) THEN 'risk'
             WHEN NOT ({REASONS} ? 'SYNTAX_OK') THEN 'unchecked'
             ELSE 'classified' END""",
        {
            "classified": "Classified",
            "disposable": "Disposable domain",
            "system_role": "System address",
            "typo": "Possible domain typo",
            "relay": "Privacy relay",
            "risk": "Recorded risk flag",
            "unchecked": "Classification unavailable",
        },
    ),
    "routing": (
        "DNS and mail routing",
        f"""CASE
             WHEN {DNS} IN ('MX_PRESENT','IMPLICIT_MX') THEN 'routed'
             WHEN {DNS} IN ('NULL_MX','NO_MAIL_SERVER','DOMAIN_NOT_FOUND') THEN 'no_route'
             WHEN {DNS} IN ('MALFORMED_MX','MX_NO_ADDRESS','DNS_DESTINATION_BLOCKED')
                  THEN 'unusable'
             WHEN {DNS} = 'DNS_BUDGET_EXHAUSTED' THEN
                  CASE WHEN payload->'dns'->>'mx_truncated' = 'true' THEN 'mx_limit'
                       ELSE 'budget_exhausted' END
             WHEN {DNS} IN ('DNS_TIMEOUT','DNS_TEMPORARY_FAILURE') THEN 'deferred'
             ELSE 'unchecked' END""",
        {
            "routed": "Mail route found",
            "no_route": "No mail route",
            "unusable": "Unusable or blocked route",
            "deferred": "DNS deferred",
            "budget_exhausted": "DNS job limit reached",
            "mx_limit": "MX target limit reached",
            "unchecked": "No routing evidence",
        },
    ),
    "mailbox": (
        "Mailbox evidence",
        f"""CASE
             WHEN {MAILBOX} = 'MAILBOX_ACCEPTED' THEN 'confirmed'
             WHEN {MAILBOX} = 'MAILBOX_NOT_FOUND' THEN 'not_found'
             WHEN {MAILBOX} = 'ACCEPT_ALL_CONFIRMED' THEN 'catch_all'
             WHEN {MAILBOX} IN ('MAILBOX_GREYLISTED','MAILBOX_TEMPORARY_FAILURE',
                                'MAILBOX_QUOTA_EXCEEDED') THEN 'deferred'
             WHEN {MAILBOX} IN ('MAILBOX_POLICY_BLOCKED','SMTPUTF8_UNSUPPORTED') THEN 'blocked'
             WHEN {MAILBOX} IN ('MAILBOX_ACCEPTED_UNCONFIRMED','MAILBOX_INCONCLUSIVE')
                  THEN 'inconclusive'
             ELSE 'unchecked' END""",
        {
            "confirmed": "Mailbox accepted",
            "not_found": "Mailbox not found",
            "catch_all": "Catch-all",
            "deferred": "Mailbox deferred",
            "blocked": "Policy or capability block",
            "inconclusive": "Inconclusive",
            "unchecked": "No mailbox evidence",
        },
    ),
    "decision": (
        "Campaign decision",
        """CASE WHEN decision = 'TARGET' THEN 'target'
             WHEN decision = 'REVIEW' THEN 'review' ELSE 'reject' END""",
        {"target": "Target rows", "review": "Needs review", "reject": "Rejected"},
    ),
}

STAGE_COLUMNS = ", ".join(f"{stage[1]} AS {key}" for key, stage in STAGES.items())


class PipelineStore:
    def __init__(self, jobs: JobStore) -> None:
        self.jobs = jobs

    @staticmethod
    def _job(connection, tenant: str, job_id: UUID):
        return connection.execute(
            f"SELECT {METADATA}, run_after FROM verification_jobs "
            f"WHERE id = %s AND tenant = %s AND {LIVE}",
            (job_id, tenant),
        ).fetchone()

    def summary(self, tenant: str, job_id: UUID) -> dict | None:
        positions = ", ".join(str(index) for index in range(1, len(STAGES) + 3))
        with self.jobs.connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            job = self._job(connection, tenant, job_id)
            if job is None:
                return None
            grouped = connection.execute(
                f"""SELECT {STAGE_COLUMNS}, {REVIEW_BLOCKER} AS review_blocker,
                    payload->>'campaign_rules_version' AS rules_version, count(*) AS row_count,
                    count(payload->>'sender_risk_score') AS risk_scored,
                    count(payload->>'mailbox_confidence_score') AS mailbox_scored,
                    count(payload->>'campaign_fit_breakdown') AS fit_explained
                    FROM verification_job_rows
                    WHERE job_id = %s GROUP BY {positions}""",
                (job_id,),
            ).fetchall()
        totals = {key: Counter() for key in STAGES}
        blockers = Counter()
        for group in grouped:
            for stage, counter in totals.items():
                counter[group[stage]] += group["row_count"]
            blockers[group["review_blocker"]] += group["row_count"]
        processed = sum(group["row_count"] for group in grouped)
        submitted = job["submitted_rows"]
        if submitted is None and job["state"] == "COMPLETED":
            submitted = processed
        return {
            "job_id": job["id"],
            "state": job["state"],
            "updated_at": job["updated_at"],
            "submitted_rows": submitted,
            "processed_rows": processed,
            "remaining_rows": None if submitted is None else max(submitted - processed, 0),
            "error_code": job["error_code"],
            "next_attempt_at": job["run_after"]
            if job["state"] == "QUEUED" and job["error_code"]
            else None,
            "attempts": job["attempts"],
            "profile": job["profile"],
            "campaign_rules_versions": sorted(
                {group["rules_version"] for group in grouped if group["rules_version"]}
            )
            or ([job["campaign_rules_version"]] if job["campaign_rules_version"] else []),
            "score_coverage": {
                key: sum(group[key] for group in grouped)
                for key in ("risk_scored", "mailbox_scored", "fit_explained")
            },
            "review_blockers": [
                {"key": key, "label": label, "count": blockers[key]}
                for key, label in REVIEW_BLOCKERS.items()
                if blockers[key]
            ],
            "dns_requested": job["dns_requested"],
            "mailbox_route": job["mailbox_route"],
            "unique_targets": (job["counts"] or {}).get("targets", 0),
            "stages": [
                {
                    "key": key,
                    "label": title,
                    "outcomes": [
                        {"key": outcome, "label": label, "count": totals[key][outcome]}
                        for outcome, label in outcomes.items()
                    ],
                }
                for key, (title, _, outcomes) in STAGES.items()
            ],
        }

    def rows(
        self,
        tenant: str,
        job_id: UUID,
        stage: str,
        outcome: str,
        after: int,
        size: int,
        *,
        review_blocker: str | None = None,
        unique_targets: bool = False,
    ):
        expression = STAGES[stage][1]
        extra = f"AND ({REVIEW_BLOCKER}) = %s" if review_blocker else ""
        if unique_targets:
            extra = f"AND {FIRST_TARGET_ROWS}"
        qualifier = [job_id if unique_targets else review_blocker] if extra else []
        with self.jobs.connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            if self._job(connection, tenant, job_id) is None:
                return None
            rows = connection.execute(
                f"""SELECT source_row, payload - 'normalized_email' AS payload, {STAGE_COLUMNS},
                    {REVIEW_BLOCKER} AS review_blocker FROM verification_job_rows
                    WHERE job_id = %s AND source_row > %s AND ({expression}) = %s {extra}
                    ORDER BY source_row LIMIT %s""",
                (job_id, after, outcome, *qualifier, size + 1),
            ).fetchall()
        return {
            "rows": [
                {
                    **row["payload"],
                    "review_blocker": row["review_blocker"],
                    "pipeline_path": [
                        {"stage": title, "outcome": labels[row[key]]}
                        for key, (title, _, labels) in STAGES.items()
                    ],
                }
                for row in rows[:size]
            ],
            "next_after": rows[size - 1]["source_row"] if len(rows) > size else None,
        }

    def export(
        self, tenant: str, job_id: UUID, stage: str, outcome: str, review_blocker: str | None = None
    ):
        expression = STAGES[stage][1]
        extra = f"AND ({REVIEW_BLOCKER}) = %s" if review_blocker else ""
        with self.jobs.connect() as connection, connection.cursor(name="pipeline_export") as cursor:
            cursor.execute(
                # The release gate needs the canonical key; job_csv never writes it.
                f"""SELECT payload
                    FROM verification_job_rows AS result
                    WHERE job_id IN (SELECT id FROM verification_jobs
                    WHERE id = %s AND tenant = %s AND {LIVE}
                    AND state IN ('COMPLETED','FAILED')) AND ({expression}) = %s {extra}
                    ORDER BY source_row""",
                (job_id, tenant, outcome, *([review_blocker] if review_blocker else [])),
            )
            for row in cursor:
                yield row["payload"]
