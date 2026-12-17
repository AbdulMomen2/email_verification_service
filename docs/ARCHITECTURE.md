# Architecture

Oikko is one deployable codebase with two independent services, an email verifier and an
email finder, plus an optional campaign add-on. Each service has its own API, CLI command
and MCP tools, and list jobs can run either service alone or the finder followed by the verifier.

| Package | Role | May import |
| --- | --- | --- |
| `verification/` | Verifier: syntax, domain signals, DNS, provider fingerprint, SMTP probe, verdict, engine | standard library and third-party only |
| `finder/` | Finder: names, domain resolution, pattern learning, candidates, find engine | `verification` interfaces |
| `ingest/` | Any-format input and column mapping | nothing in Oikko |
| `pipeline/` | List jobs: verify, find, or find then verify | all services |
| `campaigns/` | Optional add-on (`OIKKO_FEATURE_CAMPAIGNS`) | verification evidence |

`tests/test_product_boundaries.py` enforces this import direction.

## Campaign add-on (original design)

| Component | Inputs and outputs | Dependencies and failure handling |
| --- | --- | --- |
| CLI | Arguments and input paths to command results and exit status | Compose the workflow at the entry point. Keep I/O errors actionable and omit addresses from diagnostics. |
| Verification | Parsed addresses to typed syntax, routing, and mailbox evidence | Separate deterministic checks from DNS and verifier adapters. Bound remote work and report inconclusive evidence explicitly. Cache routing by domain and mailbox evidence by address and freshness. |
| Campaigns | Evidence, suppression matches, and profile to decision and reason codes | Use deterministic rules with no network or file access. Evaluate hard rejects, then profile gates, then score. Version the rules and preserve decision provenance. |
| Lists | CSV rows and decisions to Target, Review, Rejected, and Full exports | Preserve source rows and isolate row errors. Deduplicate expensive checks separately from output formatting. Test spreadsheet safety and design a lossless machine format. |

## Dependency direction

The CLI will coordinate lists, verification, and campaigns. Campaign rules may
read typed verification evidence. Verification never imports campaign policy.
Keep network and storage adapters outside the rules. Introduce the mailbox
verification interface when an adapter is wired in and use fixtures at that boundary.
Add a workflow module when the CLI and service share orchestration.

## Stages
See the [build plan](BUILD_PLAN.md) for implementation slices and acceptance gates.

1. Confirm a verification route by provider using a labeled feasibility set.
   Record error rates, unknown coverage, latency, cost, and data-handling terms.
2. Deliver the CLI with typed evidence, versioned rules, and four downloadable
   CSV outputs. Test parsing, routing and SMTP classification, campaign gates,
   and export behavior. Report deferred retries in the CLI.
3. Add an API and a PostgreSQL-backed worker when the CLI contract is stable.
   Require tenant-scoped reads and writes. Use recoverable leases and idempotent
   result writes. Reuse fresh evidence and re-evaluate current campaign policies.
4. Add the thin UI, outcome calibration, and provider-aware throughput tests as
   the service matures. Measure Target hard-bounce rate alongside Target coverage.

For live verification, separate probe and campaign infrastructure, restrict
egress, validate DNS destinations before connection, and honor provider limits.
Keep contact datasets outside the repository and use synthetic test fixtures.

## List jobs: one fair queue

`pipeline/prepare.py` reads an upload once and settles everything that needs no mail server:
repeated rows, blocked addresses, saved answers, bad syntax, dead domains. The rest become
`row_tasks`. `pipeline/queue.py` hands out small batches; the next one belongs to the
workspace served least so far (`tenant_turns`), and within a workspace to its smallest list.
`pipeline/runner.py` checks a batch and saves it in one transaction.

A leased row is due again when its lease ends, and a result counts only while its worker
still holds the lease. So workers can be added, stopped or killed at any time. A row whose
mail server is not due yet goes back to the queue; no worker waits for it.

## Credits

One credit per verified (`valid`) email, whether it was in the file or found. Everything
else is free, as is a repeated row and the same email again in the same workspace within 30
days. `saas/credit_store.py` holds the only copy of this rule; `billable` on a result says
whether that result cost a credit.

