# Stage 2 verification jobs

The Python API and worker share the Stage 1 verification engine. The worker
currently runs syntax, classification and campaign decisions locally.
Mailbox evidence remains UNKNOWN when no live route is configured.

## Resources and setup

- A PostgreSQL database with a dedicated application credential. Use an
  existing PostgreSQL installation or a private PostgreSQL container.
  Keep its port private and inject the connection string as
  `OIKKO_JOBS_DSN` into the API and worker.
- A high-entropy API token per tenant. Generate each token locally using
  `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` and store
  it in your secret manager. Configure the API with a JSON map of
  SHA-256 token digests to tenant IDs in `OIKKO_JOB_TOKENS`. Raw tokens are
  supplied only by clients in the Authorization header.
- The existing prospect CSV. The upload parser retains only the configured
  email column, preserving logical source-row numbers.
- An HTTPS ingress with request timeouts and rate limits for external
  deployment. Disable access logs that include sensitive client inputs.

Run the schema initialization before starting the service. Use the existing
Docker image with separate commands for the API and worker, or run locally
using the locked Python environment.

```sh
uv run --locked python -m oikko_email.jobs.worker --migrate
uv run --locked python -m oikko_email.jobs.worker
uv run --locked uvicorn oikko_email.api.app:app_from_env --factory --host 127.0.0.1 --port 8766 --no-access-log
```

## Generate a token in the dashboard

For a private local installation, enable `OIKKO_LOCAL_WORKSPACE_SETUP=true`
on the API and set `OIKKO_JOBS_DSN` to that installation's PostgreSQL database.
Run the job migration, restart the API bound directly to `127.0.0.1`, and open
**Job API tokens**. Name the first token, then select **Create workspace and
token**. For an existing workspace, enter the current token once to sign in.
Use **Create token** to add a name and **Use in this browser** to make it active.
Switching tokens keeps your existing jobs accessible within the same workspace.

The API generates each secret, shows it once, and stores its SHA-256 digest
alongside the token name in PostgreSQL. Copy the secret to a password manager
if a separate API client needs it. The dashboard restores a separate HttpOnly
browser session for up to 30 days. Revoking a named token invalidates that
token and its linked browser sessions.

Each dedicated local database supports one private workspace. Use a direct
loopback URL for setup. Hosted and region-pinned installations use the
operator-provisioned token flow.

### Recover a local workspace

If your browser is signed out and you no longer have a saved token, open
**New verification** and select **Recover workspace access**. Give the
displayed request ID to the operator of the local job database. With the same
`OIKKO_JOBS_DSN` used by the worker, the operator runs the following command
using the ID displayed in the requesting browser.

```bash
uv run --locked python -m oikko_email.jobs.workspace_recovery REQUEST_ID
```

The request can be approved within 15 minutes. Approval unlocks token creation
for one hour in the requesting browser. Enter a name and select **Create token
and reconnect**. This adds a token to the existing workspace and preserves its
jobs. The recovery ID can be shared with the operator. Keep token secrets in
your password manager.

## API flow

New jobs pin their campaign policy version at submission. Existing jobs retain
the rules used for their committed rows, including after a worker restart.
`conservative-v7` and `business-roles-v4` compute campaign fit from address
category and the selected profile. The score starts at 100. Free-provider,
relay and shared-inbox classifications can deduct points independently.
Generic and department inboxes on unlisted domains score 65 under
`business-roles-v4` against its 60-point minimum. A Target decision still
requires confirmed mailbox evidence and the other policy gates. Fit, sender
risk and mailbox confidence are distinct heuristic metrics. Unavailable
mailbox or risk evidence does not produce a numeric score.

| Method and path | Purpose |
| --- | --- |
| GET /api/v1/jobs/profiles | List versioned campaign profiles |
| POST /api/v1/jobs/inspect | Inspect one email locally via a JSON object with an email field |
| POST /api/v1/jobs | Submit a UTF-8 text/csv body with an Idempotency-Key header |
| GET /api/v1/jobs | List the authenticated tenant's jobs |
| GET /api/v1/jobs/{id} | Read state, attempt count, and aggregate results |
| GET /api/v1/jobs/{id}/results | Read cursor-paginated results with optional decision filter |
| GET /api/v1/jobs/{id}/exports/{kind} | Download full, targets, review, or rejected |
| DELETE /api/v1/jobs/{id} | Delete the input and cascading result rows |

