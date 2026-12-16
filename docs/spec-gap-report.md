# Spec gap report

Compares `docsa/EMAIL_FINDER_VERIFIER_SPEC.md` (v1.0, December 16, 2026) and its research document with the code, as spec §0.2 requires. Every numbered requirement is marked done, partial, missing, deferred, decided (a [DECISION] answered by the team) or operator (needs an outside input).

## Progress since the first report (Stage 1, December 16, 2026)

The tables below are the baseline as first measured. These items have since changed:

| ID | Now | Where |
|---|---|---|
| §14 one config file | ✅ | `src/oikko_email/defaults.toml` + `settings.py`; a server overrides with `OIKKO_CONFIG` |
| 5.12 taxonomy | ✅ | `verification/verdict.py` (`Status`, `SUB_STATUSES`); finder uses the same names |
| 2.1 / 2.2 contract | 🟡 | Results carry `request_id`, valued `reasons`, `provider_class`, `is_catch_all`, `mail_domain`, `candidates_tried`, `verified_at`, `from_cache`, `final`, `retry_after_seconds`, `billable`; finder accepts `company_domain`, `company_name`, `middle_name`, `alias`, `extra`. `evidence[]` arrives with Stage 3. |
| CHK-1 quoted local parts, lowercase matching | ✅ | `verification/address.py`, `engine._local` |
| CHK-2 typo → risky | ✅ | `verdict.py` (TRAP-3 output filtering still open) |
| CHK-4 role → risky/role_based | ✅ | `verdict.py` |
| SMTP-2 three recipients per session | ✅ | `smtp.max_rcpt_per_session` |
| SMTP-3 control address | ✅ | `smtp_probe.control_address` (14 random alphanumerics) |
| SMTP-4 session cap, tarpit flag | ✅ | `smtp_probe.SmtpProber` (`session_timeout_s`, `tarpit_threshold_ms`) |
| SMTP-6 attempt detail | 🟡 | Enhanced code, probe IP and latency recorded; `history` hook ready, table in Stage 2 |
| 5.3 reply table | ✅ | `mailbox.classify_rcpt`, one test per row in `tests/test_smtp_probe.py` |
| 5.5 Yahoo/AOL/Outlook.com → accept_all | ✅ | `verdict.decide_verdict` (`provider_accepts_all`) |
| PACE-1 per-domain bucket, overrides, backoff | ✅ | `verification/pacing.py` |
| PACE-4 per-provider caps and breaker | ✅ | `verification/pacing.py` |
| DOM-4 provider table in config | ✅ | `defaults.toml [[providers.mx]]`, `self_hosted` |
| DOM-7 domain intel | 🟡 | Catch-all with check time, greylists, tarpit, provider and gateway are cached; table in Stage 2 |
| CA-2 / CA-3 scorer and bands | ✅ | `verdict.catch_all_score`, `catch_all_band` (valid band off); delivered/employment inputs arrive with Stages 3–4 |
| CHK-5 / R9 suppression | 🟡 | Engine hook returns `do_not_mail/suppressed`; hashed table in Stage 2 |
| PROV-2 canaries | 🟡 | Engine honours untrusted providers; canary runner in Stage 2 |
| CACHE-2 pre-send check | 🟡 | `verify_many(max_age_days=…)`; API flag in Stage 2 |
| 5.14 TTLs | ✅ | `defaults.toml [cache_ttl_days]` (invalid 90 d, catch-all 14 d, unknown never) |
| R10 / API-7 billable flag | 🟡 | `billable` on every result; usage meter counts it; dedupe/idempotency in Stage 4 |
| NAME-10 single names in ingest | 🟡 | Column detection accepts a first name alone; parsing in Stage 3 |

## Stage 2 (December 16, 2026)

These rows replace the state shown in the other tables of this report.

