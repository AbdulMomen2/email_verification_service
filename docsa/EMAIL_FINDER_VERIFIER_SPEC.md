# Email finder and verifier: build specification

Version 1.0, December 16, 2026. Derived from the research doc "Building an enterprise-grade email finder and verifier" (Markdown copy: `email-finder-verifier-research.md`, which holds every source link). This file is the engineering contract; the research doc is the background and evidence.

---

## 0. Instructions for the coding agent

The project is already under way. Before writing code:

1. Read this whole file, then inspect the existing codebase.
2. Produce a gap report: for every numbered requirement below (IDs like `DOM-3`), mark it **done**, **partial** or **missing**, with the file or module that implements it. Put the report in `docs/spec-gap-report.md` and show it to the team before large changes.
3. Keep the existing language, framework and structure. The stack in section 9 is a recommendation, not an order; map its roles onto what already exists.
4. Do not rewrite working code to match wording here. Change behaviour only where it breaks a requirement.
5. Items marked **[DECISION]** need a human answer. Ask; do not guess.
6. Put every tunable number in one config file (section 14 lists defaults).

### 0.1 Hard rules (never break these)

- **R1** Never send the SMTP `DATA` command during verification. Probes end at `RCPT TO`, then `RSET`/`QUIT`.
- **R2** Never classify a 4xx reply, a timeout or a policy block (4.7.x / 5.7.x) as `invalid`. Those are `unknown`.
- **R3** Never rotate through residential, anonymous or throwaway proxies or IPs to get around a block. Use a small pool of identified static IPs with matching PTR records.
- **R4** Never probe real mail servers from tests or CI. Use a local mock SMTP server (section 12.2).
- **R5** Never check account existence through a provider's sign-in, password-reset or directory endpoints. Legal advice first if this is ever proposed.
- **R6** Never collect contact data that people limited to their connections or that a platform's terms forbid scraping.
- **R7** Never offer list-washing or spam-trap removal as a product feature, and refuse bulk uploads that look like it (section 10.4).
- **R8** Every stored email and name carries source lineage (where and when seen). No lineage, no storage.
- **R9** A suppressed address (opt-out, complaint, hard bounce) is never returned, re-collected or exported.
- **R10** Never bill for `unknown`.

---

## 1. Product definition

**Input:** a person's name, a company domain (or company name/website) and optional extra data points (title, location, profile URL, phone, country, company size).

**Output:** zero or one email address for that person with a status, a confidence score (0-100), machine-readable reasons, evidence sources and a verified-at timestamp. Plus a standalone verifier that takes any email address and returns the same verdict shape.

**What "good" means** (targets, see section 13):

- Precision: 97%+ of returned `valid` addresses deliver; hard-bounce rate on `valid` under 2%.
- Coverage: 70%+ in the first release, 80-90% on senior B2B contacts at maturity.
- Honest unknowns: anything the system cannot confirm is returned as `accept_all`, `risky` or `unknown` with a score, never dressed up as `valid`.

**What it can never promise** (section 15): every person found, or every address confirmed. Do not write UI or API copy that claims 100% or "guaranteed".

---

## 2. API contract

### 2.1 Finder request and response

```json
// POST /v1/find
{
  "first_name": "Md. Rahim",
  "last_name": "Uddin",
  "middle_name": null,
  "full_name": null,
  "company_domain": "acme.com",
  "company_name": "Acme Ltd",
  "extra": { "title": "Head of Sales", "country": "BD", "linkedin_url": null, "company_size": "51-200" },
  "idempotency_key": "client-generated-uuid"
}
```

```json
{
  "request_id": "req_...",
  "email": "rahim.uddin@acme.com",
  "status": "valid",                  // see 5.12
  "sub_status": "smtp_accepted",
  "confidence": 96,                    // calibrated, see 5.13
  "reasons": ["domain_pattern_match:first.last:0.81", "smtp_250", "random_address_rejected"],
  "provider_class": "microsoft365",
  "is_catch_all": false,
  "mail_domain": "acme.com",
  "candidates_tried": 1,
  "evidence": [{ "source_type": "company_site", "url": "https://acme.com/team", "seen_at": "2026-11-02" }],
  "verified_at": "2026-12-16T10:41:00Z",
  "from_cache": false,
  "final": true,                       // false while retries are pending
  "retry_after_seconds": null,
  "billable": true
}
```

`email` is `null` with `status: "not_found"` and a reason such as `no_mail_host`, `all_candidates_rejected`, `no_work_email_likely`, `ambiguous_person`.

### 2.2 Verifier request and response

`POST /v1/verify` with `{ "email": "...", "idempotency_key": "..." }`. Same response shape minus the finder fields.

### 2.3 Bulk jobs

| Endpoint | Behaviour |
| --- | --- |
| `POST /v1/jobs` | Upload a CSV/JSON list or a file URL, type `find` or `verify`. Normalise and deduplicate on upload. Respond with `job_id`, row count after dedupe, unique domains and an estimated cost, in state `awaiting_confirmation` unless `auto_start=true`. |
| `POST /v1/jobs/{id}/start` | Starts billing and processing. |
| `GET /v1/jobs/{id}` | `state` (`awaiting_confirmation`, `queued`, `running`, `completed`, `failed`, `cancelled`), `percent_complete`, running counts per status. |
| `GET /v1/jobs/{id}/results?cursor=` | Paged rows, available while the job runs. Each row has `final: true/false`. |
| `GET /v1/jobs/{id}/download` | CSV/JSON export when complete. |
| `DELETE /v1/jobs/{id}` | Cancel, and delete uploaded data. |

### 2.4 Real-time behaviour

- **API-1** Answer from cache immediately if a fresh verdict exists (TTLs in 5.14).
- **API-2** Otherwise probe within a time budget (default 8 s). If greylisting or a slow server blocks a final answer, return `status: unknown`, `final: false`, `retry_after_seconds` and a `request_id`; finish asynchronously and fire the webhook.
- **API-3** Idempotency keys on every write; a retried request is never billed twice.

