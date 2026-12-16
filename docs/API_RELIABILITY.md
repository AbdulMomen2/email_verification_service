# API reliability implementation guidelines

Deliver in four testable parts. Keep the existing `/api/v1/jobs` CSV upload,
completed results, and export behavior compatible with current callers. Use
synthetic addresses and controlled DNS and callback fixtures in acceptance tests.

| Part | Implementation | Acceptance |
| --- | --- | --- |
| #9 Synchronous verification | Start an absolute monotonic deadline before reading the request. Bound admission and provider time separately. Preserve local and suppression evidence when DNS runs out of time. | Exercise fast, slow, and saturated requests. Measure cold and warm p95 and p99 separately, with status and partial-evidence rates. |
| #10 Bulk verification | Accept bounded, replayable chunks into PostgreSQL, keep source positions, and seal uploads before workers can claim them. Commit each result page and its checkpoint in the same fenced transaction. Offer incremental reads and a transactional callback outbox. | Replay a chunk after a lost response. Interrupt and resume a leased job, exhaust one callback delivery, and verify a successful signed callback. Run a synthetic million-row acceptance job. |
| #11 Evidence reuse | Reuse TTL-valid DNS records within one tenant and process. Keep cache size and concurrent lookups bounded. Apply current suppression and campaign rules on every request and job. | Race concurrent lookups, check tenant isolation and expiry, and verify policy changes still take effect. Validate the existing tenant-scoped job key and new chunk replay rules. |
| #12 API contract and SDKs | Expose the versioned job API contract, documented limits, retry guidance, and machine-readable request IDs. Generate client packages from a pinned toolchain and run clean-install tests. | Run a client smoke test for each supported runtime before publishing. Each example must handle throttling without duplicating a write. |

## Failure and privacy rules

- Keep routing, mailbox evidence, sender risk, and campaign decision independent.
  An expired routing budget yields unknown routing evidence. A body or policy
  failure that prevents a complete local assessment yields an HTTP error.
- Upload transactions contain only the selected email field. Maintain contiguous
  source positions across chunks. Concurrent writers serialize on the job row.
  An existing chunk with the same digest is a replay. A different digest for
  that range is a conflict. The seal verifies the expected total.
- Worker writes require the current lease token. A page cursor advances only
  after its rows are durable. A polling response describes the committed prefix
  and state together so callers can safely poll again at the same cursor.
- Put terminal callback events in the database transaction that commits the
  job state. Deliver at least once with a stable event ID and a fresh signed
  timestamp. Receivers enforce a timestamp window and atomically deduplicate
  event IDs with their side effects. Only operator-configured HTTPS destinations
  are accepted, with redirects disabled and egress controlled by deployment.
- Do not put addresses, authentication material, or full URLs in operational
  logs or callbacks. Cap and expire state. Keep tenant identities independent of
  request-supplied data. Use controlled mailbox fixtures for verification.

## Configure and operate

Apply the additive PostgreSQL migration with `python -m oikko_email.jobs.worker --migrate`
before restarting the API and the worker. Continue using the same job DSN,
tenant token configuration, and retention settings. Start a separate callback
dispatcher with `python -m oikko_email.jobs.worker --deliver-webhooks`. Supply
`OIKKO_WEBHOOK_DESTINATIONS` to the dispatcher through deployment secrets. Its
JSON keys are tenant IDs and each value has an operator-approved `url` and
`secret_hex`. Generate a separate secret for each receiver with
`openssl rand -hex 32`. Deploy the receiver first and configure the same secret
there. Operate callback egress behind an allowlist for the approved receiver
addresses, and keep job retention long enough for the retry window.

### Inspection and limits

`POST /api/v1/jobs/inspect?dns=true&deadline_ms=300` accepts a JSON `email`.
`OIKKO_INSPECT_MAX_DEADLINE_MS` defaults to 900 ms. The caller can request
25 ms through the configured maximum. `OIKKO_INSPECT_CONCURRENCY` defaults to
eight running tasks per API process. A request can return `200` with
`inspection_partial=true` and `inspection_incomplete_reason` when it has local
evidence but routing is inconclusive. `408` indicates that the body took too
long. `503` and `Retry-After` indicate that a complete local assessment could
not run within admission or deadline limits.

`GET /api/v1/jobs/limits` returns the tenant's active job cap and approximate
remaining capacity, along with process and upload limits. `X-Request-Id`
identifies a request in logs. `X-Oikko-Concurrency-Limit` and
`X-Oikko-Concurrency-Remaining` are process-local in-flight snapshots. `429`
indicates the tenant's active job cap. `503` covers process capacity and
temporary service failures. Honor integer `Retry-After` seconds when supplied.
Apply bounded backoff with jitter and only retry writes that have a stable
idempotency key or a replayable offset and body.

### Million-row uploads and incremental reads

1. `POST /api/v1/jobs/bulk` with `Idempotency-Key`. The response includes the
   job ID, `Location`, and `submitted_rows`. Repeat the same request key and
   options to recover the job ID after losing the response.
2. Send `PUT /api/v1/jobs/bulk/{job_id}/chunks/{offset}` as `text/csv`. Each
   chunk has a header and up to 10,000 logical rows or 2 MiB. Offsets start at
   zero and advance by the logical row count. The default email column is
   `email`. The receipt returns `next_offset` and `replayed`. Use
   `GET /api/v1/jobs/{job_id}` to recover the committed offset. Use the same
   selected email values when replaying a chunk. Other columns are discarded.