The upload defaults to `Official Business Email` and the `conservative`
profile. Override with `email_column` and `profile` query parameters.
Status and result requests require the same tenant's bearer token. The
API returns a Location header when an upload is accepted.

## Processing and verification

The claim transaction uses SKIP LOCKED and a two-minute lease. A new attempt
can take over an expired lease. A superseded worker cannot commit results.
Rows and counts commit atomically. Retryable worker failures are rescheduled
with backoff, with at most three attempts. Uploads are limited to 32 MiB
and two concurrent uploads per API process. Each tenant may have ten active
jobs. The report API's global per-process admission limit also applies.

Integration tests use a disposable PostgreSQL database via
`OIKKO_TEST_JOBS_DSN`. The logistics acceptance run processed 114,661 rows
through upload, worker, results and deletion. It produced 114,645 Review,
16 Rejected, and zero Targets.

Deployment-specific load testing, live verifier validation, per-tenant
suppression configuration, and row-level checkpointing for network-bound
work remain open. This worker is for bounded local processing.

## Automatic job retention

Set `OIKKO_JOB_RETENTION_SECONDS` in the API environment to a value from 1
second to 30 days. The default is **24 hours**. The API records an immutable
job expiration at upload time and returns `expires_at`. Changing the
setting affects future uploads. Jobs created before the schema update retain
their existing behavior and can be reviewed or deleted by their owner.

Run the worker continuously. It reclaims expired jobs in bounded,
lock-skipping batches and cascades deletion of the stored email input and
results. The API hides an expired job even when physical deletion is
waiting on a locked row. A request that began streaming before expiration
can finish. Clients should use a new idempotency key for a new upload
after an old job expires.

For a maintenance run, invoke
`uv run --locked python -m oikko_email.jobs.worker --purge-expired` to purge
one batch. Use the normal worker to drain larger backlogs. Run the schema
migration before rolling out the updated API and worker.

For a deployment-wide retention commitment, obtain your PostgreSQL host or
backup provider's documented backup, replica, WAL, and snapshot lifecycle
settings. Verify deletion and restore behavior on staging. Manage exports,
local JSONL/SQLite snapshots and downloaded CSV copies under the same data
handling policy. The job worker only purges the application database.

## Tenant suppression

To enable enforcement, set `OIKKO_SUPPRESSION_DIR` to the same
operator-managed, read-only directory for the API and worker. Create one
`scope,value` CSV per tenant. Name it using the SHA-256 hex digest of the tenant
identifier followed by `.csv`. Use an explicit header-only CSV for a tenant with
zero entries. The API and worker fail closed when the configured policy is
missing or invalid. Publish replacements atomically. The worker reads the
current policy when it starts processing a job. Completed reports represent
the policy at processing time. The API and worker skip suppression when the
directory is unset.

## React operator workflow

Build the frontend and start the FastAPI app with the job service enabled.
Open **Verification jobs**, enter the tenant job API token, select a CSV and
profile, and submit. The token lives in browser memory. The dashboard polls
the jobs API, lists recent jobs, shows attempts and expiry, and supports
cursor-paginated results, row detail, and all four downloads.

## Optional DNS routing

Pass `dns=true` to single inspection or bulk submissions to collect DNS
routing evidence. The dashboard exposes this as **Check DNS routes**.
Run the schema migration before rollout. See the
[DNS and SMTPUTF8 acceptance guide](RFC_DNS_ACCEPTANCE.md) for limits,
evidence fields, and staging requirements.

## Domain risk and mailbox retries

See the [risk, retry and calibration guide](RISK_AND_RETRY.md) for the
migration, approved catalog setup, loopback SMTP acceptance, scheduled
retry behavior and labeled score evaluation.