| ID | Now | Where |
|---|---|---|
| R9 / CHK-5 / DATA-1 / LAW-5 suppression | ✅ | `saas/suppression_store.py`: shared salted hashes plus the workspace's own list; enforced in the verifier, finder, job rows, exports and campaign releases. Hard bounces are per workspace (`invalid`), so one customer's upload cannot block an address for everyone; platform-confirmed bounces follow with FB-2. |
| TRAP-5 | ✅ | Reason `spam_trap` on `POST /suppressions` |
| SMTP-6 / RETRY-2 attempt history | ✅ | `verification_attempts`, monthly partitions; `POST /verify/history` |
| 5.4 retry policy | ✅ | `verification/retry.py`, per-row schedule in `pipeline/runner.py` |
| RETRY-1 known greylisters | ✅ | `engine._Work.greylister` (first retry after 5 instead of 10 minutes) |
| PROV-2 canaries | ✅ code, operator input needed | `verification/canary.py`, `pipeline/maintenance.py`; addresses go in `OIKKO_CONFIG` |
| API-2 / PACE-5 time budget | 🟡 | `pipeline/lookups.py`, `GET /lookups/{id}`. The `result.finalised` webhook comes with API-6. |
| CACHE-2 pre-send check | ✅ | `pre_send` / `max_age_days` on `/verify` and `/list-jobs`, MCP and the web app |
| API-9 billing of re-checks | 🟡 | Re-checks inside the TTL and repeated retries are free; duplicates inside a job still count |

## Stage 3: finder (December 17, 2026)

These rows replace the finder table above.

| ID | Now | Where |
|---|---|---|
| NAME-1..13 | ✅ | `finder/names.py`, tables in `finder/name_data.py`; one test row per rule. Arabic, Hebrew and Indic scripts return `latin_name_required`: transliterating them drops vowels and would probe wrong addresses. Japanese kanji get Chinese readings and the highest penalty. |
| PAT-1..3 priors | ✅ | `finder/patterns.priors`; "other" is split by relative frequency, not evenly |
| INF-1..4 learning | ✅ | `finder/learn.py`, table `finder_observations` (one row per person, hashed) |
| INF-5 exceptions | ❌ | Numbered addresses (`john.smith2@`) are not recorded per domain |
| INF-6 drift | 🟡 | The overtaken pattern is halved; old results are not queued for re-verification |
| EVD-1 evidence | ✅ | `saas/evidence_store.py`: address, page, first and last seen; returned in `evidence[]`. Uploaded rows are never stored here. Opt-outs erase it. |
| EVD-2 sources | 🟡 | Company site with press and legal pages. No Common Crawl, customer delivery data or filings. |
| EVD-6 / TRAP-2 hidden addresses | ✅ | `finder/visible_text.py` (inline styles and common classes; external CSS is not evaluated) |
| DOM-2 redirect domain | ✅ | `Finder._moved` |
| RANK-1 top candidates | 🟡 | 3 when the domain has known addresses, 5 when it has none (`ranking.top_k_new_domain`); see the benchmark |
| PER-1, 2, 4 | ✅ | `finder/engine.namesakes`, `_frontline`; titles in `defaults.toml` |
| PER-3 employment | 🟡 | A sighting on the company site within 90 days counts. Nothing can reconfirm it otherwise, so accept-all results carry `employment_unconfirmed`. |

Benchmark, `oikko-email benchmark --finder tests/fixtures/finder_people.csv` (54 invented
people, simulated servers; it guards against regressions and does not predict live results):
29 of 52 found with 244 probes before, 47 of 52 with 150 after, no wrong person in either.

## Web app (December 17, 2026)

| ID | Now | Where |
|---|---|---|
| SEC-2 audit log | ✅ | `saas/audit_store.py`, `GET /activity`: sign-in, password, lists, exports, deletions, blocks, bounces. Never stores an address. Stdio and `/mcp` tool calls are not recorded yet. |
| Mail health history | ✅ | `saas/health_store.py`, `GET`/`POST /probe/runs`: hourly and on demand, kept 90 days |
| Results API | ✅ | `saas/result_filter.py`: one set of filters and sorts for list rows and lookups; export, block and delete take a filter as well as ids |

