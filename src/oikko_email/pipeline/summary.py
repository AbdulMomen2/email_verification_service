"""What is in an upload, before anything is spent on it."""

from oikko_email.ingest import Mapping, read_table, records
from oikko_email.pipeline.prepare import identity
from oikko_email.saas.credit_store import key_of
from oikko_email.saas.suppression_store import SuppressionStore, normalize


def summarize(store, tenant: str, content: bytes, mapping: Mapping, job_type: str) -> dict:
    table = read_table(content)
    leads = duplicates = unusable = 0
    seen, rows = set(), []
    for record in records(table, mapping):
        leads += 1
        key = identity(job_type, record.values)
        if key is not None and key in seen:
            duplicates += 1
            continue
        seen.add(key)
        email = normalize(record.values.get("email", "")) if job_type != "find" else None
        findable = (
            mapping.can_find
            and job_type != "verify"
            and bool(record.values.get("full_name") or record.values.get("first_name"))
        )
        if email is None and not findable:
            unusable += 1
        else:
            rows.append((email, findable))
    emails = list({email for email, _ in rows if email})
    blocked = SuppressionStore(store, tenant).match(emails)
    with store.connect() as connection:
        # Only this workspace's own answers: what others asked stays theirs.
        known = {
            row["normalized_email"]
            for row in connection.execute(
                "SELECT normalized_email FROM verifier_results WHERE tenant = %s"
                " AND normalized_email = ANY(%s) AND expires_at > now()",
                (tenant, emails),
            ).fetchall()
        }
        paid = {
            bytes(row["email"])
            for row in connection.execute(
                "SELECT email FROM credit_emails WHERE tenant = %s AND email = ANY(%s)"
                " AND charged_at > now() - make_interval(days => 25)",
                (tenant, [key_of(email) for email in emails]),
            ).fetchall()
        }
    open_rows = [(email, findable) for email, findable in rows if email not in blocked]
    return {
        "leads": leads,
        "duplicates": duplicates,
        "unusable": unusable,
        "blocked": len(rows) - len(open_rows),
        "known": sum(email in known for email, _ in open_rows),
        "to_check": sum(email not in known for email, _ in open_rows),
        # An address that was paid for is free, unless the finder may still replace it.
        "max_credits": sum(findable or key_of(email) not in paid for email, findable in open_rows),
    }