### 2.5 Webhooks

- **API-4** Signed payloads (HMAC-SHA256 over the body with a per-customer secret, timestamp header, 5-minute replay window).
- **API-5** Retries with exponential backoff for 24 hours.
- **API-6** Events: `job.completed`, `job.failed`, `result.finalised` (a pending row got its final verdict), `result.changed` (a stored verdict changed because of bounce feedback or re-verification).

### 2.6 Billing rules

- **API-7** Bill only `valid` results (finder) and definite verdicts (verifier). Never bill `unknown` (R10).
- **API-8** [DECISION] Whether `accept_all` with confidence 85+ is billable. Recommended: billable only if the team publishes its measured bounce rate for that band.
- **API-9** Do not bill duplicates inside a job or re-checks within the cache TTL.

---

## 3. Pipeline

```
intake -> normalise -> domain intelligence (cached) -> candidate generation & ranking
   -> cheap checks -> catch-all test (once per domain) -> SMTP probe in rank order
   -> [catch-all or dishonest gateway] -> evidence scoring
   -> decision & calibration -> output -> feedback loop (bounces, replies, auto-replies)
```

| Stage | Module | Section |
| --- | --- | --- |
| 1 | Intake and name normalisation | 4.1 |
| 2 | Domain resolution and intelligence | 4.2 |
| 3 | Pattern generation, inference and ranking | 4.3-4.6 |
| 4 | Person matching and employment freshness | 4.7 |
| 5 | Cheap checks | 5.1 |
| 6 | SMTP verification with provider rules | 5.2-5.8 |
| 7 | Catch-all resolution | 5.9 |
| 8 | Decision, status, calibration | 5.12-5.13 |
| 9 | Feedback ingestion | 5.15 |

---

## 4. Finder modules

### 4.1 Name normalisation

