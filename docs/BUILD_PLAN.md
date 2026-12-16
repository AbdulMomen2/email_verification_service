# Build plan and progress

## Finder and verifier track (current, from 2026-12-16)

The product is now an email finder and an email verifier, modeled on Anymailfinder, ZeroBounce
and Instantly. The sections after this one record the earlier campaign track, which is now an
optional add-on.

| Phase | Status | Acceptance gate |
| --- | --- | --- |
| 0 — Reposition, campaign flag, import-direction test | Complete | Existing tests pass with the flag on; campaign routes absent with it off (`tests/test_product_boundaries.py`). |
| 1 — Benchmark harness | Complete (fixture) — `oikko-email benchmark`, 0 false-valid/false-invalid on `tests/fixtures/benchmark.csv` |
| 2 — Verdict model and steps trail | Complete — `verification/verdict.py`, 361 table cases |
| 3 — DNS telemetry, resolvers, provider fingerprint | Complete — `routing.py` subtypes/timing, `OIKKO_DNS_RESOLVERS`, `providers.py` |
| 4 — SMTP probe, pacing, probe identity health | Complete — `smtp_probe.py`, `pacing.py`, `identity.py`, `smtp_fixture.py`; DATA never sent |
| 5 — Verifier engine, cache, retries, bounce feedback | Complete — `engine.py`, `saas/verifier_store.py`, retry rounds in list jobs |
| 6 — Live benchmark (operator-approved) | Operator input needed | Zero false-invalid on the controlled set. |
| 7 — Dynamic ingest | Complete — `ingest/` (CSV/TSV/;/XLSX/JSON/paste, auto mapping) |
| 8 — Finder core | Complete — `finder/` (names, 35 patterns, learning, website evidence, company-name domain guess) |
| 9 — Pipeline jobs and API | Complete — `pipeline/`, `api/services.py` (/api/v1 and /api/app/svc); SDK regeneration still open |
| 10 — Dynamic frontend | Complete — Verify, Find, Lists & jobs (mapping, live SSE stages, evidence drawer), Probe health; headless Chrome walkthrough |
| 11 — MCP server | Complete — `mcp_server/` (stdio + Streamable HTTP at /mcp), see [MCP](MCP.md) |
| 12 — Live pilot (operator-approved) | Planned | Find rate and unknown rate by provider. |

# Campaign track (add-on)

The local CLI parts can progress while Stage 0 inputs are collected. Complete Stage 0 before wiring a live
verification adapter. Each part should leave the preceding demos runnable.

## Foundation

| Part | Status | Demo and acceptance |
| --- | --- | --- |
| F — Project setup | Complete | The installed CLI serves help and version. Two tests and Ruff checks passed. |

## Stage 0 — Verification feasibility
See the [Stage 0 scorecard and sample plan](STAGE_0.md).

| Part | Status | What we can run or inspect | Acceptance gate |
| --- | --- | --- | --- |
| 0A — Sample and scorecard | Loopback lab verified; real sample needed | Review a labeled sample, its provenance, and provider coverage. | Distinguish controlled known-good and known-bad cases from historical outcomes. Record excluded or missing provider groups. |
| 0B — Compare verification routes | Route and observations needed | Review a comparison on the same authorized sample across available routes. | Report false accepts, false rejects, unknowns, latency, and cost by provider. Confirm data handling and, for self-hosting, egress readiness. Record the selected route or UNKNOWN for each class. |

## Stage 1 — Working CSV CLI