## Decisions recorded (December 16, 2026)

| Spec item | Decision |
|---|---|
| 5.12 status names | Adopt the spec taxonomy (`accept_all`, `do_not_mail`, finder `not_found` with sub-statuses) |
| CA-3 catch-all bands | 60–84 → `accept_all`, below 60 → `risky`; the 85+ → `valid` band is configured but off until calibrated (CAL-6) |
| INFRA-1 hosting | The existing OVH cloud server |
| DOM-6 personal domains | The finder never returns them; the verifier still checks a supplied address |
| API-8 | `accept_all` with 85+ is not billable |
| CA-5 | Own catch-all scorer, no vendor |
| EVD-5 | No contributory data |
| DATA-2 | Person and email records expire 18 months after first storage; the clock never resets |
| LAW-4 | Public privacy notice plus a data-subject request intake |
| LAW-9, SEC-4 | Build now with region as config; local legal review before any paid launch |
| Scope of this round | Every free engineering item; paid items (finder waterfall, paid blocklist feed, second-opinion verifier) and enterprise SSO/residency are deferred |

Legend: ✅ done · 🟡 partial · ❌ missing · ⏸ deferred. Paths are under `src/oikko_email/`.

### Hard rules
| ID | State | Where / gap |
|---|---|---|
| R1 no DATA | ✅ | `verification/smtp_probe.py` (no DATA); fixture counts `data_attempts`, which the tests assert is 0 |
| R2 4xx/timeout/policy ≠ invalid | ✅ | `mailbox.classify_rcpt`, `verdict.decide_verdict`. Add one test per 5.3 row. |
| R3 no IP rotation | ✅ | No proxy code; `pacing.py` breaker |
| R4 no real probes in tests | ✅ | `smtp_fixture.py` loopback |
| R5 no sign-in/directory checks | ✅ | none exist |
| R6 no restricted sources | ✅ | `finder/web_evidence.py`: company site only, robots.txt |
| R7 refuse list-washing | ❌ | No upload heuristics |
| R8 source lineage | ❌ | No evidence/person tables; the finder keeps only `source` |
| R9 suppressed never returned | ❌ | Suppression exists only in the campaign layer (`campaigns/suppression.py`, plaintext CSV) |
| R10 never bill unknown | 🟡 | `UsageMeter` counts every verification, unknown included; there is no `billable` flag |

### API (§2)
| ID | State | Where / gap |
|---|---|---|
| 2.1 finder contract | 🟡 | `api/services.py /find` → `FindResult`. Missing: `request_id, sub_status, reasons[], provider_class, is_catch_all, mail_domain, candidates_tried, evidence[], verified_at, from_cache, final, retry_after_seconds, billable`. Request lacks `company_domain/company_name/middle_name/extra/idempotency_key`. |
| 2.2 verifier contract | 🟡 | `/verify` → `VerifierResult`. Missing `request_id, final, billable, provider_class` naming and the idempotency key. |
| 2.3 bulk jobs | 🟡 | `/imports` + `/list-jobs` (`pipeline/store.py`). Missing: dedupe on upload, `awaiting_confirmation` + estimate + `/start`, cursor results with `final`. Cancel+delete, export and percent are done. |
| API-1 cache first | ✅ | `verification/engine.py` cache step |
| API-2 8 s budget + async finish | ❌ | Sync calls probe inline with no deadline |
| API-3 idempotency | 🟡 | Only the legacy bulk upload (`api/bulk.py`). Not on the services routes. |
| API-4/5 signed webhooks, retries | 🟡 | `jobs/webhooks.py` (HMAC+timestamp) serves only legacy jobs |
| API-6 events | ❌ | No `job.*`/`result.finalised`/`result.changed` for list jobs |
| API-7/9 billing rules | 🟡 | Metering only; no billable flag; no dedupe/TTL rule |
| API-8 | decided | `accept_all` is not billable |

