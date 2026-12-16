# PRD — Oikko Campaign Readiness MVP ("Pilot Zero": our own logistics outreach)

Status: plan approved 2026-12-01 · Owner: Oikko product/engineering · Progress is tracked in [BUILD_PLAN.md](BUILD_PLAN.md#mvp-pilot-zero--own-logistics-campaign).

---

## 1. Context — why this PRD exists

The November 30 readiness review gave a **no-go** for releasing campaigns. The latest full run (`dcfc159f`, 114,661 rows) produced **0 Target, 113,630 Review, 1,031 Excluded**. The reasons for that:

1. **No mailbox evidence anywhere.** The production worker only gets mailbox evidence on the loopback fixture (`jobs/worker.py` `mailbox()` returns `UNCHECKED`). `decide()` requires `MAILBOX_ACCEPTED` for Target, so 0 Targets is the correct result. Evidence is missing, not wrong.
2. **DNS degraded.** 48,406 rows (42.2%) came back as transient DNS failures. Nothing retries them, and the coarse error mapping (`verification/routing.py:73`) hides the cause.
3. **Two P0 safety defects:**
   - A completed Target still exports after the address is added to suppression, because `store.export()` reads persisted decisions only.
   - `decide(..., mailbox=ACCEPTED)` returns Target even when routing is `None`, blocked or timed out.
4. **Policy mismatch.** "Official Business Email" in logistics is mostly `info@`/`dispatch@` role inboxes and Gmail/Yahoo owner-operator addresses. `conservative-v7` holds about 54% of routed rows on profile gates even with perfect evidence.
5. **Target CSV can't be used as campaign input.** It is email-only, while the ESP needs Company Name, City and State for personalization. It also leaks the internal `normalized_email`.

**Decision taken in this PRD:** the MVP is Oikko's own outbound campaign to the US logistics prospect file ("Pilot Zero"), not the enterprise product. Mailbox evidence comes from **imported results from a commercial verifier** (Bouncer or ZeroBounce) that we run ourselves. Oikko stays a no-send, no-probe system: it decides, explains and releases. Our ESP sends.

## 2. Goal, success metrics, non-goals

**Goal:** turn `oikko_us_logistics_prospects - All Prospects.csv` into safe, deduplicated, evidence-backed Target lists. Release them in waves through our ESP, and feed outcomes back so each wave is safer than the last.

**MVP success metrics (Wave 1 and Wave 2):**

| Metric | Gate |
|---|---|
| Source reconciliation (full = target + review + rejected, by source row) | 100% |
| Suppressed / expired-evidence / synthetic / unrouted rows in any release | **0** (regression-tested) |
| Hard bounce on attempted unique Target recipients (mailbox-related 5.1.x) | < 2% observed. Report the n and the one-sided 95% upper bound; Wave 1 needs ≥150 attempts for the bound to mean anything |
| Spam complaint rate (ESP / Google Postmaster) | < 0.1% (stop at 0.3%) |
| Actionable Target coverage of unique verified candidates | Report it; no fixed target. Expect 40–70% from vendor "deliverable" |
| DNS transient share after recheck | < 5% of unique domains still unresolved, each one visible |
| Verification spend | Pay only for rows that could become Target (pre-filtered). Cap Wave 1 at about 1,000–2,000 checks (~$8–16 at Bouncer list price) |

**Non-goals for the MVP:** enterprise SSO/RBAC, billing ledger, SDK publication, SLAs, attestation, multi-tenant hosting, live SMTP probing from our own hosts, sending email from Oikko, and native CRM connectors. These stay in the enterprise track (§8).

## 3. User and workflow

There is one internal operator (us), who runs the work from the CLI on a local machine. The existing React UI stays a read-only viewer for the MVP.

```
CSV ─► verify-file --dns --profile logistics-outreach ─► recheck-dns (transient domains, backoff)
   ─► candidates.csv (unique, routed, unsuppressed, policy-eligible only)  ──► [operator uploads to verifier]
   ─► import-evidence --source bouncer results.csv  (typed, dated, expiring evidence)
   ─► release --wave 1 --limit N  (re-gates with current suppression + evidence freshness)
        → release/targets.csv (email + passthrough company columns) + manifest.json
   ─► [operator imports to ESP, sends with unsubscribe + footer]
   ─► import-outcomes esp-events.csv  → suppression additions + bounce/complaint report → next wave
```

## 4. Current state (keep / reuse)

These work and are reused unchanged:
- Parser and IDNA handling (`verification/address.py`)
- Domain signals: disposable, role, typo and relay (`verification/domain_signals.py`)
- Risk intelligence (`verification/risk.py`)
- Routing with TTL cache (`verification/routing.py`)
- Decision reducer (`campaigns/decision.py`) and the versioned profiles (`campaigns/profile.py`)
- Suppression CSV loader (`campaigns/suppression.py`)
- Streaming CSV/JSONL reports with spreadsheet-safe cells (`lists/report.py`)
- Feasibility scorecard and calibration (`feasibility.py`, `calibration.py`)
- PostgreSQL jobs, worker and UI (Stages 2–3)
- The baseline: 75 pytest passes, Ruff clean

## 5. Requirements by milestone

### M0 — Operator inputs (not engineering; blocks M3 and M5)
Tell the operator exactly what is needed and where to get it:
1. **Sending setup.** Use a separate sending subdomain or secondary domain, not the primary one. Set up SPF, DKIM and DMARC (p=none to start), one-click List-Unsubscribe, a physical postal address in the footer, and an honest subject line (CAN-SPAM). Warm the domain up: about 50/day rising to 500/day over 2–3 weeks. Sources: ESP dashboard and DNS host.
2. **ESP choice.** Confirm its acceptable-use policy (AUP) allows cold B2B to this list. Mailgun Validate's AUP excludes purchased lists; check the chosen ESP and verifier the same way. Record where the logistics list came from (provenance) in `local-data/PROVENANCE.md`.
3. **Verifier account.** Bouncer (recommended: $8/1k, no charge for Unknown or duplicates, plain CSV export) or ZeroBounce. Keep the API key out of chat and the repo. For the MVP, upload the CSV by hand in the vendor UI.
4. **Suppression seed.** Export any existing unsubscribes or do-not-contact entries as a `scope,value` CSV to `local-data/suppression/`.
5. **Policy decisions.** Defaults: allow generic and department roles, allow free-provider, and exclude system roles, catch-all and unknown (§5 M4).

### M1 — Release safety (P0 fixes; no release before this passes)
- **R1.1 One eligibility entry point.** Add `campaigns/release.py: gate(row_facts, evidence, suppression, profile, now) -> ReleaseDecision`. Every Target path calls it: CLI release, API export, job pipeline. It re-checks:
  - current suppression
  - routing ∈ {MX_PRESENT, IMPLICIT_MX}
  - evidence is fresh (`observed_at + ttl > now`), comes from a permitted source, and has a matching tenant
  - the row is not synthetic or fixture-provenance
  - the current profile version
- **R1.2 Fix `decide()`.** `MAILBOX_ACCEPTED` with routing not routable must return REVIEW with reason `ROUTING_REQUIRED_FOR_TARGET` (`campaigns/decision.py`, accepted branch).
- **R1.3 Export-time suppression in the service.** `JobStore.export()` and `api/jobs.py:426` call the gate with suppression loaded at export time. If suppression can't be read, return a typed 409/503 (fail closed), never a stale Target.
- **R1.4 Public schema.** Add `PUBLIC_FIELDS` without `normalized_email` for all customer-facing CSV and API output (`lists/report.py`, `api/job_exports.py`). Internal JSONL keeps it.
- **R1.5 Keep fact and decision apart.** A suppression or policy hold never rewrites `mailbox_status`. It adds `release_status` and `release_reasons`.
- **Tests:** the full matrix from verification.md §4:
  - DNS absent, blocked or timeout + accepted evidence → REVIEW
  - opt-out added after completion → excluded at export
  - suppression unreadable → export refused
  - expired evidence → REVIEW
  - fixture route → never released
  - cross-tenant evidence → ignored

### M2 — DNS recovery and honesty
- **R2.1 Error subtypes.** Persist the error subtype (`SERVFAIL`, `REFUSED`, `TIMEOUT`, `NO_NAMESERVERS`, `OTHER`), elapsed ms, attempt count and `checked_at` in `RoutingEvidence` (`verification/routing.py`).
- **R2.2 `recheck-dns` command.** It does a domain-level recheck of transient rows only:
  - deduplicated by domain, with bounded concurrency (default 4) and exponential backoff with jitter
  - at most 3 attempts, then the state is `RETRY_EXHAUSTED`
  - stable negatives are never rechecked
  - it rewrites routing facts and re-runs `decide()`
  - it reports recovered, still transient and exhausted counts by domain
- **R2.3 Health qualifier.** A run whose transient share exceeds the threshold (default 5%) is marked `DEGRADED` in the summary or manifest and is blocked from release until rechecked or acknowledged.
- **R2.4 Resolver.** Add an option for an explicit resolver, `--resolver 1.1.1.1,8.8.8.8`, so the system default isn't the hidden cause.

### M3 — Vendor evidence import (core of the MVP)
- **R3.1 Evidence model.** Add `verification/evidence.py`. Each `EvidenceRecord` holds:
  - normalized email (internal key)
  - `source` (`bouncer` | `zerobounce` | `esp_history`)
  - `source_file_sha256` and `observed_at`
  - `expires_at` (default observed + 30 days)
  - `mailbox` (a `MailboxEvidence` value)
  - vendor status and sub-status, kept as raw strings
  - flags: accept_all, disposable, role, free, toxic
- **R3.2 Mapping tables.** Mappings are versioned and unit-tested, with `mapping_version` recorded on every record.
  - Bouncer:
    - `deliverable` → ACCEPTED
    - `risky` + acceptAll → CATCH_ALL
    - `risky` other → INCONCLUSIVE
    - `undeliverable` + `rejected_email`/`invalid_email` → NOT_FOUND
    - `undeliverable` + `invalid_domain` → NOT_FOUND, with a routing note
    - `unknown`/`timeout`/`unavailable_smtp` → TEMPORARY_FAILURE
  - ZeroBounce:
    - `valid` → ACCEPTED
    - `invalid` + `mailbox_not_found` → NOT_FOUND
    - `catch-all` → CATCH_ALL
    - `unknown` → INCONCLUSIVE
    - `spamtrap`, `abuse`, `do_not_mail` → a strong risk signal (REJECT)
  - Unknown header or value → reject the file with a line-numbered error. Never default to ACCEPTED.
- **R3.3 Evidence store.** Use an append-only local store (SQLite at `local-data/evidence.sqlite3`). Choose the latest non-expired record per address. Re-importing the same file hash is a no-op. Older observations never override newer ones.
- **R3.4 `import-evidence` command.** Run `oikko-email import-evidence --source bouncer FILE [--observed-at ISO]`. It reports imported, duplicate, unmatched and rejected counts. Addresses are never logged.
- **R3.5 Workflow injection.** Add an `EvidenceLookup` that implements the existing `MailboxLookup` interface. `apply_routing()` only consults it for routable, unsuppressed rows, so local rejects stay cheap. This uses the hook that already exists in `workflow.py:76`.

### M4 — Campaign profile and paying only for useful checks
- **R4.1 New profile `logistics-outreach-v1`** in `campaigns/profile.py`. The rules:
  - roles: allow GENERIC and DEPARTMENT; exclude SYSTEM roles
  - free-provider: allowed
  - minimum fit: 60
  - catch-all and inconclusive stay REVIEW
  - existing profiles stay unchanged and pinned
- **R4.2 `candidates` command.** It writes `candidates.csv`: one row per unique normalized address that could become Target if the mailbox were confirmed. That means it routes, isn't suppressed, has no typo or relay hold, isn't disposable or a system role, and passes profile gates. It accepts `--limit` and `--seed` for a stratified sample by provider class (Google, Microsoft, other) for Wave 1. This is what gets uploaded to the verifier.
- **R4.3 Multiple blockers.** Show every applicable blocker, not just the first. Add `secondary_reasons` to the row, plus a free-provider warning next to the role warning in `frontend/src/row-readiness.js`.

### M5 — Release package
- **R5.1 `release` command.** Run `oikko-email release --report DIR --source-csv CSV --wave N --limit K`. It:
  - runs every row through `release.gate()` with the current suppression and evidence
  - deduplicates by normalized address, keeping the first source row
  - excludes addresses already released in earlier waves (tracked in `local-data/releases/ledger.jsonl`)
- **R5.2 Passthrough columns.** `targets.csv` has email, source_row, and these from the original CSV: Company Name, Company Category, Website, City, State. Cells are spreadsheet-safe, with no `normalized_email`.
- **R5.3 `manifest.json`.** It records:
  - wave and created_at
  - input file sha256 and row count
  - profile version, mapping version and suppression file hash
  - evidence sources and the oldest evidence date
  - counts by release reason
  - the output sha256

  The CSV and manifest are written atomically (temp file + rename).
- **R5.4 Hold summary.** Write `holds.csv`, grouped by blocker with counts and the next action: verify, recheck DNS, fix typo, or a policy hold. The operator then knows what to buy or fix next.

### M6 — Outcome feedback loop (needed before Wave 2)
- **R6.1 `import-outcomes` command.** It accepts a generic ESP event CSV (email, event, timestamp, smtp_code, enhanced_status, message_id). The mapping covers SendGrid, Mailgun and Brevo names. Its effects:
  - hard bounce 5.1.x → suppression EMAIL + `esp_history` NOT_FOUND evidence
  - complaint / unsubscribe → suppression EMAIL
  - soft bounce → no suppression
  - 5.7.x policy/reputation bounces → counted separately, no mailbox label
  - re-import is idempotent by (message_id, event, timestamp)
- **R6.2 Wave report.** `wave-report` shows attempted unique recipients, delivered, hard bounce (mailbox) and hard bounce (policy), the complaint and unsubscribe rate, and the one-sided 95% exact upper bound for hard bounces. It also lists results by vendor status and provider class. This reuses the binomial approach from `calibration.py`.
- **R6.3 Stop rules.** These are printed by `wave-report` and checked by `release` before the next wave:
  - hard bounce > 2% or complaints > 0.3% → block the next release
  - a vendor-status cohort bouncing > 3% → drop that cohort from the profile

### M7 — Service and UI parity (after Wave 1 succeeds; optional for the MVP)
- Wire `EvidenceLookup` and `release.gate()` into the PostgreSQL worker and API exports.
- Add an evidence upload endpoint and a release page with a manifest download.
- Add a durable DNS retry queue, replacing the in-process recheck.

## 6. Wave plan (how the MVP actually reaches inboxes)

| Wave | Size | Precondition | Purpose |
|---|---|---|---|
| 0 | 0 sends | M1–M5 done; seed suppression loaded; domain authenticated | Dry run: release and manifest; a human spot-checks 50 rows |
| 1 | ~1,000 verified candidates → ~500 sends over a week (warm-up pace) | Vendor import done; DNS transient < 5% | First real bounce and complaint measurement (n ≥ 150 attempts) |
| 2 | ~5,000 verified | Wave 1 gates passed; M6 outcome import done | Confirm the rate holds across provider classes |
| 3+ | Remaining ~100k unique, in 10–20k slices | Gates hold; spend approved (~$400–450 for the full verify) | Scale |

## 7. Risks and mitigations
- **List provenance or vendor AUP refuses cold lists.** Resolve in M0 before uploading. Choose a verifier whose terms permit B2B prospect verification.
- **Vendor "deliverable" ≠ inbox or consent.** Keep wording honest in reports; measure via M6.
- **Role inboxes (`info@`) get low engagement.** It's a policy choice, so track their outcomes separately by email_type.
- **Domain reputation damage.** Use a separate sending domain, warm-up, stop rules and complaint monitoring.
- **Stale evidence.** 30-day expiry is enforced at release, not at import.

## 8. After the MVP — enterprise track (from the readiness report)

Pilot Zero produces the evidence that the report says is missing. That evidence is real, labeled ESP outcomes, which can feed calibration. Pilot Zero also proves the release workflow. The order after that:
1. Package the evidence import, the release gate and the manifest as the "campaign approval and audit workflow".
2. Run discovery with 4–8 RevOps operators and recruit one design partner.
3. Pick up the enterprise items in the report's own order:
   - immutable result revisions or a correction feed
   - durable DNS retry queue plus telemetry
   - OIDC/SSO and scoped tokens
   - append-only actor audit
   - one CRM/ESP connector
   - staging load and restore drills
   - independent pentest
   - ledger and billing
   - SLA

## 9. Implementation map (files)

| Area | Files |
|---|---|
| Release gate (new) | `src/oikko_email/campaigns/release.py`; called from `cli.py`, `jobs/store.py:export`, `api/jobs.py:426`, `jobs/pipeline.py` |
| Decide fix | `src/oikko_email/campaigns/decision.py` (accepted branch) |
| Public schema | `src/oikko_email/lists/report.py` (`PUBLIC_FIELDS`), `api/job_exports.py` |
| DNS | `src/oikko_email/verification/routing.py` (subtype/timing), new `lists/recheck.py` |
| Evidence | new `verification/evidence.py`, `verification/vendor_mappings.py`; `workflow.py` injection |
| Profile | `campaigns/profile.py` (`logistics-outreach-v1`) |
| Release and outcomes | new `lists/release.py`, `lists/outcomes.py`; CLI subcommands in `cli.py` |
| UI note | `frontend/src/row-readiness.js` (free-provider secondary warning) |
| Tests | new `tests/test_release_gate.py`, `test_evidence_import.py`, `test_dns_recheck.py`, `test_outcomes.py`; synthetic fixtures under `tests/fixtures/` (vendor CSV samples with `example.org` addresses) |

Each milestone follows AGENTS.md: work by stage; preserve source rows; redact addresses in logs; keep rules free of I/O; run pytest + `ruff check` + `ruff format --check` before hand-off.

## 10. Verification
- **Unit and regression:**
  - `uv run --locked pytest`: the M1 matrix, the vendor mapping tables (every vendor status), evidence freshness and ordering, idempotent re-import, DNS recheck backoff with a fake resolver, and outcome mapping (5.1.1 vs 5.7.1)
  - `uv run --locked ruff check .` and `uv run --locked ruff format --check .`
  - `cd frontend && npm test`
- **End-to-end synthetic:**
  - Run a 200-row synthetic CSV through verify-file → candidates → import a synthetic Bouncer CSV → release → manifest
  - Add one released address to suppression, re-run release, and assert it is gone
  - Run import-outcomes with a synthetic bounce and assert it is suppressed in the next wave
- **Real dry run (Wave 0):**
  - Run on the logistics CSV with `--dns` → recheck-dns → candidates `--limit 1000`
  - Confirm reconciliation is 100%, the transient share is reported, and no vendor upload happens without operator action
- **Service:** the existing PostgreSQL tests plus a new test that an export after a suppression change excludes the row (P0-1).