| Part | Status | What we can run or inspect | Acceptance gate |
| --- | --- | --- | --- |
| 1A — Local address inspection | Complete | Run a local-only single-address command on a syntactically valid address and a malformed one. | Return structured syntax results and reason codes. Preserve the original and local-part case, normalize the domain, and leave mailbox evidence UNKNOWN. Tests cover display names, IDNA, and malformed input. |
| 1B — First CSV run | Complete | Run a synthetic CSV through the CLI and inspect a Full report. | Preserve columns and source rows, isolate malformed rows, and reuse local results for duplicates. Test header validation, BOM, and input limits. |
| 1C — Campaign decisions and downloads | Versioned profiles and scores verified | Generate Target, Review, Rejected, and Full files from the same CSV. Before live evidence, use fixture-backed tests to demonstrate TARGET and send unknown rows to REVIEW under the conservative profile. | Test hard-reject and suppression precedence, profile gates, scores, stable reason codes, duplicate handling, and spreadsheet-safe CSV. Use JSON to check lossless values. |
| 1D — DNS evidence | Basic routing implemented | Run the CLI against controlled DNS fixtures and inspect the routing diagnostics. | Distinguish NXDOMAIN, null MX, implicit MX, and temporary errors. Test cache expiry, public-destination validation, and one lookup per cached domain. |
| 1E — Verification adapter | Loopback adapter tested; live route needed | Run the same CSV with the chosen adapter against controlled cases. | Map acceptance, mailbox rejection, catch-all, policy refusal, timeout, and retryable outcomes to separate results. Test that local rejects skip remote work and that unavailable evidence stays UNKNOWN. |

## Stages 2 and 3 — Service and operator UI

See the [Stage 2 setup and API guide](STAGE_2.md).

| Part | Status | What we can run or inspect | Acceptance gate |
| --- | --- | --- | --- |
| 2A — Persist lists and jobs | PostgreSQL integration verified | Upload a synthetic CSV through the authenticated API and fetch its job status. | Migrations run on a fresh database. Validate uploads and verify tenant scoping for lists and jobs. |
| 2B — Worker and recovery | Local worker and lease recovery verified | Process the list, stop the worker mid-job, and restart it. | Recover expired leases, preserve completed rows, isolate failures, and enforce bounded retries. |
| 2C — Results and downloads | Tenant-scoped API verified | Fetch filtered results and download all four reports over the API. | Results match the CLI decisions. Test pagination, export authorization, and deletion. |
| 3A — Operator workflow | React and API connected | Upload a list in the browser and watch progress to completion. | Complete the flow using a synthetic list. Confirm clear loading, empty, and failure states. |
| 3B — Review and campaign profiles | Implemented; browser flow partially verified | Inspect row reasons, run a second profile, and download its Target List. | Confirm that the same evidence can produce different campaign decisions and that explanations match the applied profile. |

## Stages 4 and 5 — Calibration, hardening, and growth

| Part | Status | What we can run or inspect | Acceptance gate |
| --- | --- | --- | --- |
| 4A — Sending feedback | Planned | Import sample send, bounce, complaint, and unsubscribe events. | Re-import without double counting. Show hard-bounce rate and Target coverage with counts, and verify that suppression applies on the next run. |
| 4B — Operational readiness | Planned | Run retention, access, worker recovery, and provider-aware load drills. | Confirm deletion behavior, monitoring, and throughput by provider mix, cache rate, and UNKNOWN rate. Assess the under-2% Target hard-bounce objective on production outcomes. |
| 5 — External-customer features | Deferred | Pick one slice at a time, such as team permissions, webhooks, or billing. | Define the customer need, demo, and acceptance gate before implementing each slice. |

## How we track progress

Work on one code slice at a time. After each slice, run its demo and the
relevant tests, then run the baseline checks below. Update the row to
**Complete** once its acceptance gate passes. Record the demo command or
fixture, test result, and any limitation beside the completed row. Use
**Blocked** with the specific missing dependency when the gate cannot run.

```sh
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
```

## First real CSV input

Use the `Official Business Email` column from
`oikko_us_logistics_prospects - All Prospects.csv`. For this input, reports
should include email values, source row numbers, and derived verification or
decision fields. Exclude the other prospect columns. Use synthetic rows for
automated tests and keep the source CSV out of version control.

The initial local inventory found 114,661 populated rows and 111,568 distinct
values after trimming whitespace. Use the file to assess bulk parsing and
deduplication. Mailbox evidence still requires a separate controlled sample.

## Latest Stage 1 demo

```sh
uv run --locked oikko-email verify-file 'oikko_us_logistics_prospects - All Prospects.csv' --output local-data/stage1-logistics
```

