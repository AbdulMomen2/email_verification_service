"""MCP tools for the Oikko email finder and verifier.

Run locally over stdio (`oikko-email mcp`) or as Streamable HTTP mounted at /mcp
on the API (bearer token = an Oikko API key). Tools return compact JSON with the
verdict, its confidence and a readable evidence trail.
"""

from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

INSTRUCTIONS = """\
Oikko has two services that can be used alone or in sequence.

1. Email verifier: checks whether an address can receive mail, without sending
   anything (syntax, domain, DNS MX, provider, SMTP RCPT probe with a catch-all
   control). Statuses: valid, invalid, accept_all (domain accepts everything, so
   the mailbox cannot be proven; a score 0-100 says how likely it is), risky
   (role address, disposable, full mailbox, possible typo, low-score accept-all),
   unknown (no answer about the mailbox; final=false means checks go on in the
   background: call get_lookup with the request_id after retry_after_seconds)
   and do_not_mail (suppressed). Every result has a sub_status and reasons.
2. Email finder: finds a PERSON's work email from their name plus the company
   domain, website or any work email at the company. It learns the company's
   address pattern, verifies candidates, and reports status valid only when the
   mail server confirmed the mailbox. not_found carries the reason
   (all_candidates_rejected, personal_domain, no_mail_host, ...). It does not work
   for a company alone.

Use verify_email/verify_emails for addresses you have, find_email/find_emails
for people, and start_list_job for files or long lists (then poll get_job and
read get_job_rows). Treat accept_all, risky and unknown as unconfirmed.
"""

Person = dict[str, str]
MaxAge = Annotated[
    float | None,
    Field(
        description="Re-check a cached verdict older than this many days (use 7 before sending)",
        ge=0,
        le=365,
    ),
]


def build_server(backend, *, http: bool = False, mounted: bool = False) -> FastMCP:
    """`mounted`: served behind the API's bearer-token check, so host checks are off."""
    server = FastMCP(
        "Oikko email finder and verifier",
        instructions=INSTRUCTIONS,
        stateless_http=http,
        json_response=http,
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
        if mounted
        else None,
    )

    @server.tool()
    def verify_email(
        email: Annotated[str, Field(description="The email address to verify", max_length=320)],
        max_age_days: MaxAge = None,
    ) -> dict:
        """Verify one email address: valid, invalid, accept_all, risky, unknown or do_not_mail."""
        return backend.verify([email], max_age_days)[0]

    @server.tool()
    def verify_emails(
        emails: Annotated[list[str], Field(description="Up to 100 addresses", max_length=100)],
        max_age_days: MaxAge = None,
    ) -> list[dict]:
        """Verify up to 100 addresses at once (one SMTP session per domain)."""
        return backend.verify(emails, max_age_days)

    @server.tool()
    def get_lookup(
        request_id: Annotated[str, Field(description="request_id of a result with final=false")],
    ) -> dict:
        """The current answer of an unfinished verify or find: status pending, done or failed."""
        return backend.lookup(request_id)

    @server.tool()
    def find_email(
        full_name: Annotated[str, Field(description="Person's full name, e.g. 'Jane Doe'")] = "",
        first_name: str = "",
        last_name: str = "",
        domain: Annotated[str, Field(description="Company email domain, e.g. acme.com")] = "",
        website: Annotated[str, Field(description="Company website URL")] = "",
        company_email: Annotated[
            str, Field(description="Any known work email at the company (its domain is used)")
        ] = "",
    ) -> dict:
        """Find a person's work email from their name and company domain/website/email.

        Returns status valid (confirmed), accept_all or risky (best candidate on an
        accept-all domain, scored), unknown (no answer yet) or not_found with a sub_status.
        """
        person = {
            "full_name": full_name,
            "first_name": first_name,
            "last_name": last_name,
            "domain": domain,
            "website": website,
            "email": company_email,
        }
        return backend.find([person])[0]

    @server.tool()
    def find_emails(
        people: Annotated[
            list[Person],
            Field(
                description=(
                    "Up to 25 people. Keys: full_name or first_name (+last_name,"
                    " middle_name, alias), and domain/company_domain, website, company or"
                    " email (a work email at the company)."
                ),
                max_length=25,
            ),
        ],
    ) -> list[dict]:
        """Find work emails for up to 25 people. People at the same company share pattern
        learning, so a list with some known emails improves the rest."""
        allowed = {
            "full_name", "first_name", "last_name", "middle_name", "alias", "domain",
            "company_domain", "website", "company", "company_name", "email",
        }  # fmt: skip
        return backend.find([{k: v for k, v in p.items() if k in allowed} for p in people])

    @server.tool()
    def check_domain(
        domain: Annotated[str, Field(description="A mail domain, e.g. acme.com")],
    ) -> dict:
        """Mail routing, provider (Google, Microsoft 365, gateway...) and catch-all state."""
        return backend.domain(domain)

    @server.tool()
    def start_list_job(
        job_type: Annotated[
            Literal["auto", "verify", "find", "find_missing"],
            Field(
                description=(
                    "verify: check an email column. find: find emails for people."
                    " find_missing: verify rows with an email, find the rest. auto: decide"
                    " from the detected columns."
                )
            ),
        ] = "auto",
        file_path: Annotated[
            str | None, Field(description="Local CSV/TSV/XLSX/JSON path (stdio mode only)")
        ] = None,
        csv_text: Annotated[
            str | None, Field(description="Inline CSV or one email per line")
        ] = None,
        column_mapping: Annotated[
            dict[str, str] | None,
            Field(
                description=(
                    "Optional override: field → column name. Fields: email, full_name,"
                    " first_name, last_name, company, domain, website."
                )
            ),
        ] = None,
    ) -> dict:
        """Start a list job for a file or long list in any layout. Columns are detected
        automatically. Poll get_job, then read results with get_job_rows."""
        from oikko_email.mcp_server.backends import content_for

        if http and file_path:
            raise ValueError("file_path is not available over HTTP; send csv_text")
        content, filename = content_for(file_path, csv_text)
        return backend.start_job(content, filename, job_type, column_mapping)

    @server.tool()
    def get_job(job_id: str) -> dict:
        """Progress and status counts of a list job."""
        return backend.get_job(job_id)

    @server.tool()
    def get_job_rows(
        job_id: str,
        status: Annotated[
            str | None,
            Field(description="Comma-separated statuses to keep, e.g. 'valid' or 'found_valid'"),
        ] = None,
        offset: int = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> dict:
        """Row results of a list job (source row number, status, email, confidence)."""
        return backend.job_rows(job_id, status, offset, limit)

    @server.tool()
    def probe_health() -> dict:
        """Whether live mailbox probing works here (port 25, PTR, identity, blocklists)."""
        return backend.health()

    @server.tool()
    def get_usage() -> dict:
        """Verification and find counts for the last 30 days."""
        return backend.usage()

    return server