- A list row is charged in the transaction that saves its final result. Leased rows and open
  lookups count as held, so running work cannot overspend the balance.
- At zero a list is `paused`. `oikko-email credits add <account email> <amount>` adds credits
  and the list goes on by itself. There is no payment system.
- `[credits]` in `defaults.toml` sets the free credits, the repeat period, and the contact
  behind "Add credits" (the button is hidden until it is set).

The normal list job is `find_missing`: verify the emails that are there, find the missing
ones, and replace the invalid ones (`replaces` keeps the original). `verify` and `find`
remain for API users.

## Limits and sending addresses

`saas/pacing_store.py` grants every live mail session in one short locked transaction, so
the limits per company, per provider and per sending address hold across all workers and
machines. `verification/pacing.Pacer` is the in-memory version for the command line, the
proof runs and the sample server.

- Each address has a daily cap on recipients asked: 300 at first, +25% after a clean and
  busy day, halved when over 20% of sessions are refused (`[egress]` in `defaults.toml`).
- A company stays with the address that first contacted it. A refusal is never retried from
  another address.
- A reply naming a blocklist pauses that address for 24 hours and shows on the Health page.
- Queued work leaves one session and 10% of the cap free for single lookups.
- `oikko-email egress [show | resume <host> | cap <host> <n>]` is for the operator.

## Answers shared between workspaces

`saas/shared_answers.py` keeps a mail server's own yes or no under a keyed hash until the
normal cache period ends. It holds no address, company, workspace, list, bounce or reply
text. Only answers where the server's code agrees with the verdict are kept, so a bounce one
workspace reported never reaches another. Opt-outs and reported bounces erase the entry.
`[cache] share_answers = false` turns it off.

A company known to accept every address is not asked again until that fact expires; people
there go straight to scoring.

## Limits per workspace

`saas/limits_store.py` keeps one client from spoiling our addresses for the others
(`[abuse]` in `defaults.toml`):

- 50,000 leads a day and 20 unfinished lists. `oikko-email limits set <account>` changes them.
- A list is stopped for good when over half of the first 200 addresses a mail server was asked
  about do not exist, or, before any check, when over 5% of its people opted out. Rows settled
  without a mail server do not count. `oikko-email limits release <account>` overrules it.

## What the client sees

- `POST /imports/{id}/summary` counts an upload before anything is spent: duplicates, rows
  already checked by this workspace, blocked and unusable rows, the most it can cost, and
  when it would be done. It never says that another workspace asked about an address.
- `pipeline/estimate.py` measures how many rows a minute are answered. Workspaces take equal
  turns, so the work ahead of a list is the sum of `min(theirs, ours)`. With daily caps the
  estimate runs into the next days.
- `pipeline/advice.py` groups the statuses: safe, risky, don't send, unknown (`groups` on a
  list, `send` on a row, `oikko_send` in exports).
- `saas/webhook_store.py` sends `list.completed`, `list.paused` and `list.failed`, signed
  like the campaign webhooks, without addresses in them. It connects only to public hosts.
- `Idempotency-Key` on `POST /verify`, `/find` and `/list-jobs` makes a repeated request
  return the first answer for 24 hours.

## Learning

`saas/learning_store.py`, without any mailbox of our own:

- Every final answer is noted under a keyed hash. Clients upload the report of their sending
  tool (Usage page or `POST /outcomes`), and each result is matched to the answer given
  before the message went out. Mailbox bounces count against us; policy bounces do not.
- A report that names no deliveries marks bounces but gives no bounce rate.
- Scores for accept-all companies are estimates until a score group has 1,000 real sends from
  at least 3 workspaces; then the score is the share that was delivered.
- Each session counts what the provider did with a random address and with addresses published
  on company sites. If it suddenly accepts the first or rejects the second far more often than
  in the weeks before, its accepts become `unknown` until it behaves as usual.
- `oikko-email report` shows bounce rates with their margin, unknown and reused answers,
  refusals, and checks per earned credit.