Use a new output directory for each run. The offline profile sends syntax
failures to Rejected and unverified addresses to Review. The logistics run
produced 114,661 Full rows, 114,645 Review, 16 Rejected, and zero Targets.
The CSV outputs apply spreadsheet escaping and full.jsonl retains exact
email values. Other prospect columns are excluded.

Campaign profiles, broader suppression scopes, scoring, provider-aware DNS and cache
expiry, and live mailbox evidence are still pending. The optional DNS
mode queries routing records and keeps mailbox evidence unknown.

## Paid campaign release gates

- Supply a current, operator-approved suppression export and verify its behavior
  on both the single-address and bulk paths. The CLI accepts
  `--suppression PATH` with `scope,value` headers and exact EMAIL or DOMAIN scope.
  An absent file option means suppression screening was skipped.
- Finish controlled verifier evaluation for the provider classes represented
  in the launch list. Document the error and unknown rates, route choice,
  privacy terms, and cost before sending data to a vendor.
- Produce a pilot Target List with traceable mailbox evidence and tested
  campaign rules. Keep offline reports for inspection. Require opt-out handling
  and a reviewed campaign policy before a real send.
- Measure hard bounces and Target coverage on the pilot from sending-platform
  events. Record the sample size, observation window, and stop criteria before
  broadening spend.

## Dashboard report service

The React dashboard can browse local reports or use an authenticated FastAPI
endpoint for a completed report. The server uses an indexed read-only SQLite
snapshot and provides bounded pagination and streamed exports. This can be
deployed as a single-operator reporting service. The multi-tenant API,
persistent verification jobs, provider integration, and live progress gates
above are still open.

## Stage 1 hardening update

The verification workflow now consumes provider-independent mailbox evidence
when an adapter is injected. Unconfirmed acceptance, policy refusal, and
inconclusive evidence remain UNKNOWN. The fixture-backed TARGET path requires
address-level acceptance and a non-catch-all result. Target exports deduplicate
normalized addresses while the Full report retains source rows. DNS uses the
resolver's bounded TTL-aware cache, and the CLI exposes `check-domain`.

Use `oikko-email --log-level INFO verify-file ...` for aggregate counts and
elapsed time on stderr. The report API logs request IDs, status, and latency
without logging query strings or report rows. It caps active report requests
per worker with `OIKKO_REPORT_REQUEST_LIMIT` (default 16) and returns 503 with
Retry-After when full. The cap includes streamed exports. This is a concurrency
guard. Deployment load testing is still required to establish capacity.

A provider has not been selected or validated on the Stage 0 sample.
Production mailbox checks, catch-all detection, provider profiles, campaign
scoring, and MX IP validation before SMTP connections remain open.

## Evaluation checklist update

Items 3, 4, and 6 are implemented for known provider domains and aliases.
The CLI and API expose the classified domain, role, and suggested correction.
See [domain signals and dataset updates](DOMAIN_SIGNALS.md).
Item 16 is implemented for PostgreSQL job data through configurable automatic
expiry and cascading purge. Deployment backups and exported copies still
require operator-managed retention. See the [Stage 2 guide](STAGE_2.md).

## RFC and DNS verification update

Checklist #1 has controlled acceptance for the supported address grammar
and SMTPUTF8 negotiation. Checklist #2 has typed DNS routing evidence in
the CLI and opt-in API/job paths, with a controlled DNS wire test. Deployment
validation against the intended staging resolver and any claim of live SMTP
reachability remain separate. See the [acceptance guide](RFC_DNS_ACCEPTANCE.md).

## Risk intelligence, greylisting and scores

- #5 has versioned local intelligence and explainable domain flags. A vetted
  live trap feed and false-positive validation on a real sample remain open.
- #7 has durable, bounded retries and tenant-scoped cancellation and history.
  Loopback SMTP and PostgreSQL recovery were tested. An approved live adapter
  and provider-specific acceptance remain open.