### Finder (§4)
| ID | State | Where / gap |
|---|---|---|
| NAME-1 titles/suffixes | 🟡 | `finder/names.py`. Missing Eng/Engr; `md` is wrongly in SUFFIXES. |
| NAME-2 apostrophes | ✅ | `_token` |
| NAME-3 diacritics both forms | ✅ | `_variants` (German + simplified) |
| NAME-4 hyphenated | ✅ | `_variants` |
| NAME-5 two surnames | ❌ | "María García López" → middle=garcia, last=lopez |
| NAME-6 particles | 🟡 | Missing el/al- prefixes, binti/bint/ibn/abu/dos/du/ter/ten |
| NAME-7 CJK order | ❌ | |
| NAME-8 Md./Muhammad prefix, alias | ❌ | "Md. Rahim Uddin" → first=md |
| NAME-9 Arabic spellings | ❌ | |
| NAME-10 single names | ❌ | Returns `person_required` |
| NAME-11 nicknames both ways | 🟡 | Formal→nick only |
| NAME-12 non-Latin transliteration | ❌ | `ascii_fold` drops non-Latin letters |
| NAME-13 normalisation penalty | 🟡 | Multipliers per variant kind, not a 0–0.3 penalty |
| DOM-1 normalise | ✅ | `finder/domain.host_of` |
| DOM-2 redirect target as mail domain | ❌ | The crawler follows redirects but never offers the target domain |
| DOM-3 MX/A fallback/null MX | ✅ | `verification/routing.py` |
| DOM-4 provider classes | 🟡 | `verification/providers.py`. Missing `mimecast-offshore`, `self_hosted` naming, `gateway_type`, config-driven table. |
| DOM-5 company→domains table | ❌ | Guesses only (`company_domain_guesses`) |
| DOM-6 personal domains | ✅ | `free_provider_domain` (rename to `personal_domain`) |
| DOM-7 domain intel cache | 🟡 | `verifier_domains` stores only `catch_all` |
| PAT-1 patterns | 🟡 | 35 patterns in `finder/patterns.py`; missing `firstmiddlelast` |
| PAT-2 size-band priors | ❌ | One global prior; no company-size input |
| PAT-3 industry/country multipliers | ❌ | |
| INF-1 pattern matching | ✅ | `learn.pair_patterns` |
| INF-2 recency + source weights | ❌ | |
| INF-3 distribution | 🟡 | Additive weights, not a probability distribution |
| INF-4 min 3 + blend k=3 | ❌ | |
| INF-5 exceptions | ❌ | |
| INF-6 pattern drift | ❌ | |
| EVD-1 evidence table | ❌ | |
| EVD-2 sources | 🟡 | Company site + uploaded list. Missing press/legal pages and the Common Crawl seed. Git/PGP are low-yield and deferred. |
| EVD-3 no WHOIS | ✅ | |
| EVD-4 no forbidden platforms | ✅ | |
| EVD-5 | decided | No contributory data |
| EVD-6 drop hidden-markup emails | ❌ | `_extract` reads all stripped text, including comments/scripts/hidden elements |
| RANK formula | 🟡 | Prior×variant multiplier; `published` = 10. Not 0.6/0.4/penalty. |
| RANK-1 top 3 | 🟡 | `max_checks=8` |
| RANK-2 catch-all: top only | ✅ | `Finder._unprovable` |
| RANK-3 refit | ❌ | Needs labels (learning loop) |
| PER-1 extra data tie-breakers | ❌ | No `extra` input |
| PER-2 ambiguous person | ❌ | |
| PER-3 employment freshness | ❌ | |
| PER-4 frontline roles | ❌ | |
| WF-1..5 waterfall | ⏸ | Paid; deferred |