- **NAME-1** Strip titles and suffixes: Dr, Mr, Mrs, Ms, Prof, Eng, Jr, Sr, II, III, PhD, MBA and similar.
- **NAME-2** Lowercase; remove apostrophes and spaces inside a name part (O'Brien → obrien).
- **NAME-3** Diacritics: produce both transliterated (ü → ue, ö → oe, ä → ae, ß → ss) and simplified (ü → u) forms.
- **NAME-4** Hyphenated names: keep hyphen, joined, and first-part-only variants (jean-pierre, jeanpierre, jean).
- **NAME-5** Two surnames (Spanish/Portuguese): paternal only, both hyphenated, both joined.
- **NAME-6** Particles (van, von, de, da, del, al-, el-, bin, binti): variants with and without.
- **NAME-7** Name order: for Chinese, Japanese and Korean names try both orders; also `last.first` and `lastf`.
- **NAME-8** Bengali Muslim names: treat Muhammad/Mohammad/Md./Md/Mohd as a prefix. Generate candidates with and without it, and when it fills the first-name field, use the next name as the first name ("Md. Rahim Uddin" → rahim, uddin). The person may also use an informal call name; accept an alias field.
- **NAME-9** Arabic-origin spellings: generate common variants (Mohammed, Muhammad, Mohamed, Mohammad; Abdul/Abd/Abdel).
- **NAME-10** Single names (one name only): use it as `first@` and as the full local part; never invent a surname.
- **NAME-11** Nicknames both ways via a table (Bob↔Robert, Bill↔William, Liz↔Elizabeth...), scored as weaker variants.
- **NAME-12** Non-Latin scripts: transliterate with a standard scheme (ICU `Any-Latin; Latin-ASCII`), keep the native-script name for matching.
- **NAME-13** Every variant carries a `normalisation_penalty` used in ranking (4.6).

### 4.2 Domain resolution and intelligence

- **DOM-1** Normalise input domain: lowercase, strip scheme, `www.`, path and port; convert IDNs to punycode.
- **DOM-2** Follow HTTP redirects from the website (max 5 hops); record the final registrable domain as a candidate mail domain.
- **DOM-3** Resolve MX for the input and the redirect target. Sort by priority. No MX → fall back to A/AAAA (RFC 5321). A null MX (`MX 0 .`, RFC 7505) → `invalid` / `no_mail_host`. No MX and no A → `no_mail_host`.
- **DOM-4** Classify provider from MX hosts:

| Provider class | MX host pattern (case-insensitive) |
| --- | --- |
| `microsoft365` | `*.mail.protection.outlook.com` |
| `google` | `aspmx.l.google.com`, `*.aspmx.l.google.com`, `*.googlemail.com`, `smtp.google.com` |
| `proofpoint` | `*.pphosted.com`, `*.ppe-hosted.com` |
| `mimecast` | `*.mimecast.com`, `*.mimecast-offshore.com` |
| `barracuda` | `*.barracudanetworks.com` |
| `yahoo` | `*.yahoodns.net` |
| `icloud` | `*.mail.icloud.com` |
| `zoho` | `*.zoho.com`, `*.zoho.eu`, `*.zoho.in` |
| `other_gateway` | Other known secure-gateway hosts (maintain a list) |
| `self_hosted` | Everything else |

  Keep this list in config and extend it from data.
- **DOM-5** Company-to-domains table: parent company, subsidiaries, regional domains (acme.de, acme.co.uk), post-merger domains, with a mapping confidence. Flag ambiguous company names.
- **DOM-6** Personal-provider domains (gmail.com, outlook.com, yahoo.com...) on the finder path: return `not_found` / `personal_domain` for a B2B product. [DECISION] whether the finder ever returns personal addresses. Recommended: no.
- **DOM-7** Cache per domain: MX hosts, provider class, gateway type, catch-all flag and check time, greylisting seen, tarpit latency, null MX, pattern distribution, exceptions. TTL 7-30 days (5.14).

### 4.3 Pattern generation

- **PAT-1** Generate every pattern for every name variant. Notation: `f` first initial, `l` last initial.

```
first, first.last, flast, f.last, firstlast, first_last, firstl, last, last.first,
lastf, first-last, last.f, first.l, lastfirst, l.first, firstmiddlelast, first.m.last, fmlast
```

- **PAT-2** Size-band priors when the domain has no known emails (starting values; replace with your own data as soon as you have it):

| Company size | first | flast | first.last | other |
| --- | --- | --- | --- | --- |
| 1-10 | 0.71 | 0.13 | 0.10 | 0.06 |
| 11-50 | 0.42 | 0.27 | 0.23 | 0.08 |
| 51-200 | 0.17 | 0.42 | 0.30 | 0.11 |
| 201-500 | 0.07 | 0.45 | 0.35 | 0.13 |
| 501-1,000 | 0.05 | 0.40 | 0.42 | 0.13 |
| 1,001-5,000 | 0.04 | 0.35 | 0.48 | 0.13 |
| 5,001-10,000 | 0.05 | 0.28 | 0.52 | 0.15 |
| 10,001+ | 0.07 | 0.22 | 0.56 | 0.15 |

  The 501-1,000 and 5,001-10,000 rows are interpolated. Unknown size: use 51-200. Split "other" across the remaining patterns evenly at first.
- **PAT-3** Optional adjustments by industry and country (for example tech leaning `first@`, finance and legal leaning `last.first@`, Japan and Korea leaning `last.first@`). Store as multipliers in config, default 1.0.

### 4.4 Pattern inference from known emails

- **INF-1** For each known (name, email) pair on a domain, test which patterns reproduce the local part; count matches per pattern.
- **INF-2** Weight each observation by recency (half-life default 18 months) and source quality (company site 1.0, press release 0.9, customer delivery data 1.0, third-party finder 0.6, old PDF 0.5).
- **INF-3** Store a distribution per domain, not a single winner. Large firms often run two formats.
- **INF-4** Infer only above a minimum number of observations (default 3 distinct people); below it, blend with the prior: `p = (n*observed + k*prior) / (n + k)` with `k = 3`.
- **INF-5** Record collisions and exceptions (`john.smith2@`, middle initials) per domain.
- **INF-6** When a newer pattern overtakes an old one, lower confidence on addresses inferred from the old one and queue them for re-verification.

### 4.5 Evidence sources

- **EVD-1** Store every sighting in `email_evidence` with source type, URL, seen-at (R8).
- **EVD-2** Sources, in priority order: your customers' delivery and reply data; company website (team, contact, legal, press pages) respecting robots.txt; press releases; public documents and filings (weighted by date); Common Crawl as a cheap seed for your own focused crawler; git commit metadata (expect noreply addresses); PGP keyservers; third-party finder APIs through the waterfall (4.8).
- **EVD-3** Do not rely on WHOIS/RDAP for emails; registrant email is mostly redacted since August 21, 2025.
- **EVD-4** Never collect from platforms whose terms forbid it, or contacts restricted to connections (R6).
- **EVD-5** [DECISION] Contributory data (users share their contacts for access). Legal advice required before building.
- **EVD-6** Ignore addresses found only in page source or hidden markup (seeded spam traps target scrapers).

### 4.6 Candidate ranking

```
rank = 0.6 * P(pattern | domain or prior)
     + 0.4 * evidence_score(exact address)      # count and freshness of sightings, 0..1
     - normalisation_penalty(variant)           # 0..0.3
```

- **RANK-1** Keep the top 3 candidates. Verify in order; stop at the first definite `valid`.
- **RANK-2** On a catch-all domain verify only the top candidate; the ranking is the answer.
- **RANK-3** The weights are starting values; fit them on labelled send outcomes (12.3).

### 4.7 Person matching and freshness

- **PER-1** Use title, location, profile URL and phone as tie-breakers, not as pattern inputs.
- **PER-2** If two people at the same company share a name, return a pattern guess only with evidence for that exact address; otherwise `not_found` / `ambiguous_person`.
- **PER-3** Store `employment_confirmed_at`. On catch-all domains, re-confirm employment if older than 90 days before returning an address (a leaver's address may still accept mail).
- **PER-4** Frontline roles with no likely company mailbox (retail floor, drivers, hospitality, factory) → `not_found` / `no_work_email_likely`, not a guess.

### 4.8 Third-party waterfall

- **WF-1** Optional cascade through 2-4 finder APIs, one at a time, stopping at the first result that passes your own verifier.
- **WF-2** Re-verify every third-party result with your own verifier; each extra provider adds false positives as well as finds.
- **WF-3** Stop early when the same invalid address comes back from several providers (default 2).
- **WF-4** Each provider needs a data processing agreement and a place on the sub-processor list (section 11).
- **WF-5** Track cost per valid email per provider.

---

## 5. Verifier modules

### 5.1 Cheap checks (no network to the target)

- **CHK-1** Syntax: RFC 5322 practical subset (no quoted local parts, no comments). Lowercase for matching, keep original for sending. Flag SMTPUTF8 (RFC 6531) addresses rather than rejecting them.
- **CHK-2** Typo detection against big domains (gmial.com, hotmial.com, outlok.com) → `risky` / `possible_typo` with a suggested correction.
- **CHK-3** Disposable domains: open lists plus your own detection (very new domains, MX pointing at known disposable providers, MX-forwarding services) → `risky` / `disposable`.
- **CHK-4** Role accounts (info, sales, support, admin, noreply, hello, contact, billing, hr, jobs...) → flag `role_based`; do not reject.
- **CHK-5** Suppression list (hashed) → `do_not_mail` / `suppressed` (R9).

### 5.2 SMTP probe

- **SMTP-1** Connect to MX hosts in priority order, port 25. Fall to the next MX on connect failure.
- **SMTP-2** Sequence: expect `220` → `EHLO <ptr-hostname>` → `STARTTLS` if offered, then `EHLO` again → `MAIL FROM:<probe@verifier-domain>` → `RCPT TO:<random@target>` (catch-all test, once per domain per TTL) → `RCPT TO:<candidate>` (up to 3 per connection) → `RSET` → `QUIT`. Never `DATA` (R1). Do not use `VRFY`/`EXPN`.
- **SMTP-3** Random local part: 12+ lowercase alphanumerics that match no pattern (for example `x7k2q9zzr4mt`).
- **SMTP-4** Timeouts: connect 10 s, banner 30 s, each command 30 s, whole session 120 s. Record latency; flag tarpit domains (responses slower than about 5 s) and cross-check with a known-good address on the same domain where one exists.
- **SMTP-5** Keep the same probing IP and MAIL FROM for all retries to one domain (greylisting keys on IP + sender + recipient).
- **SMTP-6** Store raw reply code, enhanced status code, reply text (truncated to 512 chars), MX used, probe IP and timings in `verification` history.

### 5.3 Reply classification

| Reply | Meaning | Verdict |
| --- | --- | --- |
| 250 to candidate, 5xx to random address | Honest server accepted the mailbox | `valid` / `smtp_accepted` |
| 250 to random address | Server accepts anything | domain `is_catch_all = true` → 5.9 |
| 550/551/553 with 5.1.1, 5.1.0, 5.1.10 | Mailbox does not exist | `invalid` / `mailbox_not_found` |
| 550 5.4.1 from Microsoft 365 | Directory-Based Edge Blocking rejected recipient | `invalid` / `mailbox_not_found` |
| 550 5.2.1 (Google) | Account disabled | `invalid` / `mailbox_disabled` |
| 452/552, 4.2.2/5.2.2 | Mailbox full | `risky` / `mailbox_full` |
| 421/450/451, 4.2.0, 4.7.1 greylist text | Greylisting, busy, rate limit | `unknown` / `greylisted` → retry (5.4) |
| 421 4.7.0, 550 5.7.1, other 4.7.x/5.7.x | Policy or reputation block against you | `unknown` / `blocked` (R2); raise probe-health alert |
| 550 5.7.25 (Google) | Your IP has no PTR | `unknown` / `infra_error`; page on-call |
| 252 | Server will not verify | `unknown` / `cannot_verify` |
| Timeout, refused, dropped connection | Network, tarpit or block | `unknown` / `timeout` |
| Null MX / no mail host | Domain cannot receive mail | `invalid` / `no_mail_host` |

Parse enhanced status codes first (RFC 3463: class 2 success, 4 transient, 5 permanent; subject X.1 addressing, X.2 mailbox, X.7 security/policy); fall back to the basic code and reply-text patterns per provider.

### 5.4 Retry policy

| Answer class | Retry | Final verdict if never cleared |
| --- | --- | --- |
| Permanent mailbox (5.1.x, 5.4.1, 5.2.1) | No | `invalid` |
| Mailbox full | Once after 24 h | `risky` / `mailbox_full` |
| Greylisting / busy (421, 450, 451) | Same IP and sender; first retry after 5-15 min, then exponential backoff; stop after 24 h | `unknown` / `greylisted` |
| Policy / reputation block (4.7.x, 5.7.x) | Not from the same IP until the cause is fixed; never rotate to evade (R3) | `unknown` / `blocked` |
| Timeout / refused / tarpit | 1-2 retries, then cool off on that domain for 1 h | `unknown` / `timeout` |
| Catch-all | No SMTP retry helps | 5.9 |

- **RETRY-1** Record per domain whether it greylists; next time, schedule the first probe expecting a retry.
- **RETRY-2** Every attempt is a row in `verification` history.

### 5.5 Provider rules

| Provider | Rule |
| --- | --- |
| Microsoft 365 | Generally honest at RCPT TO via Directory-Based Edge Blocking (550 5.4.1). But on shared sending IPs, hybrid setups or internal-relay domains an unknown address can get 250 at RCPT TO and be rejected only after DATA. If the random address gets 250 on an M365 domain, treat the domain as catch-all-like and go to 5.9. |
| Google Workspace / Gmail | Clear 5.1.1 and 5.2.1 codes; strict on PTR and IP reputation. Admins can enable catch-all routing for unknown and inactive accounts, so always run the random-address test. |
| Mimecast | Admins choose one of six recipient-validation modes per domain. Learn per domain from the random-address test, not per vendor. |
| Proofpoint | Essentials' SMTP Discovery asks the customer's server and rejects if that server says the user does not exist; enterprise setups vary. Learn per domain. |
| Barracuda | Verifies by LDAP or by the Exchange server behind it (550 5.5.1 User unknown when recipient filtering is on). Learn per domain. |
| Yahoo / AOL | Anti-enumeration: 250 is weak evidence (vendor estimate 5-15% false valids). Treat as `accept_all` unless other evidence exists. Low priority for B2B. |
| iCloud | Reported (vendor claim) to reject unknown addresses honestly; confirm with canaries before trusting. |
| Self-hosted | Run the random-address test; honour greylisting and tarpits. |

- **PROV-1** Gateways are not automatically catch-all. Run the random-address test on every domain; only skip SMTP for domains already known to accept everything.
- **PROV-2** Maintain a canary set per major provider: known-valid and known-invalid addresses you control or have confirmed from send data. Re-probe hourly; if a known-invalid starts returning 250, mark that provider/IP combination as untrustworthy and alert.

### 5.6 Pacing and concurrency

- **PACE-1** Per-domain token bucket: default one probe session per domain per 60 s for small domains; configurable higher limits for Google and Microsoft. Back off on `421 4.7.28`, `450 4.2.1` and similar rate-limit codes.
- **PACE-2** Queue jobs by domain so one greylisting domain does not block others.
- **PACE-3** Group candidates for the same domain onto one connection; run the catch-all test once per domain per TTL.
- **PACE-4** Per-IP and per-provider limits as well as per-domain.
- **PACE-5** Verification is asynchronous; the synchronous API answers from cache or within the time budget (API-2).

### 5.7 Spam trap defences

- **TRAP-1** Never keep an address you cannot tie to a real, named person.
- **TRAP-2** Drop addresses seen only in page source or hidden markup (EVD-6).
- **TRAP-3** Drop typo domains (CHK-2) from outputs.
- **TRAP-4** Re-verify old addresses before use; dead addresses get recycled as traps.
- **TRAP-5** Any address reported as a trap hit goes to suppression.
- **TRAP-6** Do not claim to detect pristine traps; nobody can.

### 5.8 Probe infrastructure

See section 9 for the full list: port 25 egress, PTR/forward match, HELO, a dedicated MAIL FROM domain with SPF/DKIM/DMARC, identifiable footprint, blocklist monitoring.

### 5.9 Catch-all resolution

- **CA-1** Detection: 250 to the random address → `is_catch_all = true` on the domain.
- **CA-2** Score the top candidate with evidence instead of SMTP:

```
score  = 40 * P(pattern | domain)                  # 0..1
       + 30 * min(1, evidence_score(email))        # exact address seen, fresh
       + 20 * delivered_recently(email)            # own or customer sends, 0/1
       + 10 * employment_fresh(person, days=90)    # 0/1
       - 30 * bounced_recently(email)              # 0/1
score = clamp(score, 0, 100), then calibrate (5.13)
```

- **CA-3** Status from calibrated score: 85+ → `valid` / `catch_all_resolved`; 60-84 → `accept_all`; below 60 → `risky` / `catch_all_low_confidence`. Thresholds in config; adjust after calibration so each band's measured bounce rate matches what you publish.
- **CA-4** "Delivered with no bounce" on a catch-all domain is weak evidence (a catch-all can discard silently). Count replies as strong, silent delivery as weak (weight 0.3).
- **CA-5** Phase 1: buy a catch-all resolver (for example BounceBan, LeadMagic, ZeroBounce Verify+) as an input signal; phase 3: replace with your own scorer once you have send data. [DECISION] which vendor.
- **CA-6** Recommend customers keep low-confidence accept-all addresses to about 2-5% of a list (surface this in the UI).

### 5.10 Role, disposable, typo outputs

Covered by CHK-2..CHK-4. Never silently drop; return them with status and sub-status so customers can choose.

### 5.11 Result explanation

- **EXP-1** Every result carries `reasons[]`: machine codes with values (`smtp_250`, `random_address_rejected`, `pattern:first.last:0.81`, `evidence:company_site:2026-11-02`, `catch_all`, `employment_stale`, `greylisted_retry_pending`...).

### 5.12 Status taxonomy

| Status | Sub-statuses | When |
| --- | --- | --- |
| `valid` | `smtp_accepted`, `catch_all_resolved` | Honest server accepted, or catch-all scored 85+ (calibrated) |
| `invalid` | `mailbox_not_found`, `mailbox_disabled`, `no_mail_host`, `bad_syntax` | Permanent rejection or no mail host |
| `accept_all` | `catch_all_medium_confidence` | Catch-all, score 60-84 |
| `risky` | `role_based`, `disposable`, `mailbox_full`, `possible_typo`, `catch_all_low_confidence`, `possible_trap` | Deliverable maybe, but not a safe cold target |
| `unknown` | `greylisted`, `blocked`, `timeout`, `cannot_verify`, `infra_error` | No answer about the mailbox; not billed |
| `do_not_mail` | `suppressed` | On suppression list |
| `not_found` (finder only) | `no_mail_host`, `all_candidates_rejected`, `no_work_email_likely`, `ambiguous_person`, `personal_domain` | Nothing to return |

Do not merge catch-all and unknown into one "risky" bucket; customers need to know why.

### 5.13 Confidence calibration

- **CAL-1** Define confidence as P(address accepts mail at the next send).
- **CAL-2** Labels from send outcomes: 1 = reply, or delivered with no bounce after 72 h on a non-catch-all domain; 0 = hard bounce (5.1.x / NoEmail). Exclude silent deliveries on catch-all domains from training labels.
- **CAL-3** Fit calibrators per segment: `google`, `microsoft365`, gateways, other hosts, catch-all domains. Isotonic regression when a segment has more than about 1,000 labelled outcomes; sigmoid (Platt) scaling below that.
- **CAL-4** Produce reliability curves per segment on every re-fit (monthly) and alert when any band drifts more than 3 points from the diagonal.
- **CAL-5** Publish what each band means as a measured promise (for example "valid: hard-bounce rate 2% or less over the last 90 days").
- **CAL-6** Until enough labels exist, ship raw scores with the status as the primary signal and say so in the docs. Observed starting points from a practitioner test: about 1.8% bounce on valid, 14% on accept-all, 31% on unknown.

### 5.14 Caching and re-verification

| Item | TTL |
| --- | --- |
| MX, provider class, gateway type | 7 days |
| Catch-all flag | 14 days |
| Pattern distribution | Recomputed on new evidence; full refresh 30 days |
| `valid` verdict | 30 days (finder returns), 7 days before a known send |
| `invalid` verdict | 90 days |
| `unknown` verdict | Not cached beyond the retry window |
| Employment confirmation | 90 days on catch-all domains |

- **CACHE-1** Invalidate immediately on bounce feedback.
- **CACHE-2** Re-verify on demand within a few days before a campaign send ("pre-send check" endpoint or flag).
- **CACHE-3** Lists decay roughly 23-25% a year; schedule background re-verification for the most-requested addresses.

### 5.15 Feedback ingestion

- **FB-1** Customers connect sending platforms (webhooks) or inboxes; ingest delivered, bounce, reply, complaint and auto-reply events.
- **FB-2** Bounce classification by enhanced code (RFC 3463) and platform labels (for example Amazon SES Permanent: General/NoEmail/Suppressed; Transient: General/MailboxFull/MessageTooLarge/ContentRejected/AttachmentRejected; Undetermined):

| Event | Address | Domain |
| --- | --- | --- |
| Hard bounce 5.1.1 / NoEmail | `invalid`; global suppression | Lower weight of the source pattern |
| Hard bounce 5.7.x policy | `unknown` (sender was refused) | None; flag customer sender reputation |
| Mailbox full 4.2.2 / 5.2.2 | Keep; re-check later | None |
| Content/attachment rejected | No change | None |
| Human reply | `valid`, highest confidence | Raise pattern weight |
| Auto-reply: person left | Mark `left_company`; suppress; set employment stale | Keep pattern (address existed) |
| Auto-reply: named replacement | Create a research lead for the new person; not a verified address | None |
| Auto-reply: out of office | Keep `valid`; store return date | None |
| Delivered, no reply, catch-all | Weak positive only | None |
| Complaint | Global suppression | None |

- **FB-3** Auto-reply classifier: check departure language ("no longer with", "has left", "no longer works") before out-of-office; extract return dates and named replacements; route short or ambiguous replies to a human queue.
- **FB-4** Every feedback event updates `delivery_feedback`, invalidates caches, and fires `result.changed` webhooks to affected customers.

---

## 6. Data model

```sql
CREATE TABLE domain (
  domain                text PRIMARY KEY,
  parent_company_id     bigint,
  mx_hosts              text[],
  provider_class        text,
  gateway_type          text,
  is_catch_all          boolean,
  catch_all_checked_at  timestamptz,
  greylists             boolean DEFAULT false,
  tarpit_ms             int,
  null_mx               boolean DEFAULT false,
  accepts_mail          boolean,
  size_band             text,
  industry              text,
  country               text,
  intel_refreshed_at    timestamptz
);

CREATE TABLE company_domain (
  company_id bigint, domain text, relation text,   -- primary, subsidiary, regional, legacy
  mapping_confidence real, PRIMARY KEY (company_id, domain)
);

CREATE TABLE domain_pattern (
  domain text, pattern text, observations int, weighted_score real, last_seen timestamptz,
  PRIMARY KEY (domain, pattern)
);

CREATE TABLE domain_exception (domain text, rule text, example text, seen_at timestamptz);

CREATE TABLE person (
  id bigserial PRIMARY KEY,
  first text, middle text, last text, aliases text[], native_script_name text,
  company_domain text, title text, country text, profile_url text,
  employment_confirmed_at timestamptz, created_at timestamptz, expires_at timestamptz
);

CREATE TABLE email_candidate (
  person_id bigint, email text, pattern text, name_variant text, rank_score real,
  PRIMARY KEY (person_id, email)
);

CREATE TABLE email_evidence (
  email text, source_type text, source_url text, seen_at timestamptz, collected_at timestamptz
);

CREATE TABLE verification (            -- append-only, partition by month
  id bigserial, email text, status text, sub_status text,
  smtp_code int, enhanced_code text, reply_text text,
  mx_used text, probe_ip inet, latency_ms int, attempt int,
  confidence real, reasons text[], verified_at timestamptz
);

CREATE TABLE delivery_feedback (
  email text, customer_id bigint,
  event text,      -- delivered, hard_bounce, soft_bounce, reply, complaint, auto_reply_left, auto_reply_ooo, referral
  bounce_code text, platform_label text, at timestamptz
);

CREATE TABLE suppression (email_hash bytea PRIMARY KEY, reason text, at timestamptz);

CREATE TABLE job (
  id uuid PRIMARY KEY, customer_id bigint, type text, state text,
  rows_total int, rows_done int, estimated_cost numeric, created_at timestamptz,
  delete_after timestamptz
);
```

- **DATA-1** `suppression` stores a salted hash (SHA-256 of lowercased address + global salt) so opted-out people are never re-collected.
- **DATA-2** `person.expires_at` is set on creation and is **not** reset by refreshes (fixed retention clock, the KASPR lesson). [DECISION] retention period; recommended 12-24 months for unverified records.
- **DATA-3** Uploaded job data is deleted at `delete_after` (default 30 days) unless the customer keeps it.

---

## 7. Learning loop

- **LRN-1** Nightly job recomputes `domain_pattern` from evidence and feedback.
- **LRN-2** Monthly re-fit of ranking weights (4.6) and catch-all score (5.9) on labelled sends, then calibration (5.13).
- **LRN-3** Shadow mode: run a new scorer beside the old one on live traffic; switch only when it beats the old one on later bounces.

---

## 8. Observability

| Metric | Alert |
| --- | --- |
| Share of 4.7.x / 5.7.x replies per IP and provider | Any rise over 7-day baseline |
| Canary drift (known-invalid returning 250) | Any occurrence |
| Unknown rate per provider class | Above 5% on non-gateway domains |
| Greylist retry backlog | Growing for more than 6 h |
| Blocklist listing of any probe IP or domain | Any |
| Hard-bounce rate on `valid` from feedback | Above 2% (rolling 30 days) |
| Calibration drift | More than 3 points in any band |
| Cost per valid email per waterfall provider | Weekly report |

---

## 9. Infrastructure and operations

- **INFRA-1** Port 25 egress: most clouds block it (AWS removes the block only on request, per Region). Use dedicated servers or a host that allows SMTP. [DECISION] hosting provider.
- **INFRA-2** 2-4 static IPs at first, owned or leased long-term, small and contiguous.
- **INFRA-3** PTR record for each IP with matching forward DNS; HELO/EHLO uses that hostname.
- **INFRA-4** A dedicated MAIL FROM domain, separate from the product domain, with SPF, DKIM and DMARC published.
- **INFRA-5** Be identifiable: WHOIS, a web page on the probe domain explaining the service and giving a postmaster contact, consistent naming across IPs.
- **INFRA-6** On a block: stop probing that provider from that IP, contact the postmaster, fix the cause. Never evade (R3).
- **INFRA-7** Blocklist monitoring daily: Spamhaus SBL, XBL, PBL, CSS, DBL (ZEN combines PBL, SBL, XBL), plus other major lists. Spamhaus's free Data Query Service is for non-commercial users only; budget a paid feed.
- **INFRA-8** Gmail's old Postmaster Tools reputation scores were retired on September 30, 2025, and Microsoft SNDS changed in mid-2026 (new portal, 30-day links, trap-hit counts removed). These report on mail you send, so they help customers' sending domains more than probe IPs; for probe IPs rely on your own policy-reply rate and canaries.
- **INFRA-9** Own caching DNS resolver (public resolvers rate-limit bulk MX lookups).

Recommended stack (map onto what exists):

| Role | Recommendation |
| --- | --- |
| Probe workers | Rust or Go; one worker pool per probe IP. Reacher (`check-if-email-exists`, Rust, MIT licence) is a usable starting point |
| Queue | RabbitMQ or SQS, routed by domain |
| Rate limiting | Redis token buckets keyed by domain, IP and provider |
| Store | Postgres; `verification` append-only, partitioned by month |
| Crawl data | Common Crawl seed, then own focused crawler; raw pages in object storage |
| DNS | Own caching resolver |

---

## 10. Security, abuse and enterprise

- **SEC-1** API keys per customer, scoped; rotate on demand.
- **SEC-2** Encryption at rest and in transit; audit log of every lookup, export and deletion.
- **SEC-3** Role-based access and SSO for the dashboard (enterprise tier).
- **SEC-4** [DECISION] Data region options (EU and US recommended for enterprise buyers).
- **ABUSE-1** Know-your-customer before bulk access; volume caps per customer.
- **ABUSE-2** Refuse or pause uploads that look like list-washing: invalid rate above 30%, trap or suppression hits above a threshold, or repeated uploads of the same bad list (R7). Thresholds in config.
- **ABUSE-3** Enterprise readiness to plan for: SOC 2 Type II or ISO 27001 report, SSO, RBAC, audit logs, data residency, documented SLAs.

---

## 11. Compliance requirements (engineering view; not legal advice)

- **LAW-1** Source lineage on every field (R8), exportable per person for access requests.
- **LAW-2** Data-subject requests: intake form/API, identity check, export of all fields with sources, erasure that reaches every customer export while keeping the suppression hash. GDPR deadline one month (extendable by two for complex requests); an objection to direct marketing stops processing immediately.
- **LAW-3** Fixed retention clock (DATA-2).
- **LAW-4** GDPR Article 14 notices: plan when and how people whose data you collected are told, in a language they understand. [DECISION] mechanism.
- **LAW-5** Global suppression: one opt-out removes the person everywhere (R9).
- **LAW-6** Documented legitimate-interest assessment per use case; records of processing; retention schedule.
- **LAW-7** Customer terms that pass sending duties to senders: CAN-SPAM (accurate headers, postal address, opt-out honoured within 10 business days), UK PECR (identify yourself, opt-out; sole traders count as individuals), CASL (consent or conspicuous-publication evidence; store where each address was published).
- **LAW-8** California: if you sell data on California residents you are likely a data broker. Registered brokers must pull DROP deletion lists at least every 45 days (from August 1, 2026) and process deletions within 30 days (from January 1, 2027). Build the DROP import job.
- **LAW-9** Bangladesh Personal Data Protection Ordinance 2025 (consent-based, fines up to BDT 20 lakh, cross-border limits). [DECISION] Get local legal advice before launch; it may change what you can collect from Bangladesh.
- **LAW-10** DPAs with every data source and finder API; sub-processor list.

---

## 12. Testing and acceptance

### 12.1 Unit tests (must exist)

- Name normalisation cases for every NAME rule, including "Md. Rahim Uddin", "Jean-Pierre Dubois", "María García López", "Müller", "O'Brien", single names and Chinese order.
- Pattern generation produces every PAT-1 pattern for each variant.
- Pattern inference from a fixture of known emails, including two-format domains and collisions.
- Reply classification for every row of 5.3 (code + enhanced code + text).
- Retry scheduler follows 5.4 and never produces `invalid` from a 4xx or timeout.
- Catch-all scoring and thresholds (5.9) with boundary values.
- Suppression: a suppressed address is never returned or exported.
- Retention: refreshing a record does not move `expires_at`.
- Billing: `unknown` is never billed; idempotent retries are billed once.
- Webhook signing and replay window.

### 12.2 Mock SMTP server (CI)

A local SMTP server with scripted behaviours: honest reject (550 5.1.1), Microsoft-style 550 5.4.1, accept-all, greylist-then-accept, mailbox full, 5.7.1 block, 252, tarpit (slow responses), drop connection, STARTTLS required, accept at RCPT then reject after DATA. Every verifier path must be tested against it (R4).

### 12.3 Labelled accuracy set

- Built from real send outcomes only (replies and hard bounces), never from another verifier's verdicts.
- Stratified by provider class, catch-all or not, size band and country.
- About 1,118 labelled outcomes per stratum for ±1 point at 95% confidence near 97% precision (about 280 for ±2 points): `n = z² p(1-p) / e²`.
- Frozen hold-out set never used for tuning; re-labelled quarterly.
- Report for each release: verdict rate and error rate within it, per stratum; false-valid and false-invalid rates.

### 12.4 Benchmarking against vendors

Run candidate vendors on the same sample at the same time; send (through a consenting, warmed customer sending account, never probe IPs) to every address where verdicts disagree plus a random slice where they agree. Always report verdict rate beside accuracy; a tool can look accurate by refusing to answer.

### 12.5 Release acceptance criteria

| Phase | Must pass |
| --- | --- |
| MVP | Precision 95%+ on the labelled set; zero `invalid` from 4xx in tests; lineage on 100% of stored records |
| Coverage | Coverage 65%+; unknowns under 8% |
| Learning | Hard bounce on `valid` under 2% across customer sends |
| Enterprise | Stable probe-health metrics for 90 days |

---

## 13. Metrics

| Metric | Definition | Target |
| --- | --- | --- |
| Coverage | Share of inputs with a returned `valid` email | 70%+ early; 80-90% on senior contacts at maturity |
| Precision | Share of returned `valid` that do not hard-bounce | 97%+ |
| Hard bounce on `valid` | From customer sends within 72 h | Under 2% |
| False invalid rate | Rejected addresses later proven deliverable | Track per provider (Microsoft 365 is the usual weak spot) |
| Unknown rate | No verdict | Under 5% on standard domains |
| Verdict rate | Share given valid or invalid, per provider class, beside its error rate | 85-95% at maturity |
| Calibration gap | Predicted vs measured delivery per band | Within 3 points |
| Catch-all resolution rate | Catch-all contacts given a confident verdict | 70-90% |
| Cost per valid email | Spend / valid returned | Weekly, per provider |
| Probe health | 4.7.x / 5.7.x share per IP and provider | Alert on any rise |

---

## 14. Default configuration

```yaml
ranking:
  w_pattern: 0.6
  w_evidence: 0.4
  max_normalisation_penalty: 0.3
  top_k: 3
inference:
  min_people: 3
  prior_strength_k: 3
  recency_half_life_months: 18
  source_weights: { company_site: 1.0, customer_delivery: 1.0, press: 0.9, third_party: 0.6, old_document: 0.5 }
smtp:
  connect_timeout_s: 10
  banner_timeout_s: 30
  command_timeout_s: 30
  session_timeout_s: 120
  max_rcpt_per_session: 3
  tarpit_threshold_ms: 5000
retry:
  greylist_first_retry_min: [5, 15]
  greylist_give_up_hours: 24
  mailbox_full_retry_hours: 24
  timeout_retries: 2
  domain_cooloff_min: 60
pacing:
  default_domain_sessions_per_min: 1
  provider_overrides: { google: 10, microsoft365: 10 }   # tune from probe-health data
realtime:
  time_budget_s: 8
catch_all:
  w_pattern: 40
  w_evidence: 30
  w_delivered: 20
  w_employment: 10
  penalty_bounced: 30
  silent_delivery_weight: 0.3
  valid_threshold: 85
  accept_all_threshold: 60
  employment_fresh_days: 90
cache_ttl_days:
  mx: 7
  catch_all: 14
  pattern_refresh: 30
  valid: 30
  invalid: 90
  pre_send_revalidate: 7
calibration:
  isotonic_min_samples: 1000
  drift_alert_points: 3
  refit: monthly
abuse:
  max_invalid_rate_upload: 0.30
retention:
  unverified_record_months: 18      # [DECISION]
  job_data_days: 30
waterfall:
  max_providers: 4
  stop_after_same_invalid: 2
```

---

## 15. Known limits (do not promise past these)

- **Finder ceiling:** the best published results are about 86-87% coverage on senior contacts in the US and Western Europe. Expect less for junior staff, small firms and other markets. Some people have no work mailbox, use free email, have left, or have no public trace.
- **Verifier ceiling:** no address can be confirmed with certainty without sending to it when it sits on a catch-all domain, behind a gateway that decides after DATA, on Microsoft 365 shared IPs or hybrid setups, on a server that rejects only after the body, on a consumer provider with anti-enumeration, or is a leaver's address kept open as a shared mailbox, forward or catch-all route. Pristine spam traps are undetectable.
- **Realistic targets:** about 98-99% delivery on what you call `valid`, a definite verdict on roughly 85-95% of a B2B list, and a scored `accept_all` / `unknown` for the rest. These are estimates; replace them with your own calibrated measurements.
- **Levers that get closest:** send feedback (5.15), provider-aware probing (5.5), evidence scoring for catch-alls (5.9), clean infrastructure (9), re-verifying near the send (5.14), a second verifier on disagreements only, and honest unknowns.

---

## 16. Build order

| Phase | Scope | Exit criterion |
| --- | --- | --- |
| 0. Foundations | Legal decisions (LAW-*), suppression, data model, lineage, domain intelligence, name normaliser, mock SMTP server | Legal sign-off; lineage on every record |
| 1. MVP | Permutations with priors, cheap checks, SMTP verifier on 2-4 identified IPs, catch-all detection, status taxonomy, reasons, real-time + bulk API | 12.5 MVP criteria |
| 2. Coverage | Crawler for pattern evidence, waterfall to 2-3 finder APIs, bought catch-all resolver | 12.5 Coverage criteria |
| 3. Learning | Feedback ingestion, learned pattern weights, own catch-all scorer, calibration, provider-specific rules | 12.5 Learning criteria |
| 4. Enterprise | SSO, RBAC, audit, data residency, SLAs, re-verification schedules, abuse monitoring, postmaster relations | 12.5 Enterprise criteria |

---

## 17. Open decisions for the team

1. Hosting provider that allows outbound port 25 (INFRA-1).
2. Whether the finder ever returns personal-domain addresses (DOM-6).
3. Whether `accept_all` 85+ is billable (API-8).
4. Catch-all resolver vendor for phase 1 (CA-5).
5. Contributory data, yes or no (EVD-5).
6. Retention period for unverified records (DATA-2).
7. Article 14 notice mechanism (LAW-4).
8. Bangladesh legal review (LAW-9) and data regions (SEC-4).