- #8 has versioned sub-statuses, separate scores and an outcome evaluator.
  Synthetic fixtures establish the calculation and reporting behavior.
  A held-out operational dataset is still needed for production calibration.

See the [run and acceptance guide](RISK_AND_RETRY.md).

## MVP (Pilot Zero) — own logistics campaign

See the [PRD](PRD.md). Milestones run in order. M1 release-safety fixes block
any Target release; M0 operator inputs block vendor upload and sending.

| Milestone | Status |
| --- | --- |
| M0 — Operator inputs (sending domain, ESP/verifier terms, suppression seed) | Operator action needed |
| M1 — Release safety (single gate, decide fix, export-time suppression, public schema) | Complete — `campaigns/release.py` gate on job and pipeline exports; 503 when suppression is unreadable; `normalized_email` removed from CSV/API output; `tests/test_release_gate.py` and `test_target_export_rechecks_current_suppression`. 92 pytest (PostgreSQL enabled), 15 frontend, Ruff clean. Evidence-expiry check activates once M3 writes `mailbox_evidence_expires_at`. |
| M2 — DNS recheck and health qualifier | Complete in the workspace app — `jobs/dns_recheck.py` rechecks transient rows by domain (3 attempts, backoff with jitter, concurrency 4; stable negatives never re-queried) and re-decides recovered rows through the worker path. Runs above 5% transient DNS are `degraded` and block waves until rechecked or acknowledged. Subtype telemetry (R2.1) and `--resolver` (R2.4) remain open. |
| M3 — Vendor evidence import | Complete in the workspace app — Bouncer/ZeroBounce/generic mapping (`saas/vendors.py`), dated and expiring evidence, applied by the worker with provenance. |
| M4 — `logistics-outreach-v1` profile and candidates export | Complete — profile added; run page offers the “needs verification” file with a cost estimate. Multi-blocker display still open. |
| M5 — Release package with manifest | Complete in the workspace app — campaign waves with gate, dedup across waves, company columns and manifest. |
| M6 — ESP outcome import and wave report | Complete in the workspace app — idempotent event import, auto-suppression, exact 95% bound, stop rules block releases. |

### Workspace SaaS foundation (2026-12-01)

Signed-in accounts and workspaces with persistent PostgreSQL data (`saas/`,
`api/workspace_app.py`) and a rebuilt React + Tailwind front end with Feral UI
accents. Full CRUD for lists, contacts, suppression, evidence imports, runs,
campaigns and waves. Verified by `tests/test_workspace_app.py` (end-to-end on
PostgreSQL), `tests/test_workspace_rules.py`, frontend helper tests, and a
headless-Chrome pass over every page in light, dark and 390 px mobile layouts.
Still open: DNS subtype telemetry, team invites and roles, per-row
multi-blocker display, and the operator inputs listed under M0.

### Launch-safe handoff (release-v2, 2026-12-01)

One eligibility check (`campaigns/release.eligibility`) runs at preview, wave
preparation, approval, download and "mark sent". It requires the run's address to
still match the contact, the newest evidence row for that address to be live and
accepted, current suppression, usable routing, and the campaign's pinned profile
version. A wave that fails any later check becomes `STALE` and frees its recipients.

Wave lifecycle: `READY` (prepared) → `APPROVED` (CSV sha256 recorded) → download
(re-checked; bytes must match the hash) → ESP import preview compared →
`SENT` → outcomes imported → `RECONCILED`. Backend blockers
(`campaigns/release.release_blockers`): paused or completed campaign, setup not
approved (checklist incl. pause owner), unresolved earlier wave, degraded run,
stop rules, and wave caps (first ≤ 50, then ≤ 2× the last reconciled wave,
never > 1,000). Attempts count only recipients matched to ESP records; until then
the campaign shows "Awaiting outcomes". Every hold carries an owner and next
action (`campaigns/holds.py`). Wave 0 tools: source-row reconciliation CSV,
ESP preview diff, and a 50-row audit sample. Verified by
`tests/test_campaign_release.py`, `tests/test_dns_recheck.py` and
`tests/test_release_gate.py`.