### Verifier (§5)
| ID | State | Where / gap |
|---|---|---|
| CHK-1 syntax | 🟡 | `verification/address.py` allows quoted local parts (spec: reject) |
| CHK-2 typo | 🟡 | Returns `invalid`; spec says `risky/possible_typo` |
| CHK-3 disposable | ✅ | `domain_signals.py` |
| CHK-4 role | 🟡 | Returns `valid/role_based`; spec taxonomy says `risky/role_based` |
| CHK-5 suppression | ❌ | Not on the verifier/finder path |
| SMTP-1 MX order + fallback | ✅ | `SmtpProber.probe_domain` |
| SMTP-2 sequence | 🟡 | Up to 10 RCPT per connection (spec: 3) |
| SMTP-3 random local part | 🟡 | `oikko-`+18 chars; make it 14 plain alnum |
| SMTP-4 timeouts/tarpit | 🟡 | Connect 10/cmd 30. No 120 s session cap, no tarpit flag. |
| SMTP-5 same IP/sender | ✅ | Single identity |
| SMTP-6 attempt detail stored | 🟡 | Latest result JSON only. No enhanced code field, probe IP or history. |
| 5.3 reply table | 🟡 | `classify_rcpt`. Missing sub-statuses `mailbox_disabled` (5.2.1 now → not_found), `infra_error` (5.7.25), `cannot_verify` (252), `blocked` (421 4.7.0), `mailbox_full` for 452/552 without an enhanced code. |
| 5.4 retry policy | 🟡 | `pipeline/runner.py` RETRY_DELAYS (300, 900). No 24 h greylist window, mailbox-full 24 h retry, timeout cool-off, or "no retry on policy". |
| RETRY-1 remember greylisting domains | ❌ | |
| RETRY-2 attempt history | ❌ | |
| 5.5 provider rules | 🟡 | M365/Google/gateways via control RCPT ✅. Yahoo/AOL/Outlook give `unknown`; spec says `accept_all` unless other evidence. |
| PROV-1 random test everywhere | ✅ | |
| PROV-2 canaries | ❌ | |
| PACE-1 per-domain bucket 1/60 s, overrides | 🟡 | `pacing.py`: per-MX 2 s spacing |
| PACE-2 queue by domain | 🟡 | `verify_many` groups by domain; list retries are per job |
| PACE-3 group candidates | ✅ | |
| PACE-4 per-IP/provider limits | 🟡 | Global + per-MX only |
| PACE-5 async + budget | ❌ | See API-2 |
| TRAP-1 named person only | ✅ | Finder needs a name |
| TRAP-2 | ❌ | = EVD-6 |
| TRAP-3 drop typo domains from output | ❌ | |
| TRAP-4 re-verify old | 🟡 | TTL only |
| TRAP-5 trap hit → suppression | ❌ | |
| TRAP-6 no pristine-trap claim | ✅ | Docs/UI make no such claim |
| CA-1 detection | ✅ | Control RCPT |
| CA-2 scoring formula | 🟡 | `verdict.catch_all_confidence` uses different weights; no delivered/employment terms |
| CA-3 bands | ❌ | |
| CA-4 reply strong / silent 0.3 | ❌ | |
| CA-5 | decided | Own scorer |
| CA-6 2–5% guidance in UI | ❌ | |
| EXP-1 reasons with values | 🟡 | Uppercase codes without values |
| 5.12 taxonomy | 🟡 | `catch_all` not `accept_all`; no `do_not_mail`; finder statuses differ |
| CAL-1..5 calibration | ❌ | `calibration.py` evaluates campaign scores only |
| CAL-6 raw scores documented | 🟡 | Needs a docs statement |
| 5.14 TTLs | 🟡 | invalid 30 d (spec 90), catch-all 7 d (spec 14), MX not persisted |
| CACHE-1 bounce invalidates | ✅ | `PostgresVerifierCache.add_bounces` |
| CACHE-2 pre-send recheck | ❌ | |
| CACHE-3 background re-verify | ❌ | |
| FB-1 ingest events | 🟡 | `/bounces` only; `saas/outcomes.py` classifies campaign events |
| FB-2 effects table | 🟡 | Hard bounce only |
| FB-3 auto-reply classifier | ❌ | |
| FB-4 feedback → caches + webhooks | 🟡 | Cache only |