3. `PUT /api/v1/jobs/bulk/{job_id}/seal?expected_rows=N` verifies the total and
   releases the upload to workers. The maximum job size is 1,000,000 rows. The
   legacy single-CSV endpoint still supports its existing smaller limits.
4. Poll `GET /api/v1/jobs/{job_id}/results/partial?after=0&size=100`. Deliver
   each response once to the consumer, then persist `resume_after`. Use the
   same decision filter with that cursor. Drain while `has_more` is true and
   poll again when the committed prefix is caught up and `terminal` is false.
   A failed job may contain a committed prefix. A completed job can also be
   exported by campaign decision. The dashboard shows committed progress and
   lets the operator browse partial rows from Job history.

Each result transaction commits up to 2,000 rows. A result keeps the source row
number, starting at 2 for the first data record. On restart a newer lease can
write only after the last committed prefix. During processing the worker removes
input rows as their outputs become durable. Upload receipts and results expire
with the job. The original request key can be reused after its job has been
purged or explicitly deleted. The current suppression policy is loaded when a
worker claims or reclaims a job. Previously committed rows remain as observed.

### Callbacks

A terminal job produces `verification.job.terminal.v1` with the event ID,
creation time, job ID, state, counts, and error code. The dispatcher signs
`timestamp.event_id.` followed by the original UTF-8 body with HMAC-SHA256.
Read `X-Oikko-Event-Timestamp`, `X-Oikko-Event-Id`, and
`X-Oikko-Event-Signature`. Compare signatures with a constant-time function and
reject stale timestamps. The repository's `verify_signature` helper defaults
to a five-minute window. After verification, ensure the JSON `id` matches the
signed header. Track event IDs with a unique database constraint and commit the
receipt and its effects in the same transaction. Respond with `2xx` to the
first accepted event and to an already committed duplicate. Keep receipts at
least as long as the sender can retry.

Network failures, 408, 425, 429, and 5xx schedule retry with the same event ID.
The sender makes up to eight attempts, using exponential delays and a bounded
integer `Retry-After` from the receiver when supplied. Acknowledgments, permanent
rejections and exhausted attempts are stored with the job in the outbox.

### Evidence reuse

Concurrent jobs in the same worker process share a bounded, tenant-isolated
DNS record cache. TTL comes from DNS answers, including qualifying negative
answers. Timeouts and budget exhaustion are evaluated per call. Process restart
or tenant cache eviction yields a cold cache. Tenant policy, campaign decisions,
mailbox outcomes, and score results are evaluated separately from these cached
DNS answers. The synthetic SMTP route remains a separate fixture boundary.

### SDKs and benchmarks

The FastAPI server exposes the versioned contract at `/api/v1/openapi.json`.
Use `scripts/generate_sdks.sh` to generate a release candidate and
`sdk/smoke/run.sh` to build and test it as a consumer. The CI matrix covers Node,
Python, Go, Java, and .NET. Each test installs the generated package or loads the
generated Go module, checks a throttled response, then reads the typed quota
response. See the [SDK build instructions](../sdk/README.md).

Run `uv run --locked python scripts/accept_bulk.py` with `OIKKO_TEST_JOBS_DSN`
pointing to a disposable PostgreSQL database. It runs uploads, interruption and
recovery, cursor checks, and a callback retry and signature check with a
controlled transport. Set `OIKKO_BENCH_TOKEN` through the environment and run
`uv run --locked python scripts/bench_inspection.py --url <base-url> --count 1000 --concurrency 4`.
Add `--controlled-zone <your-test-zone>` to enable DNS on a zone you operate.
The script prints cold and warm percentiles, response status counts, and partial
evidence counts. Record region, infrastructure, and concurrency next to results.

## Local acceptance evidence

One Uvicorn process and a loopback DNS fixture handled 1,000 requests per case.
All 4,000 requests returned HTTP 200 with complete evidence for the requested
DNS scope. These measurements use synthetic domains and local networking.

| DNS path | Concurrency | p95 | p99 |
| --- | ---: | ---: | ---: |
| Cold domain | 4 | 55.93 ms | 63.93 ms |
| Warm domain | 4 | 54.50 ms | 57.73 ms |
| Cold domain | 8 | 58.33 ms | 67.61 ms |
| Warm domain | 8 | 63.41 ms | 76.99 ms |

The million-row fixture uploaded all chunks in 7.29 seconds. It stopped after
2,000 rows had been committed, resumed from the checkpoint, and counted
1,000,000 unique source positions with no gaps. The complete run took 93.24
seconds and included a failed callback attempt and a successful retry with the
same event ID. The interruption drill used synthetic CSV data and a controlled
callback transport on disposable local PostgreSQL. A separate integration test
expires a lease and verifies that the old worker cannot write another page.
The production HTTPS client also delivered a signed loopback callback after a
503 response, using the same event ID and a test certificate trusted by the
client. Node, Python, Go, Java, and .NET consumer smoke tests passed locally.

## Release gates

Local measurements qualify the implementation. To set a deployment SLO, record
the hosting region, CPU and instance shape, worker count, request mix, DNS
resolver, concurrency, and separate p95 and p99 targets. Use the same mix when
repeating the benchmark. Configure webhook URLs and secrets in the deployment
secret store and restrict worker egress to the approved destination set.

Billing settlement and credit replays depend on checklist #23. Official SDK
publication needs package namespaces, publishing identity, and a maintenance
owner. Keep those credentials in CI secret storage or use registry-supported
trusted publishing. Follow [HTTP Semantics](https://www.rfc-editor.org/rfc/rfc9110.html)
for `Retry-After` and [OpenAPI Generator's client matrix](https://openapi-generator.tech/docs/generators/)
for the supported generator targets.