### Data, learning, ops, security, law, tests
| ID | State | Where / gap |
|---|---|---|
| §6 tables | 🟡 | Exist: `verifier_results`, `verifier_domains`, `finder_domain_patterns`, `verifier_bounces`, `list_jobs`. Missing: `company_domain`, `domain_exception`, `person`, `email_candidate`, `email_evidence`, `verification` (append-only, monthly partitions), `delivery_feedback`, `suppression` (hashed). |
| DATA-1 salted hash suppression | ❌ | |
| DATA-2 fixed expiry | ❌ | |
| DATA-3 job data deletion | 🟡 | `list_imports.expires_at` exists; confirm a 30 d default and a sweeper |
| LRN-1 nightly pattern recompute | ❌ | |
| LRN-2 monthly refit | ❌ | |
| LRN-3 shadow mode | ❌ | |
| §8 metrics/alerts | 🟡 | DNSBL on Probe health. No policy-reply share, canary drift, unknown rate per provider, backlog age, bounce-on-valid or calibration drift. |
| INFRA-1 | decided | OVH |
| INFRA-2 | operator | IPs |
| INFRA-3 PTR/HELO check | ✅ | `verification/identity.py` |
| INFRA-4 SPF/DKIM/DMARC check | ❌ | |
| INFRA-5 identifiable | 🟡 | Bot UA page; operator publishes the page |
| INFRA-6 stop on block | ✅ | Breaker; never evade |
| INFRA-7 blocklists | 🟡 | ZEN/Barracuda/SpamCop. No DBL check of the probe domain; paid feed ⏸. |
| INFRA-8 | n/a | Note in docs |
| INFRA-9 resolver | 🟡 | `OIKKO_DNS_RESOLVERS` configurable |
| §14 one config file | ❌ | Constants are spread across modules |
| SEC-1 API keys | ✅ | `saas/auth.py` |
| SEC-2 audit log | 🟡 | `security/evidence.py` covers release evidence, not lookups/exports/deletions |
| SEC-3 RBAC/SSO | ⏸ | Workspace roles exist; SSO is enterprise |
| SEC-4 regions | decided | Config value |
| ABUSE-1 caps | 🟡 | Rate-limit middleware; no daily volume cap |
| ABUSE-2 | ❌ | = R7 |
| ABUSE-3 | ⏸ | |
| LAW-1 lineage export | ❌ | |
| LAW-2 data-subject requests | ❌ | |
| LAW-3 | ❌ | = DATA-2 |
| LAW-4 | decided | Notice + DSR |
| LAW-5 global suppression | ❌ | |
| LAW-6/7/10 | operator | Documents/contracts |
| LAW-8 deletion-list import | ❌ | |
| LAW-9 | operator | Legal review |
| 12.1 unit tests | 🟡 | Many exist; missing the new-rule cases |
| 12.2 mock SMTP | 🟡 | Has 5.1.1, 5.4.1, accept-all, greylist, full, 5.7.1, delay. Missing: 252, dropped connection, STARTTLS-required, greylist-then-accept, 5.7.25, accept-then-DATA-reject (documented limit). |
| 12.3 labelled set | 🟡 | `benchmark.py`. Missing strata, verdict rate beside error, hold-out flag. |
| 12.4 vendor benchmark | ⏸ | Operator-run |
| §9 stack | ✅ | Mapped: Python workers, PostgreSQL queue/leases (SKIP LOCKED) instead of RabbitMQ/Redis, as §0.3 allows |

