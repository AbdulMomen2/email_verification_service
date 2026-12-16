# Building an enterprise-grade email finder and verifier

Dec 16, 2026 · @Apon Roy

## Summary

An enterprise-grade finder wins on catch-all domains, not on easy ones: roughly a third of B2B contacts sit on domains that accept every address, and those addresses bounced 27 times more often than verified ones in Hunter's test ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all), [Anymail Finder](https://anymailfinder.com/email-finder-benchmark)).

- **Finding is ranking.** Generate all permutations, but rank them by the domain's observed pattern, a company-size prior and web evidence, then verify only the top 1 to 3. Pattern mix shifts sharply with size: `first@` dominates under 50 staff, `flast` and `first.last` above that (section 1).
- **SMTP is one signal, not the verdict.** It is reliable on servers that reject unknown recipients (Microsoft 365 with edge blocking, Google), and uninformative on catch-all domains and security gateways such as Proofpoint and Mimecast (section 2).
- **Treat 4xx as unknown, never invalid,** and pace probes per domain from a small set of identified static IPs with matching PTR records (sections 2 and 3).
- **Resolve catch-alls with evidence:** pattern confidence, exact-address sightings, your own delivery history and employment freshness. This is where leaders separate from the rest (sections 2.6 and 5).
- **Compliance is architecture.** Store source lineage, use fixed retention, keep a global suppression list and plan GDPR Article 14 notices; the €240,000 KASPR fine shows each failure mode (section 4).
- **Copy the best business model:** return only verified results, bill only for valid ones, never for unknowns (section 5).
- **No system finds every email.** The best published results are about 86-87% on senior contacts in the US and Western Europe; the rest have no work mailbox, sit on catch-all domains, have moved on or have no public trace. Aim for 80-90% coverage at 97%+ precision and an honest "not found" (section 7).
- **No verifier can confirm every address.** Catch-all domains, security gateways, Microsoft 365 on shared IPs, leavers' addresses kept open and spam traps all accept mail they may not deliver. Aim for about 98-99% delivery on what you call valid and a scored accept\_all or unknown for the rest, measured from real sends (section 8).

All competitor benchmarks cited here are run by vendors who compete in them; treat their numbers as claims and plan your own labelled test set.

## 1. Finding: from name and domain to ranked candidates

A finder is a ranking problem, not a guessing problem: generate a small set of candidates, rank them by evidence, and send only the top few to the verifier. Every candidate you probe costs money, adds load on the target server and risks your reputation, so ranking well is what keeps verification cheap and safe.

### 1.1 Domain resolution (do this first)

The website domain is often not the mail domain. Resolve it before generating anything:

1. Normalise the input (lowercase, strip `www.`, strip paths, punycode IDNs).
2. Follow HTTP redirects from the website; acquired brands often redirect to the parent.
3. Look up MX records for the website domain and for the redirect target. No MX and no A record means the domain cannot receive mail (RFC 5321 falls back to the A record only when no MX exists).
4. Compare the MX host with known providers (for example `*.mail.protection.outlook.com` for Microsoft 365, `aspmx.l.google.com` for Google Workspace, Proofpoint `pphosted.com`, Mimecast `mimecast.com`). The provider decides which verification path you take later (section 2).
5. Keep a company-to-domains table: subsidiaries, regional domains (`acme.de`, `acme.co.uk`) and post-merger domains. Prospeo's guide stresses confirming "the company's actual email domain", which may differ from the website ([Prospeo](https://prospeo.io/s/email-permutation)).

Evidence is thin here: no vendor publishes its domain-resolution logic, so the steps above are standard engineering practice rather than a documented competitor method.

### 1.2 Pattern generation

Free permutators produce 33 to 46 variants per name ([Prospeo](https://prospeo.io/s/email-permutation)). You should not probe all of them. Generate the full set, then rank.

Core patterns (f = first initial, l = last initial): `first`, `first.last`, `flast`, `f.last`, `firstlast`, `first_last`, `firstl`, `last`, `last.first`, `lastf`, `first-last`, `last.f`.

How common each pattern is depends heavily on company size, so use a prior per size band rather than one global table:

| Company size | 1st | 2nd | 3rd |
| --- | --- | --- | --- |
| 1-10 | first (71%) | flast (13%) | first.last (10%) |
| 11-50 | first (42%) | flast (27%) | first.last (23%) |
| 51-200 | flast (42%) | first.last (30%) | first (17%) |
| 201-500 | flast (45%) | first.last (35%) | first (7%) |
| 1,001-5,000 | first.last (48%) | flast (35%) | first (4%) |
| 10,001+ | first.last (56%) | flast (22%) | first (7%) |

Source: an Interseller analysis of over 5 million companies, as cited by [Prospeo](https://prospeo.io/s/email-permutation). The underlying study dates from 2019, so treat it as a starting prior and replace it with your own observed frequencies as soon as you have data.

Two other data points agree on the shape. A November 2026 count of 38,151 founder emails found `first@` 66.2%, `first.last@` 17.9%, `flast@` 8.7%, with the top three covering 92.8% ([VCbacked](https://www.vcbacked.co/blog/how-startup-founders-format-email-addresses)); founders skew small, which explains the high `first@` share. Tomba gives B2B-wide figures of roughly 40-45% `first.last`, 15-20% `first`, 10-15% `flast`, but names no sample, so these are directional only ([Tomba](https://tomba.io/blog/email-address-formats)). Industry also matters: Prospeo reports tech at about 60% `first@` and finance and legal at about 25% `last.first@` (claim, source not shown).

### 1.3 Inferring a domain's pattern from known emails

This is the single strongest signal. Hunter describes its method publicly: crawlers collect addresses from public pages (company sites, directories, press releases, academic pages), a model identifies the domain's format, and each pattern gets a confidence score from "the volume and consistency" of collected addresses. Inference only runs above a minimum threshold, scores are recalculated as data arrives, and when a company changes format the old inferred contacts lose confidence and are reviewed ([Hunter AI transparency](https://hunter.io/transparency/ai)).

A practical version:

- For each known (name, email) pair on the domain, test which patterns reproduce the local part. Count matches per pattern.
- Weight each observation by recency and source quality. An address seen on the company's own site last month outweighs one from a 2017 PDF.
- Large firms often run two formats (for example a legacy and a new one), so keep a distribution, not a single winner. Tomba notes firms over about 200 people often run more than one format ([Tomba](https://tomba.io/blog/email-address-formats)).
- Store collision rules you observe (`john.smith2@`, middle initials) as domain-specific exceptions.

### 1.4 Data sources for known emails

| Source | What it gives | Notes |
| --- | --- | --- |
| Company website (team, contact, legal, press pages) | Real addresses with names | Highest trust; respect robots.txt as Hunter says it does ([Hunter](https://hunter.io/transparency/ai)) |
| Press releases and PR wires | Media contacts, executives | Good for pattern inference |
| Public documents (PDFs, filings, academic pages) | Named addresses | Can be old; weight by date |
| Git commit metadata on public repos | Author emails | Engineers only; GitHub lets users keep their email private and block pushes that expose it, so expect many noreply addresses (GitHub docs) |
| PGP keyservers | Name and email in key IDs | Sparse, skews technical |
| Your own customers' bounce and reply data | Confirmed valid and invalid | The most valuable source you will have (Apollo uses its contributor network and connected inboxes, [Apollo](https://knowledge.apollo.io/hc/en-us/articles/10826699994381-How-Apollo-Verifies-Emails)) |
| Third-party finder APIs | Found emails | Use in a waterfall (section 5.3) |
| Common Crawl archive | Billions of public pages to mine for addresses and patterns | August 2026 crawl: 2.14 billion pages from 33.1 million registered domains (Common Crawl); cheap seed before your own crawler |
| Domain registration data (WHOIS, RDAP) | Registrant email for small firms, rarely | Mostly closed: where redaction applies, registrars publish a contact address or web form that hides the registrant's email (ICANN, in force since August 21, 2025) |
| Auto-replies to your customers' sends | Departures, replacements, return dates | Strong job-change signal (section 2.10) |
| Contributory data (users share contacts for access) | Large volumes of real addresses | ZoomInfo's model (section 5.1); the people in those address books never agreed, so get legal advice first |

Scraping social networks that forbid it in their terms carries legal and account risk; see section 4.

### 1.5 Name normalisation

Most misses come from names, not patterns. Rules that vendors and practitioners describe:

- Diacritics: generate both a transliterated form (ü to ue) and a simplified form (ü to u) and let ranking or verification pick; German firms often provision both ([Tomba](https://tomba.io/blog/email-address-formats)).
- Hyphenated first names: keep the hyphen as one option (`jean-pierre.dubois@`) and also try the joined and first-part forms ([Tomba](https://tomba.io/blog/email-address-formats)).
- Two surnames (Spanish, Portuguese, Latin American): try paternal only, both hyphenated, and both joined ([Tomba](https://tomba.io/blog/email-address-formats)).
- Name order: Japanese and Korean firms often use `last.first@` or `lastf@` ([Tomba](https://tomba.io/blog/email-address-formats)).
- Muslim Bengali names (Bangladesh, West Bengal): the prefix Muhammad, often written "Md.", is usually not the name the person goes by, yet it may sit in the first-name field while the real given name appears as the middle or last name. There is no fixed surname scheme, and people also have an informal call name (dak nam) that differs from the formal one (bhalo nam) ([Wikipedia](https://en.wikipedia.org/wiki/Bengali_name)). Generate candidates with and without the prefix, and try the second name as the first name.
- Arabic-origin and other transliterated names: generate the common spellings (Mohammed, Muhammad, Mohamed) and both with and without articles such as al- or el- (standard practice, not sourced to a vendor).
- Chinese names: family name often comes first in the source data; try both orders and both the joined and separated given name (standard practice, not sourced to a vendor).
- Single names (common in Indonesia, for example): use the one name as `first@` and as the full local part; do not invent a surname (standard practice).
- Further rules worth building (standard practice, not sourced to a vendor): strip titles and suffixes (Dr, Jr, III, PhD), drop apostrophes and spaces (O'Brien to obrien), handle particles (van, de, al-) both kept and dropped, map nicknames both ways (Bob and Robert, Bill and William) using a nickname table, and transliterate non-Latin scripts with a standard scheme (for example ICU transliteration) while keeping the native-script name for matching.

### 1.6 Candidate ranking

Score each candidate before verification:

- P(pattern | domain) from section 1.3 when the domain has known emails, else P(pattern | size band, industry, country) from the priors above.
- A bonus if the exact address was seen on the web, weighted by number and freshness of sources. Hunter scores accept-all addresses this way: confidence reflects "the number and freshness of the sources we find" ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)).
- A penalty for name variants that needed heavy normalisation.

Verify the top 1 to 3 candidates in order and stop at the first definite valid. On a catch-all domain, do not verify more than the top candidate: the server will say yes to all of them, and the ranking is your answer.

### 1.7 Matching the right person

A correct pattern on the wrong person, or on a person who has left, is still a wrong answer. Three checks sit beside the pattern logic:

- **Company to mail domain.** When the input is a company name or a brand site rather than the mail domain, map it with a public knowledge base or company registry, the company's own site and the redirect and MX steps in section 1.1. Store a confidence for the mapping and flag ambiguous names (one word shared by several firms). No vendor publishes this logic, so treat it as standard engineering practice.
- **Identity matching.** Use your extra data points (title, location, profile URL, phone) as tie-breakers, not as inputs to the pattern. When two people at one company share a name, do not return a pattern guess: large firms add digits or middle initials (`john.smith2@`), so require evidence for that exact address.
- **Employment freshness.** Median tenure with the current employer was 4.1 years in January 2026 (3.9 in the private sector, 2.4 in leisure and hospitality) ([BLS](https://www.bls.gov/opub/ted/2026/median-tenure-with-current-employer-was-4-1-years-in-january-2026.htm)). Instantly models 15-20% of private-sector professionals changing role or employer each year, and says this is its own estimate, not a BLS figure ([Instantly](https://instantly.ai/blog/b2b-contact-data-staleness-refresh-rates/)). Store when employment was last confirmed, and re-confirm before returning an address on a catch-all domain, where a departed person's address still says yes (section 2.6).

The strongest job-change signals come from real sends: a "no longer with the company" auto-reply, or a hard bounce on an address that used to deliver (section 2.10).

## 2. Verification: layers, SMTP, catch-all and providers

SMTP probing answers one question (will this server accept RCPT TO for this address right now?) and the answer is only trustworthy on servers that reject unknown recipients honestly. An enterprise verifier is therefore a layered evidence system in which SMTP is one signal, not the verdict.

### 2.1 The cheap layers (no network to the target)

1. **Syntax.** Parse per RFC 5322 but enforce the practical subset real providers accept (no quoted local parts, no comments). RFC 5321 says the local part "MUST BE treated as case sensitive" but discourages relying on it ([RFC 5321 §2.4](https://rfc-editor.org/rfc/rfc5321)); normalise to lowercase for matching and keep the original for sending. Support SMTPUTF8 addresses (RFC 6531) as a flag rather than rejecting them.
2. **Typo detection.** Flag lookalikes of big domains (`gmial.com`); ZeroBounce returns these as `possible_typo` ([ZeroBounce statuses](https://www.zerobounce.net/docs/email-validation-api-quickstart/v2-status-codes)).
3. **Disposable domains.** Maintain a list from open lists plus your own detection (new domains, MX pointing to known disposable providers). ZeroBounce also flags `mx_forward` domains as disposable-like ([ZeroBounce](https://www.zerobounce.net/docs/email-validation-api-quickstart/v2-status-codes)).
4. **Role accounts.** `info@`, `sales@`, `support@`, `noreply@` are usually deliverable but poor cold-outreach targets ([dev.to](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn)). Mark, do not reject.
5. **Suppression lists.** Your own hard bounces, complaints, unsubscribes and known trap hits. This is a legal requirement as well as hygiene (section 4).

### 2.2 DNS and MX

- Sort MX by priority and fall back on failure. With no MX, RFC 5321 falls back to the A/AAAA record; skipping that produces false negatives. A null MX (RFC 7505) is a definite invalid. If every MX is unreachable, return unknown, not invalid ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics)).
- Classify the MX host: Google Workspace, Microsoft 365, a secure email gateway (Proofpoint, Mimecast, Barracuda), or self-hosted. LeadMagic exposes `mx_provider`, `mx_gateway` and `mx_security_gateway` fields for exactly this reason: retries rarely help on gateway-fronted domains ([LeadMagic](https://leadmagic.io/blog/enterprise-catch-all-security-gateways)).
- Cache MX and provider class per domain for hours to days; they change rarely.

### 2.3 The SMTP probe

The handshake, without ever sending DATA ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics), [Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)):

1. TCP connect to the MX on port 25, expect `220`.
2. `EHLO <your-ptr-hostname>`, then `STARTTLS` if offered and `EHLO` again.
3. `MAIL FROM:<probe@your-verifier-domain>` (a real, authenticated domain you own; never an empty or forged sender).
4. `RCPT TO:<random-nonexistent@target>` first (catch-all test), then `RCPT TO:<candidate@target>`. Several candidates can share one connection, but keep it small.
5. `RSET` / `QUIT`.

VRFY and EXPN are useless in practice: RFC 5321 lets installations disable them and says servers should answer `252` when they cannot verify ([RFC 5321 §3.5](https://rfc-editor.org/rfc/rfc5321)).

**Reading the reply codes**

| Reply | Meaning for a verifier | Action |
| --- | --- | --- |
| 250 to candidate, 5xx to random | Real acceptance by a non-catch-all server | Valid |
| 250 to both | Server accepts anything | Catch-all (accept-all) |
| 550 5.1.1 (Google) | "The email account that you tried to reach does not exist" | Invalid ([Google](https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes?hl=en)) |
| 550 5.2.1 (Google) | Account inactive | Invalid / disabled |
| 550 5.4.1 (Microsoft 365) | Recipient rejected by Directory-Based Edge Blocking | Invalid ([Microsoft](https://learn.microsoft.com/en-us/exchange/mail-flow-best-practices/use-directory-based-edge-blocking?redirectedfrom=MSDN)) |
| 552 / 452 quota | Mailbox full | Risky (valid but not receiving) |
| 421 / 450 / 451 | Greylisting, rate limit, busy server | Unknown, retry with backoff |
| 421 4.7.0, 550 5.7.1 (Google) | Your probing IP has low reputation | Not about the mailbox; rotate nothing, fix reputation |
| 550 5.7.25 (Google) | Your IP has no PTR record | Infrastructure fault |
| Timeout, connection refused, forced disconnect | Blocking or tarpit | Unknown |

The most common bug is treating 4xx as invalid, which marks live mailboxes dead ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics)). The second is reading a 5.7.x policy block as "mailbox does not exist".

### 2.4 Greylisting, tarpits and honeypots

- Greylisting returns a temporary failure on first contact and accepts a retry after a delay (roughly 30 seconds to several minutes) ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics)). One builder retries 451s with exponential backoff, up to 3 attempts over about an hour, and records which domains greylist so later probes wait first ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)).
- Tarpits add 10 to 60 second delays; they change latency, not the verdict. Flag responses slower than about 5 seconds and cross-check with a known-good address on the same domain ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)).
- Some servers reject only after the message body arrives, which makes verification without sending impossible for them ([dev.to](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn)).

### 2.5 Provider behaviour

| Provider | What a probe sees | Implication |
| --- | --- | --- |
| Microsoft 365 (authoritative domain) | Directory-Based Edge Blocking rejects unknown recipients with `550 5.4.1` at the perimeter, which makes SMTP fairly reliable ([Microsoft](https://learn.microsoft.com/en-us/exchange/mail-flow-best-practices/use-directory-based-edge-blocking?redirectedfrom=MSDN)) | Good signal, but see the next row |
| Microsoft 365 (shared sending IPs, internal relay, hybrid) | DBEB can reject at end of DATA instead of RCPT TO when the sending IP is shared across tenants, so an unknown address can get `250` at RCPT TO ([Microsoft Tech Community](https://techcommunity.microsoft.com/discussions/exchange_general/weird-behavior-of-exchange-online-for-none-existing-email-address/3636225)). Domains in internal-relay mode or with MX not pointed at Microsoft do not get DBEB ([Microsoft](https://learn.microsoft.com/en-us/exchange/mail-flow-best-practices/use-directory-based-edge-blocking?redirectedfrom=MSDN)) | This is the main reason M365 results are inconsistent between verifiers |
| Google Workspace and Gmail | Clear `550 5.1.1` and `550 5.2.1` codes; strict on PTR and IP reputation ([Google](https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes?hl=en)). Acceptance at RCPT TO "does not prove Gmail accepted the message" ([Suped](https://www.suped.com/learn/email-deliverability/can-gmail-give-false-positive-smtp-bounce-responses)) | Good signal from a clean IP; poor from a burned IP |
| Secure email gateways (Proofpoint, Mimecast, Barracuda) | Many "accept every recipient at the edge and decide later" because they hold no synced directory and do not want to reveal valid addresses ([LeadMagic](https://leadmagic.io/blog/enterprise-catch-all-security-gateways)) | Looks catch-all; needs non-SMTP evidence |
| Yahoo, AOL and other large consumer hosts | Practitioners report probes that always accept or always defer; one builder lists Google, Microsoft and AOL as often returning `252` for everything ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00), [dev.to](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn)) | Prospeo estimates 5-15% false valids on Yahoo-family domains because of anti-enumeration acceptance (Prospeo, a vendor estimate). Treat a 250 there as weak evidence; consumer addresses matter little for B2B prospecting |
| Apple iCloud (icloud.com, me.com, mac.com) | A verifier vendor says iCloud rejects unknown addresses on all three domains and is not catch-all (BounceZero, vendor claim; Apple publishes nothing on this) | Probably a usable signal; confirm with your own canary addresses |
| Mimecast | Admins choose one of six recipient-validation modes per domain, from accepting all inbound mail to accepting only valid directory users or acting as a backup MX (Mimecast support) | The same gateway can look catch-all on one domain and honest on another, so learn behaviour per domain, not per vendor |
| Proofpoint Essentials | SMTP Discovery asks the customer's own mail server about each recipient and rejects the message if that server says the user does not exist; it is switched off when LDAP or Azure directory sync is on (Proofpoint help). The page does not say whether the rejection comes at RCPT TO | Answers are only as honest as the server behind the gateway; Proofpoint enterprise products may differ |
| Barracuda Email Security Gateway | Verifies recipients either by LDAP or by asking the Exchange server behind it, which answers 550 5.5.1 User unknown during the SMTP session when recipient filtering is on; turning on LDAP verification turns off the SMTP check (Barracuda Campus) | Honest or accept-all depending on the customer's settings; learn per domain |
| Google Workspace with catch-all routing | Admins can add a routing rule that sends mail for non-existent and inactive accounts to a catch-all mailbox (Google Workspace Admin Help) | A Google domain can be accept-all, and a departed employee's address can keep accepting mail, so always run the random-address test, even on Google |

ZeroBounce claims provider-specific work cut its monthly catch-all results for Microsoft 365 from about 6 million to under 1,000, and for Proofpoint from about 12 million to under 100,000 ([ZeroBounce](https://www.zerobounce.net/catch-all-emails)). That is a vendor claim, but it shows the scale of gain from provider-aware logic.

### 2.6 Catch-all (accept-all): the hard problem

Detection is simple: probe a random local part such as `x7k2q9zz@domain`; a `250` means accept-all ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)). There is no SMTP flag that announces it ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics)). Resolving the address behind it is the real work.

How big the problem is: Hunter found 38% of domains accept-all in a sample of 2,572 addresses; Tomba estimates 15-25% of B2B domains and Prospeo 15-28%, rising with company size (both unsourced) ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all), [Tomba](https://tomba.io/blog/email-address-formats), [Prospeo](https://prospeo.io/s/email-permutation)). Large enterprises, often the most valuable targets, are the most likely to be catch-all.

Why it matters: in Hunter's test, 100 accept-all addresses bounced at 27% against 1% for 100 valid ones ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)).

How vendors score them:

- **Web evidence.** Hunter's score reflects the number and freshness of public sources for that exact address; 85-100% is treated as valid ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)).
- **Network and engagement data.** Apollo uses its contributor network, connected inboxes, CRMs and delivery and bounce statistics alongside SMTP ([Apollo](https://knowledge.apollo.io/hc/en-us/articles/10826699994381-How-Apollo-Verifies-Emails)). ZeroBounce adds a 0-10 activity score but says it does not confirm catch-all validity ([ZeroBounce](https://www.zerobounce.net/catch-all-emails)).
- **Proprietary multi-signal resolvers.** BounceBan claims reliable verdicts on at least 83% of accept-all and gateway-protected addresses at 97%+ accuracy, with the rest marked risky ([BounceBan](https://bounceban.tawk.help/article/verifying-accept-all-emails)); LeadMagic, ZeroBounce Verify+ and DeBounce sell similar passes ([LeadMagic](https://leadmagic.io/blog/email-verifier-catch-all-risky-unknown-exposed)). None publishes its signals. One known weakness: some resolvers assume the person still works at the domain, so a departed employee's address can be called deliverable ([LeadMagic](https://leadmagic.io/blog/email-verifier-catch-all-risky-unknown-exposed)).
- **Account-existence checks.** RevenueBase says it does not run SMTP at all and instead confirms the account exists on the domain ([RevenueBase](https://revenuebase.ai/blog/catch-all-isnt-a-mailbox-status-its-a-verifiers-we-dont-know)). It does not say how; some techniques of this kind query provider sign-in or directory endpoints, which may breach those providers' terms. Get legal advice before building anything like it.

A defensible catch-all score you can build: pattern confidence for the domain (section 1.3) multiplied by evidence that this exact address exists (web sightings, your own delivered sends, customer feedback), with a penalty if the person's employment at the company is not recently confirmed. Hunter's advice is to keep low-confidence accept-all addresses to about 2-5% of a list ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)).

### 2.7 Spam traps

Spamhaus describes seven kinds: pristine, seeded, typo-domain, dead address, dead domain, live traps and registration (role) addresses, and says trap owners do not disclose them ([Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/spamtraps-fix-the-problem-not-the-symptom/)). No verifier can reliably detect a pristine trap, which often sits on a wildcard domain and looks exactly like a catch-all. The practical defences are: never keep addresses you cannot tie to a real person, avoid addresses seen only in page source (seeded traps target scrapers), drop typo domains, and re-verify old addresses because dead addresses get recycled. ZeroBounce sells `spamtrap` and `possible_trap` labels ([ZeroBounce](https://www.zerobounce.net/docs/email-validation-api-quickstart/v2-status-codes)); treat them as heuristics.

### 2.8 Result categories

Vendors use similar words for different things. MillionVerifier's "risky" covers both catch-all and unknown, ZeroBounce keeps them separate, and Kickbox and Bouncer fold disposable addresses into "risky" ([LeadMagic](https://leadmagic.io/blog/email-verifier-catch-all-risky-unknown-exposed)). ZeroBounce's taxonomy is the most detailed public example: `valid`, `invalid`, `catch-all`, `spamtrap`, `abuse`, `do_not_mail` and `unknown`, each with sub-statuses such as `mailbox_not_found`, `greylisted`, `role_based` and `disposable` ([ZeroBounce](https://www.zerobounce.net/docs/email-validation-api-quickstart/v2-status-codes)).

Recommended for your system: return a **status** and a **confidence score** and the **reasons** behind both.

| Status | When |
| --- | --- |
| valid | Non-catch-all server accepted, or catch-all resolved with strong evidence |
| invalid | Hard 5.1.x / 5.4.1 rejection, null MX, no mail host, bad syntax |
| accept\_all | Catch-all with confidence below your send threshold |
| risky | Role, disposable, full mailbox, possible trap |
| unknown | Timeouts, greylisting not yet resolved, blocked probes; do not bill for these (LeadMagic does not, [LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics)) |

### 2.9 Caching and re-verification

- Lists decay: ZeroBounce says about a quarter of a list decays in a year ([ZeroBounce](https://www.zerobounce.net/catch-all-emails)); Prospeo cites at least 23% a year ([Prospeo](https://prospeo.io/s/email-permutation)).
- One builder caches SMTP results for 7 days and re-probes on a cache miss, on any user-reported bounce, and daily for the most-requested addresses ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)).
- A reasonable policy: domain facts (MX, provider, catch-all flag) for 7 to 30 days; mailbox verdicts for 7 to 30 days for valid and up to 90 days for invalid; always re-verify within a few days of a send; and update instantly from bounce feedback.

### 2.10 Learning from real bounces and auto-replies

A real send is the only ground truth: every verdict, pattern weight and catch-all score should move when your customers' mail bounces, gets a reply or gets an auto-reply. To get this data, customers connect their sending platform's webhooks or their inboxes, as Apollo does with connected inboxes ([Apollo](https://knowledge.apollo.io/hc/en-us/articles/10826699994381-How-Apollo-Verifies-Emails)).

Classify bounces by the enhanced status code. RFC 3463 defines class 5 as a permanent failure, class 4 as a persistent transient failure where a later send may work, `X.1.1` as "the mailbox specified in the address does not exist" and `X.2.2` as a full mailbox, which should be treated as transient ([RFC 3463](https://datatracker.ietf.org/doc/html/rfc3463)). Sending platforms add their own labels; Amazon SES, for example, reports Permanent (General, NoEmail, Suppressed), Transient (General, MailboxFull, MessageTooLarge, ContentRejected, AttachmentRejected) and Undetermined, with the DSN's diagnostic code, status and action per recipient ([AWS](https://docs.aws.amazon.com/ses/latest/dg/event-publishing-retrieving-sns-contents.html)).

| Event | Effect on the address | Effect on the domain |
| --- | --- | --- |
| Hard bounce, `5.1.1` or NoEmail | Invalid; suppress for the whole platform | Lower the weight of the pattern it came from |
| Hard bounce, `5.7.x` policy | Unknown, not invalid: the sender was refused | None; check the sender's reputation instead |
| Mailbox full, `4.2.2` / `5.2.2` | Keep; re-check later | None |
| Content or attachment rejected | No change: the message was the problem | None |
| Reply from the person | Valid, highest confidence | Raise the pattern's weight |
| Auto-reply saying the person left | Mark as left; suppress | Keep the pattern: the address existed |
| Auto-reply naming a replacement | New person to research, not a verified address | None |
| Delivered, no reply, catch-all domain | Weak evidence only: a catch-all accepts and may discard silently | None |

When classifying auto-replies, check for departure language ("no longer with", "has left") before out-of-office, extract any return date and named replacement, and send short or ambiguous replies to a person ([Explorium](https://www.explorium.ai/blog/data-for-gtm/how-to-handle-ooo-and-job-change-replies-in-ai-outbound-2026-for-outbound-teams/)). The last table row is our reasoning: no source measures how often catch-alls discard mail without a bounce.

### 2.11 Retry and failure policy

The rule that keeps a verifier honest: only a permanent answer about the mailbox makes an address invalid. Everything else is unknown until a retry settles it, and a retry that keeps failing stays unknown rather than turning into invalid.

RFC 6647, the greylisting standard, says greylisting keys on the connecting IP, the MAIL FROM and the first RCPT TO; the delay before a retry passes "SHOULD be from one minute to 24 hours" by default; and a retry after that window counts as a new attempt. It names 421 and 450 as the reasonable reply codes, and notes that greylisting can also happen at DATA, after the body, which a probe that never sends DATA cannot see ([RFC 6647](https://www.rfc-editor.org/rfc/rfc6647.html)). Because the triplet includes your MAIL FROM, keep the same sender and the same IP across retries, or every retry is a first contact.

| Answer | Class | Retry? | Final verdict if it never clears |
| --- | --- | --- | --- |
| 550 / 551 / 553 with 5.1.x, or 5.4.1 from Microsoft | Permanent, about the mailbox | No | invalid |
| 552 / 452, or 4.2.2 / 5.2.2 mailbox full | About the mailbox, but transient | Once after a day | risky (exists but not receiving) |
| 5.2.1 account disabled | Permanent, about the mailbox | No | invalid (disabled) |
| 450 / 451 / 421 greylisting or busy server | Temporary | Yes: same IP and sender, first retry after 5 to 15 minutes, then backoff, give up after about 24 hours | unknown |
| 4.7.x / 5.7.x policy or reputation block | About you, not the mailbox | Not from the same IP until the cause is fixed; never rotate to evade | unknown |
| Timeout, refused connection, tarpit | About the network or you | Once or twice, then cool off on that domain | unknown |
| 250 to the random address | Catch-all | No probe retry helps | accept\_all, then evidence scoring (section 2.6) |

The 5-15 minute first retry and 24-hour cut-off are our choices inside RFC 6647's window, not a standard. Store every attempt in the verification history, and record per domain whether it greylists, so the scheduler waits before the first probe next time (section 2.4).

### 2.12 Confidence calibration

A confidence score is only useful if 90 means about 90 in 100 such addresses accept mail. No vendor we read publishes that link. Emailable's 0-100 score maps 80-100 to deliverable, 1-79 to risky and 0 to undeliverable, but its page gives no measured bounce rate per band ([Emailable](https://emailable.com/docs/email-verification/email-verification-results/score/)). Hunter says 90-95% and above has "a high chance" of delivery and that "a high score does not guarantee deliverability" ([Hunter](https://help.hunter.io/using-hunter/email-verifier-and-confidence-score)).

The only per-status bounce figures we found come from practitioners. One sent to 4,000 contacts from a new domain and saw hard bounces of 1.8% for valid, 8.9% for role, 14.3% for accept-all, 31.2% for unknown and 99.1% for invalid; the author calls them directional and does not give bucket sizes ([dev.to](https://dev.to/zackrag/email-verification-status-codes-decoded-what-risky-unknown-and-accept-all-actually-mean-across-10dc)). Hunter's own test of 100 addresses each found 27% for accept-all and 1% for valid (section 2.6). Both say the same thing: the status alone already separates risk by more than ten times, and a calibrated score has to beat that.

How to calibrate yours (method from standard practice; thresholds are ours):

1. **Define the target.** The score is the probability that the address accepts mail at the next send. Label 1 for a reply or a delivered message with no bounce after 72 hours on a non-catch-all domain, 0 for a hard bounce (section 2.10). Leave delivered-but-silent catch-all sends out of the label set, because a catch-all can discard mail without bouncing.
2. **Plot a reliability curve.** Bin predictions and plot the observed share that delivered against the mean predicted score; a calibrated model sits on the diagonal ([scikit-learn](https://scikit-learn.org/stable/modules/calibration)).
3. **Fit a calibrator.** Isotonic regression when a segment has more than about 1,000 labelled outcomes, sigmoid (Platt) scaling below that, because isotonic overfits small sets ([scikit-learn](https://scikit-learn.org/stable/modules/calibration)).
4. **Calibrate per segment.** Fit separately for Google, Microsoft 365, gateways, other hosts and catch-all domains, since the same raw signals mean different things on each (section 2.5).
5. **Publish thresholds as promises.** For example, "valid" means a measured hard-bounce rate of 2% or less in the last 90 days, and "accept\_all, score 85+" means 5% or less. Re-fit monthly and alert when a segment drifts.

The sample sizes in section 6.7 apply: about 1,118 outcomes per segment to know a rate within one point.

### 2.13 Reading verifier benchmarks

Every public verifier benchmark we found is run by a company that sells verification or contact data. The useful ones publish their method and data; the rest are marketing round-ups.

| Study | Method | What it shows | Limits |
| --- | --- | --- | --- |
| Anymail Finder, published September 1, 2026 | 8,000 catch-all and greylisted addresses, 2,000 each on Google Workspace, Microsoft 365, Mimecast and Proofpoint; delivery-tested only the 663 where tools disagreed | Verdict rate on hard addresses: Anymail Finder 100%, BounceBan 99.8%, ZeroBounce 97.7%, MillionVerifier 40.4%, NeverBounce 4.4%. Correct on the 663: 81.3%, 73.6%, 60.6%, 18.9% and 3.0% | Sample drawn from the publisher's own results; cases where all five agreed were never tested, so errors are floors; only 45 Proofpoint and 115 Google cases; acceptance, not inbox, was measured ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)) |
| FullEnrich, 2024 | 10,000 emails from 25 countries, really sent; 19.5% bounced | Bounce rate among each tool's "valid": 3.2% (Icypeas) to 13.0% (CaptainVerify); stacking three verifiers cut it to 1.3% | Emails came from the publisher's own finders; its own verifier is not tested; bounce classification not described ([FullEnrich](https://fullenrich.com/email-verifier-comparison)) |
| Marketing round-ups (for example Instantly, January 2026) | None stated | Repeats vendors' own accuracy claims of 97-99% | No sample, no ground truth; written by a competing vendor ([Instantly](https://instantly.ai/blog/2026-email-verification-benchmark-accuracy-scores-for-8-top-tools/)) |

What the honest studies agree on: on easy addresses every verifier looks good; the whole difference sits in catch-all, gateway and greylisted domains; and a tool can look accurate simply by refusing to answer (NeverBounce above). So always report two numbers together: the share of addresses given a definite verdict, and the error rate within that share.

To run your own: take a stratified sample by provider class from your real traffic, run every candidate verifier on it at the same time, then send through a customer's consenting, warmed sending account (never your probing IPs) to the addresses where verdicts disagree plus a random slice of those where they agree, so shared errors are measured too. Publish verdict rate, false-valid rate and false-invalid rate per provider class, with the sample sizes from section 6.7.

### 2.14 Bulk and real-time verification API

NeverBounce's bulk API shows the common shape: create a job from a file URL or from records in the request, keep the returned job ID, poll a status endpoint that reports `percent_complete` and running counts of valid, invalid and catch-all (every 5-10 seconds is acceptable for lists under 50,000), then download a CSV once the status is `complete`. That page documents no callback; billing starts as soon as the list is submitted ([NeverBounce](https://developers.neverbounce.com/docs/verifying-a-list)).

What to build, beyond the general API shape in section 3.6 (our recommendations):

- **Real-time endpoint with a time budget.** Answer from cache at once; otherwise probe for up to a few seconds and, if greylisting or a slow server gets in the way, return `unknown` with a `retry_after` and a job ID rather than holding the connection. Sign-up forms need a fast answer more than a perfect one.
- **Bulk jobs.** Normalise and deduplicate on upload, group by domain so the catch-all test and MX lookup run once per domain, and show counts and an estimated cost before the job starts, so nobody is billed for duplicates.
- **Partial results.** Let customers page through finished rows while greylisted and slow domains are still retrying (section 2.11), and mark each row final or pending.
- **Webhooks.** Signed payloads, retries with backoff, and events for job finished and for a row whose verdict changes later because of a retry or bounce feedback.
- **Every row** carries status, sub-status, score, reasons, provider class, verified-at time and whether it came from cache (section 2.8).
- **Billing.** Do not charge for unknown; LeadMagic does not, and Hunter does not charge for blocked checks ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics), [Hunter](https://help.hunter.io/using-hunter/email-verifier-and-confidence-score)).
- **Retention.** Delete uploaded lists and results after a set period unless the customer keeps them, and keep only your own verdict history, which section 4 needs for audit.

## 3. Infrastructure: identity, pacing and reputation

Your probing IPs are the product: once Google or a gateway marks them low-reputation, every answer from that receiver becomes unknown or wrong. Build for a small, honest, well-identified footprint that probes slowly per domain, not for raw throughput.

### 3.1 Network identity

- **Port 25 egress.** Most clouds block it by default. AWS blocks outbound port 25 on all EC2 and Lambda interfaces and removes it only on a written use-case request, per Region, with optional rDNS setup ([AWS](https://repost.aws/knowledge-center/ec2-port-25-throttle)). Plan for dedicated servers or a hosting provider that allows SMTP, and expect cloud IP ranges to be distrusted by receivers ([AWS](https://repost.aws/knowledge-center/ec2-port-25-throttle)).
- **PTR / rDNS.** Every probing IP needs a PTR record whose forward and reverse DNS match. Gmail rejects mail from IPs with no PTR (`550 5.7.25`) and requires matching forward and reverse DNS for bulk senders ([Google errors](https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes?hl=en), [Google sender guidelines](https://support.google.com/a/answer/14229414?hl=ense)).
- **HELO / EHLO.** Use the PTR hostname. Mismatched or generic HELO names are a spam signal ([dev.to](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn)).
- **MAIL FROM domain.** A real, separate domain you own with SPF, DKIM and DMARC published, distinct from your product domain so a block does not hit your company mail ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)).
- **Be identifiable.** Spamhaus advises verifiers to identify themselves through domain, IPs, WHOIS, PTR, SPF and DMARC, to use one domain and a small contiguous static IP range, and to contact postmasters rather than evade blocks ([Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/on-the-dubious-merits-of-email-verification-services)).

### 3.2 Proxies and IP rotation: where the sources disagree

The open-source Reacher verifier supports SOCKS5 proxies and recommends SMTP proxy services at higher volume ([Reacher](https://github.com/reacherhq/check-if-email-exists)), and one builder rotates sender IPs ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)). Spamhaus calls many poorly identified IPs and domains, and changing them to evade blocks, "snowshoe-style" behaviour that leads to stronger blocking ([Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/on-the-dubious-merits-of-email-verification-services)).

Recommendation: spread load across a modest pool of identified, static IPs that you own or lease long-term, and never rotate to escape a block. Residential or anonymous proxies are the risky practice here: they hide your identity, may carry other people's bad reputation, and are exactly what Spamhaus describes as evasion.

### 3.3 Pacing, concurrency and queues

- **Per-domain rate limit** is the key control, not global concurrency. One builder never probes a domain more than once a minute ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)). Larger providers (Google, Microsoft) can take more, but on their terms; back off on `421 4.7.28` or `450 4.2.1` rate-limit codes ([Google errors](https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes?hl=en)).
- **Queue by domain.** Put jobs in a per-domain queue with a token bucket; group candidates for the same domain onto one connection; run the catch-all test once per domain and cache it.
- **Never verify inline.** Checks can take seconds or longer, so verify asynchronously or from cache ([dev.to](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn)). A synchronous API can still answer fast by returning cached results; one builder reports p50 under 800 ms this way ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)).
- **Retries.** Retry 4xx with exponential backoff (for example 3 attempts over about an hour); do not retry hard 5xx; do not retry on gateway-fronted domains where retries rarely change the answer ([Findmemail](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00), [LeadMagic](https://leadmagic.io/blog/enterprise-catch-all-security-gateways)).
- **Timeouts.** Set connect and per-command timeouts (for example 10 to 30 seconds) and treat tarpit-like delays as a domain property to remember.

### 3.4 Monitoring and blocklist hygiene

- Watch each IP's share of 4.7.x / 5.7.x policy responses per provider; a rise is the earliest sign of reputation damage.
- Check your IPs and domains against major blocklists daily and register for postmaster feedback where providers offer it.
- Keep a canary set of known-valid and known-invalid addresses per major provider and re-probe it hourly; if a known-invalid starts returning `250`, that receiver is now hiding the truth from you.

**Which lists and feeds matter.** Spamhaus runs the lists most receivers consult: the SBL (malicious network ranges), XBL (compromised IPs), PBL (IPs that should not send mail at all), CSS (spam-sending IPs), the DBL (low-reputation domains), and ZEN, which combines PBL, SBL and XBL. Receivers check the IP lists at connection time and the DBL during content filtering ([Spamhaus](https://www.spamhaus.org/dnsbl-overview/)). Spamhaus's free Data Query Service is "for non-commercial users only", so a verification business needs a paid feed for its own lookups ([Spamhaus Technology](https://www.spamhaus.com/data-access/free-data-query-service/)).

**Provider dashboards have changed.** Gmail retired the old Postmaster Tools, with its IP and domain reputation scores, on September 30, 2025; the newer dashboard focuses on compliance with sender requirements ([Twilio](https://www.twilio.com/en-us/blog/insights/gmail-postmaster-tools-changes)). Microsoft moved SNDS to a new portal on June 8, 2026, made automated links expire after 30 days, and removed trap-hit counts from its data report on July 22, 2026 ([Postmastery](https://www.postmastery.com/the-first-big-snds-update-in-years-what-changed-and-why-it-matters/)). These dashboards report on mail you send, so they help your customers' sending domains more than your probing IPs, which send no messages. For the probing IPs, your own per-provider rate of policy replies and the canary set above are the real early warnings.

**How receivers see probing.** Spamhaus's stated position is that probing servers that have switched off VRFY and EXPN is an "attempted breach of the receiver's security policies" that "may be considered a hostile act", and that evading blocks by changing IPs or domains brings stronger blocks ([Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/on-the-dubious-merits-of-email-verification-services)). That is the cost every SMTP verifier carries, and it is why identification, slow per-domain pacing and contacting postmasters when blocked (section 3.1) are the only sustainable way to run it.

### 3.5 Cost per check

Published market prices set your ceiling. LeadMagic charges about $0.0018 to $0.005 per validation and does not bill unknowns ([LeadMagic](https://leadmagic.io/blog/smtp-email-verification-mechanics)); other verifier prices are in section 5. Your own marginal cost is mostly fixed infrastructure (servers with port 25, IPs, DNS resolvers) plus engineering time to maintain provider logic, so the economics favour building only once volume is in the millions of checks a month. This is our reasoning, not a sourced figure.

### 3.6 Tech stack, API design and abuse controls

The stack matters less than per-domain control and an append-only record of every verdict. The choices below are our recommendations; the one public reference is Reacher, written in Rust under the MIT licence, whose monorepo now holds the backend and includes RabbitMQ and SQS integrations ([Reacher](https://github.com/reacherhq/check-if-email-exists)). Its older standalone backend kept the bulk task queue in its database with tunable task concurrency, and was archived on December 14, 2024 ([Reacher backend](https://github.com/reacherhq/backend)).

| Component | Recommendation | Why |
| --- | --- | --- |
| Probe workers | Rust or Go, one worker pool per probing IP | Many slow, mostly idle SMTP connections; cheap concurrency |
| Job queue | RabbitMQ or SQS, routed by domain | Lets one domain's queue stall on greylisting without blocking others |
| Rate limits | Token buckets in Redis, keyed by domain and by IP and provider | Enforces the per-domain pacing in section 3.3 across all workers |
| Main store | Postgres: entities, evidence, append-only verification history partitioned by month | Lineage and audit (section 4) need history, not just the latest verdict |
| DNS | Your own caching resolver | Public resolvers rate-limit bulk MX lookups; you also want consistent answers and TTLs |
| Crawl data | Start from Common Crawl, then add your own focused crawler | The August 2026 archive holds 2.14 billion pages from 33.1 million registered domains ([Common Crawl](https://commoncrawl.org/blog/august-2026-crawl-archive-now-available)) |
| Raw pages and logs | Object storage | Cheap; needed to re-derive evidence after a parser fix |

**API shape.** Offer a single lookup that answers at once from cache and otherwise returns a job ID and calls a webhook when done; a bulk endpoint for uploaded lists; idempotency keys so retries are not billed twice; and in every result the status, confidence, reasons, evidence sources and verified-at time (section 2.8). Charge only for valid results (section 5.4).

**Cost model.** Track cost per valid email: infrastructure plus probing IPs, third-party finder and resolver calls, and crawl costs, divided by valid emails returned, broken down by provider class and by waterfall source. This shows where each extra point of coverage starts costing more than it earns.

**Abuse controls.** Know your customers before giving bulk access, cap volume per customer, keep audit logs, and refuse uploads that look like list-washing (very high invalid or trap rates), which Spamhaus names as the abusive use of verification ([Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/on-the-dubious-merits-of-email-verification-services)).

**Enterprise readiness.** Large buyers usually ask for a security audit report (SOC 2 Type II or ISO 27001), single sign-on, role-based access, encryption at rest, audit logs and a choice of data region. This list is our judgement of what procurement reviews commonly ask, not a sourced requirement; check it against your first enterprise prospects' questionnaires.

## 4. Legal and ethics

A work email tied to a named person is personal data in the EU and UK, so a finder that builds such records needs a lawful basis, transparency, retention limits and opt-out handling from day one. This section summarises regulators' guidance; it is not legal advice.

| Regime | What it requires | Key point for a finder |
| --- | --- | --- |
| EU GDPR | Lawful basis (usually legitimate interests, with a three-part test), transparency, retention limits, access and objection rights | Collecting contacts people hid from the public is unlawful; renewing retention on every update is not allowed; people must be told, in their language, where data came from ([CNIL, KASPR](https://www.cnil.fr/en/data-scraping-kaspr-fined-eu240000)) |
| UK PECR + UK GDPR | Corporate subscribers can get B2B email without prior consent, but you must identify yourself and give an opt-out; sole traders and some partnerships count as individuals; UK GDPR still applies to named people at work ([ICO](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/)) | Individuals have an absolute right to object to direct marketing; keep objectors on a suppression list rather than deleting them ([ICO](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/)) |
| US CAN-SPAM | Accurate headers and subject lines, a postal address, a working opt-out honoured within 10 business days; B2B email is not exempt ([FTC](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)) | Penalties up to $53,088 per violating email (2024 figure); both the sender and the promoted company can be liable ([FTC](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)) |
| Canada CASL | Consent required; implied consent by "conspicuous publication" only if the address is published, carries no statement refusing messages, and the message relates to the person's business role ([CRTC](https://crtc.gc.ca/eng/com500/guide.htm)) | The sender must prove the conditions, so keep evidence of where each address was published ([CRTC](https://crtc.gc.ca/eng/com500/guide.htm)) |

### 4.1 The KASPR case is the template for what not to do

In December 2024 the French regulator fined KASPR €240,000. Its Chrome extension pulled LinkedIn contact details into a database of about 160 million contacts. The CNIL found four breaches: no lawful basis for contacts whose visibility was limited to connections; retention of five years that restarted on every update; notification starting four years late, by an English-only email; and answering access requests with only "publicly accessible sources" ([CNIL](https://www.cnil.fr/en/data-scraping-kaspr-fined-eu240000)).

### 4.2 Design requirements that follow

- **Source lineage on every field.** Store where and when each email and name was seen, so you can answer access requests specifically (the KASPR access breach).
- **Respect visibility and terms.** Do not collect what people restricted, and do not scrape platforms whose terms forbid it.
- **Fixed retention.** Expire unverified records on a fixed clock that does not reset on every refresh.
- **Article 14 notices.** When you collect data not provided by the person, plan how and when you inform them, in a language they understand ([CNIL](https://www.cnil.fr/en/data-scraping-kaspr-fined-eu240000)).
- **Global suppression.** One opt-out removes the person from your database and every customer export, and stays as a suppression hash so they are not re-collected ([ICO](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/)).
- **Legitimate-interest assessment** documented per use case, and a customer contract that passes CAN-SPAM, PECR and CASL duties to senders.
- **Ethical lines.** Do not offer list-washing or spam-trap removal; Spamhaus names these as the abusive uses of verification and advises turning away clients who ask for them ([Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/on-the-dubious-merits-of-email-verification-services)). Do not probe at volumes or in ways that hide your identity (section 3.2).

### 4.3 Compliance operations

Policies only count if a team runs them, so plan these processes before launch:

- **Access, erasure and objection requests.** Under GDPR you must respond within one month, extendable by two further months for complex requests if you tell the person within the first month; an objection to direct marketing must end that processing immediately, with no reasons needed ([EDPB](https://www.edpb.europa.eu/sme-data-protection-guide/respect-individuals-rights_en)). Build intake, identity checks, an export of the person's fields with their sources, and deletion that reaches every customer export while keeping the suppression hash.
- **California's DROP platform.** If you sell data about California residents, you are likely a data broker that must register. From August 1, 2026, registered brokers must download the state's consumer deletion lists at least every 45 days and report each request's status within 45 days; from January 1, 2027 they must process deletion requests within 30 days ([CalPrivacy](https://privacy.ca.gov/drop-for-data-brokers/process-drop-requests/)).
- **Bangladesh's Personal Data Protection Ordinance 2025.** This matters if you build or run the system from Bangladesh. The cabinet approved it on October 9, 2025, it was gazetted in early November 2025, and an amendment on February 5, 2026 replaced prison terms with fines for some offences ([Prothom Alo](https://en.prothomalo.com/bangladesh/government/teeopu4dfv), [Daily Sun](https://www.daily-sun.com/bangladesh/856282/personal-data-protection-ordinance-reissued-after-amendment)). News summaries describe it as consent-based with exceptions, covering processing in Bangladesh and Bangladeshi citizens' data handled abroad, limiting transfers abroad to places with equivalent protection, with fines up to BDT 20 lakh and some sections starting 18 months after gazette ([The Daily Star](https://www.thedailystar.net/tech-startup/news/bangladeshs-personal-data-protection-ordinance-2025-key-takeaways-4015401)). A consent-first law sits awkwardly with collecting prospect data from the web, so get local legal advice on it; we read news summaries, not the ordinance text.
- **Contracts with your data sources.** Every finder in your waterfall receives names and domains of real people, so each needs a data processing agreement and a place on your list of sub-processors.
- **Records.** Keep a record of processing, a legitimate-interest assessment per use case (section 4.2) and the retention schedule, and review them when you add a data source.

## 5. Competitors

The market splits into three models: databases that store emails (ZoomInfo, Apollo, Lusha, RocketReach), live finders that generate and verify on request (Anymail Finder, Findymail, Icypeas, LeadMagic), and pure verifiers (ZeroBounce, NeverBounce, MillionVerifier and others). The winners in recent tests combine live verification with catch-all resolution and bill only for valid results.

All benchmarks below are run by vendors who compete in them, so treat every number as a claim. They still agree on one point: catch-all handling separates the leaders from the rest.

### 5.1 Finders and data platforms

Benchmark columns come from Anymail Finder's June 2026 test of 5,000 decision-makers in the US, UK, France and Germany, scored by third-party verifiers rather than live sends; Anymail Finder sells one of the tools and ranks first on precision-adjusted coverage ([Anymail Finder benchmark](https://anymailfinder.com/email-finder-benchmark)). Prices are the plans that test used ([Anymail Finder](https://anymailfinder.com/blog/best-email-finder-tools)) unless another source is linked.

| Vendor | How it finds and verifies | Coverage / accuracy in that test | Catch-all handling | Pricing | Known weaknesses |
| --- | --- | --- | --- | --- | --- |
| [Hunter](https://hunter.io/transparency/ai) | Crawls public pages, infers the domain pattern with a confidence score, SMTP-verifies every address | 57.6% / 86.1% | Scores accept-all by number and freshness of web sources ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)) | $149 for 5,000 credits; charges for catch-all results | Low coverage and 9.3% false positives in this test |
| [Apollo](https://knowledge.apollo.io/hc/en-us/articles/10826699994381-How-Apollo-Verifies-Emails) | Database; 7-step process using contributor network, crawling, third-party data, connected inboxes and bounce data | 68.1% / 91.3% | Says it separates valid and invalid on catch-all domains; users can filter catch-alls | $109 for 5,000 credits | Claims 91% accuracy itself; credit refund if a verified email bounces within 30 days |
| [ZoomInfo](https://pipeline.zoominfo.com/sales/data-demystified-email-accuracy-verification) | Contributory network (200,000+ members share email signatures and contacts for free access), surveys, 300+ researchers, NeverBounce verification | Not tested | Uses real send-and-bounce attempts for catch-alls; estimates about 30% of B2B domains are catch-all | Enterprise contracts | Contributory data model raises consent questions ([ZoomInfo Lite](https://www.zoominfo.com/b2b/community-edition-data)) |
| [Lusha](https://prospeo.io/s/lusha-vs-rocketreach) | Database; sourcing not documented publicly | Not tested | Not documented | About $29 per user a month for 480 credits; 1 credit per email | Reported accuracy drops outside North America and Europe (forum-sourced) |
| [RocketReach](https://prospeo.io/s/lusha-vs-rocketreach) | Database plus a community data programme | Not tested | Not documented | $80 to $300 per user a month | Trustpilot 1.2/5 over billing and cancellation complaints (per a competitor's page) |
| [Clearbit](https://clearbit.com/blog/the-future-of-clearbits-free-tools) | Now part of HubSpot as Breeze Intelligence | Not tested | Not documented | Inside HubSpot | Free tools sunset April 30, 2025; logo API December 1, 2025 |
| Snov.io | Database-first sales suite | 46.1% / 75.3% | Charges for unverifiable results | $99 for 5,000 credits | 15.2% false positives |
| Voila Norbert | Simple lookup and verify | 41.3% / 75.4% | Charges for all results | $99 for 5,000 credits | Lowest coverage; cancellation by emailing support |
| FindThatLead | Find, verify and send in one tool | 45.7% / 66.3% | Not stated | $99 a month | 23.2% false positives; slowest bulk run |
| Prospeo | Leans on a stored database | 45.2% / 92.5% | Not stated | $99 for 5,000; pays only for valid | Inconsistent results across runs (per the test) |
| Findymail | Live finder with verification | 70.9% / 95.6% | Resolves 70.6% of catch-all contacts | $99 for 5,000; pays only for valid | One file at a time |
| [LeadMagic](https://leadmagic.io/blog/enterprise-catch-all-security-gateways) | Finder plus verifier with gateway detection | Not in this test | Catch-all validation in the same call; unknowns free | 1 credit per found email; validation about $0.0018 to $0.005 | Does not disclose its catch-all signals |
| Icypeas | Precision-first finder | 49.0% / 99.1% | Not stated | $39 for 4,000 credits | Low coverage on hard contacts; its own benchmark claims 79% find rate and 1.33% bounce ([Icypeas](https://www.icypeas.com/product/benchmark-email-finders)) |
| Anymail Finder | Verify-before-return live finder | 86.4% / 98.9% | Resolves 90.3% of catch-all contacts | $149 for 5,000; pays only for valid | Ran the benchmark it wins; not a prospecting database |
| FullEnrich (waterfall) | Cascades through many finders | 87.1% / 95.7% | Resolves 91.6% of catch-all contacts | Not covered | Higher false positives than the best single source |

### 5.2 Verifiers

| Vendor | Price per 10,000 | Catch-all handling | Evidence on accuracy | Notes |
| --- | --- | --- | --- | --- |
| [ZeroBounce](https://www.zerobounce.net/docs/email-validation-api-quickstart/v2-status-codes) | about $80 ([Nerdbot](https://nerdbot.com/2026/08/25/7-best-bulk-email-verification-tools-in-2026-price-at-10000-volume-compared/)) | Separate catch-all status; Verify+ resolves eligible catch-alls; 0-10 activity score | 60.6% correct on 663 contested catch-all and greylisted cases, with 57 false valids on Mimecast ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)); 10.1% bounce on "valid" in FullEnrich's send test ([FullEnrich](https://fullenrich.com/email-verifier-comparison)) | Richest status taxonomy, spam-trap and abuse labels |
| NeverBounce (owned by ZoomInfo) | about $50 | Binary catch-all flag | Gave no verdict on about 96% of 8,000 hard addresses ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)); 9.6% bounce on "valid" ([FullEnrich](https://fullenrich.com/email-verifier-comparison)) | Safe but leaves the hard cases unresolved |
| Kickbox | about $80 | Conservative; labels risky | 96.2% in a Sales.co test ([How to verify emails](https://howtoverifyemails.com/blog/email-verification-tools-compared/)) | Well-regarded developer API |
| Bouncer | about $60 | Binary | 11.2% bounce on "valid" ([FullEnrich](https://fullenrich.com/email-verifier-comparison)) | Processes data in the EU |
| MillionVerifier | about $37 | "Risky" covers catch-all and unknown | No verdict on about 60% of hard addresses ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)) | Cheapest at volume; money-back guarantee |
| Emailable | about $60 | Binary | 10.4% bounce on "valid" ([FullEnrich](https://fullenrich.com/email-verifier-comparison)) | Risky includes low-quality addresses |
| DeBounce | about $40 ([How to verify emails](https://howtoverifyemails.com/blog/email-verification-tools-compared/)) | Accept-all flag; separate catch-all validator | 9.9% bounce on "valid" ([FullEnrich](https://fullenrich.com/email-verifier-comparison)) | Low price, webhooks |
| Reoon | about $30 | Basic detection only | 95.0% in a Sales.co test | Slowest in that test, 2 requests a second |
| BounceBan | Not covered | Multi-signal resolver for accept-all and gateway domains | Claims verdicts on at least 83% at 97%+ accuracy ([BounceBan](https://bounceban.tawk.help/article/verifying-accept-all-emails)); 73.6% on contested cases ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)) | Used as the catch-all referee in Anymail Finder's finder test |

User-review evidence for verifiers is thin; the sources above are test results and vendor pages, not systematic review analysis.

### 5.3 Waterfall enrichment (the Clay pattern)

Clay's work email waterfall tries providers one at a time and stops at the first valid result. An optional free first step infers the address from the name and domain (default `first.last`) and stops if it validates. A validation provider checks each result, with strategies from Conservative (verified only) to Balanced (accepts catch-alls). A duplicate threshold stops the waterfall after the same invalid email appears from several providers. You pay only the provider that found the match ([Clay](https://university.clay.com/docs/work-email-waterfall)).

The benchmark shows the trade-off: the waterfall had the highest coverage (87.1%) but more false positives (4.0%) than the best single source (0.9%) ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)). Each extra provider adds both finds and errors, so every provider's output must pass your own verifier.

### 5.4 What to copy and what to avoid

- **Copy:** verify before returning; bill only for valid results and never for unknowns; resolve catch-alls with non-SMTP evidence; detect gateways from MX; learn from your customers' real bounces (Apollo, ZoomInfo).
- **Avoid:** charging for catch-all guesses (Hunter, Snov.io, Voila Norbert in the test); a single "risky" bucket that hides why; static databases with no re-verification; data collection users did not knowingly agree to (section 4).

## 6. Recommended architecture

Build a pipeline that resolves the domain, ranks a few candidates, verifies them with provider-aware logic, resolves catch-alls with evidence, and learns from every real bounce. The design below is our synthesis of the sources in sections 1 to 5, not a copy of any one vendor.

*Diagram: Only catch-all and gateway domains skip SMTP and need evidence scoring (finder and verifier pipeline · 8 stages, 1 decision)*

Every domain gets the same front half; only catch-all and gateway domains bypass SMTP, and every real bounce flows back into the domain's pattern data.

### 6.1 Pipeline stages

1. **Intake and normalisation.** Clean the name (section 1.5) and the domain; reject or flag personal-provider domains (gmail.com) if your product is B2B-only.
2. **Domain intelligence (cached per domain).** Redirects, MX, provider class (Google, Microsoft, gateway, self-hosted), catch-all flag, greylisting and tarpit behaviour, known pattern distribution, known exceptions.
3. **Candidate generation and ranking.** All permutations, scored by domain pattern, size-band prior and web evidence; keep the top 3.
4. **Cheap checks.** Syntax, disposable, role, typo, suppression list.
5. **SMTP verification.** Per-domain queue, catch-all probe once per domain, then candidates in rank order; stop at the first definite valid.
6. **Catch-all and gateway resolution.** If the domain accepts all or sits behind a gateway, score with evidence (exact-address sightings, your own delivery history, employment freshness) instead of SMTP.
7. **Decision and output.** Status, confidence 0-100, reasons, source lineage, verified-at timestamp.
8. **Feedback loop.** Ingest customer bounces, replies and complaints; update address verdicts, domain patterns and provider rules.

### 6.2 Data model

| Table | Key fields | Notes |
| --- | --- | --- |
| `domain` | domain, parent\_company, mx\_hosts, provider\_class, gateway\_type, is\_catch\_all, catch\_all\_checked\_at, greylists, tarpit\_ms, null\_mx | Cache 7-30 days |
| `domain_pattern` | domain, pattern, observations, weighted\_score, last\_seen | Distribution, not one winner |
| `person` | id, first, last, middle, native\_script\_name, company\_domain, title, employment\_confirmed\_at | Name variants stored separately |
| `email_candidate` | person\_id, email, pattern, rank\_score | Generated, not yet verified |
| `email_evidence` | email, source\_type, source\_url, seen\_at | Lineage for GDPR access requests (section 4) |
| `verification` | email, status, sub\_status, smtp\_code, enhanced\_code, mx\_used, probe\_ip, verified\_at, confidence, reasons\[\] | Append-only history |
| `delivery_feedback` | email, event (delivered, hard\_bounce, soft\_bounce, reply, complaint, auto\_reply\_left, auto\_reply\_ooo, referral), bounce\_code, at | Highest-trust signal |
| `suppression` | email\_hash, reason, at | Global opt-out; never re-collected |

### 6.3 Scoring logic

```
function find_email(person, domain):
    d = domain_intel(domain)                         # cached; refresh if stale
    if not d.accepts_mail: return NOT_FOUND("no mail host")

    cands = generate_permutations(normalise(person))
    for c in cands:
        p_pattern = d.pattern_dist.get(c.pattern) or prior(d.size_band, d.industry, d.country, c.pattern)
        p_seen    = evidence_score(c.email)            # count and freshness of sightings
        c.rank    = 0.6*p_pattern + 0.4*p_seen - name_penalty(c)
    top = sort_desc(cands, by=rank)[:3]

    if d.is_catch_all or d.gateway_type in {PROOFPOINT, MIMECAST, BARRACUDA}:
        best = top[0]
        return result(best, status_from_confidence(catch_all_confidence(best, d, person)))

    for c in top:
        if is_suppressed(c.email): continue
        r = smtp_verify(c.email, d)                   # per-domain rate limit, retries on 4xx
        if r.code_class == ACCEPT:  return result(c, VALID, confidence=95)
        if r.code_class == UNKNOWN: return result(c, UNKNOWN, retry_after=r.backoff)
        # hard reject: try next candidate
    return NOT_FOUND("all candidates rejected")

function catch_all_confidence(c, d, person):
    s  = 40 * d.pattern_dist.get(c.pattern, 0)        # how sure we are of the format
    s += 30 * min(1, evidence_score(c.email))          # exact address seen recently
    s += 20 * delivered_recently(c.email)              # our own or customer sends
    s += 10 * employment_fresh(person, days=90)
    s -= 30 * bounced_recently(c.email)
    return clamp(s, 0, 100)

function status_from_confidence(s):
    if s >= 85: return VALID_CATCH_ALL                # Hunter treats 85-100 as valid
    if s >= 60: return ACCEPT_ALL                      # send only in small doses
    return RISKY
```

The weights are starting points to tune against real bounce data, not sourced values. The 85 cut-off follows Hunter's public guidance ([Hunter](https://hunter.io/email-verification-guide/accept-all-catch-all)).

### 6.4 Build vs buy

| Component | Recommendation | Why |
| --- | --- | --- |
| Name normalisation, permutations, pattern inference | Build | Core IP; cheap to run |
| Domain intelligence and MX classification | Build | Drives every later step |
| SMTP verifier | Build, with an open-source start (Reacher, MIT licence, [GitHub](https://github.com/reacherhq/check-if-email-exists)) | Port 25, PTR and pacing are operational work you must own at scale |
| Catch-all resolution | Buy first (BounceBan, LeadMagic, ZeroBounce Verify+), build once you have bounce data | Requires evidence you do not have yet |
| Data for coverage | Buy via a waterfall of finder APIs while your own crawl grows | Waterfalls reach the highest coverage ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)) |
| Second-opinion verifier | Buy one for disagreements and audits | Cheap at $0.004-$0.008 a check (section 5.2) |

### 6.5 Metrics to track

| Metric | Definition | Target |
| --- | --- | --- |
| Coverage | Share of input contacts with a returned valid email | 70%+ early, matching the better single sources in the June 2026 test; 80-90% on senior contacts at maturity (section 7) |
| Precision (accuracy) | Share of returned valid emails that do not hard-bounce on send | 97%+; the best tested tools claim 98-99% |
| Hard bounce rate on "valid" | Measured from customer sends within 72 hours | Under 2% (ZoomInfo claims this level; our recommended target) |
| False invalid rate | Rejected addresses later proven deliverable | Track per provider; Microsoft 365 was the weak spot even for the test winner ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)) |
| Unknown rate | Share with no verdict | Under 5% on standard domains |
| Verdict rate | Share of addresses given valid or invalid, reported per provider class, always beside the error rate within that share | 85-95% overall at maturity (section 8, our estimate) |
| Calibration gap | Difference between predicted and measured delivery per score band and segment | Within a few points in every band; re-fit monthly (section 2.12) |
| Catch-all resolution rate | Share of catch-all contacts given a confident verdict | 70-90% range seen in tests |
| Cost per valid email | Total spend divided by valid emails returned | Watch per provider in the waterfall |
| Probe health | Share of 4.7.x / 5.7.x replies per IP and provider | Alert on any rise |

For senders, keep Gmail's user-reported spam rate below 0.1% and never at 0.3% ([Google](https://support.google.com/a/answer/14229414?hl=ense)); that is a sending rule your customers must meet, and bad data makes it harder.

### 6.6 Phased roadmap

| Phase | Scope | Exit criterion |
| --- | --- | --- |
| 0. Foundations (weeks 1-4) | Legal basis (including Bangladesh's 2025 ordinance if you operate there), request handling and retention policy, suppression list, data model, domain intelligence, name normaliser | Legal sign-off; lineage stored for every record |
| 1. MVP (weeks 5-10) | Permutations with priors, cheap checks, SMTP verifier on 2-4 identified static IPs, catch-all detection, statuses and reasons | Precision 95%+ on a labelled, stratified test set from real sends (section 6.7) |
| 2. Coverage (weeks 11-18) | Public-web crawler for pattern evidence, waterfall to 2-3 finder APIs, bought catch-all resolver | Coverage 65%+; unknowns under 8% |
| 3. Learning (weeks 19-30) | Bounce feedback ingestion, learned pattern weights, own catch-all scorer, provider-specific rules (Microsoft 365, gateways) | Hard bounce on valid under 2% across customer sends |
| 4. Enterprise (ongoing) | SLAs, audit logs, regional data residency, re-verification schedules, abuse monitoring, postmaster relations | Stable probe-health metrics for 90 days |

The week counts are our planning estimates for a small team, not sourced figures.

### 6.7 Testing and measuring accuracy

Measure against real delivery, not against another verifier. The June 2026 finder benchmark scored results with third-party verifiers rather than live sends ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)), so it inherits their blind spots on catch-alls and Microsoft 365; your own test set should not.

1. **Build the labelled set from sends.** Known-valid addresses are ones that recently delivered and got a human reply in customers' campaigns. Known-invalid addresses are hard `5.1.1` bounces. Catch-all labels come only from send outcomes.
2. **Stratify it.** Split by provider class (Google, Microsoft 365, security gateway, self-hosted), catch-all or not, company size band and country, because a good overall score can hide a broken stratum.
3. **Size each stratum.** To estimate precision near 97% within plus or minus 1 point at 95% confidence you need about 1,118 labelled results per stratum; plus or minus 2 points needs about 280 (formula below).
4. **Run it on every release** and keep a frozen hold-out set the scoring was never tuned on. Re-label it every quarter, since addresses decay.
5. **Shadow new logic.** Run a new scorer beside the old one on live traffic and compare both against later bounces before switching.

```latex
n = \frac{z^2 \, p(1-p)}{e^2} = \frac{1.96^2 \times 0.97 \times 0.03}{0.01^2} \approx 1118
```

Here z is 1.96 for 95% confidence, p the expected precision and e the margin you accept.

## 7. The coverage ceiling: why no system finds every email

No finder can always return a verified email for a person. The best results published are 86.4% for the best single tool and 87.1% for a waterfall, on 5,000 senior decision-makers in the US, UK, France and Germany with junior staff left out ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)); most tools in that test found 45-70% (section 5.1). Expect lower figures for junior staff, small firms and markets outside North America and Western Europe. Every number here comes from a vendor that competes in the test.

A realistic target is 80-90% coverage on senior B2B contacts in those markets at 97% or better precision, and a clear "not found" for the rest. This is our estimate from the figures above, not a sourced number.

### 7.1 Why some people cannot be found

| Reason | Evidence | What to do |
| --- | --- | --- |
| No company mailbox | Deskless workers are 70-80% of the global workforce of about 2.7 billion ([BCG](https://bcg.com/publications/2024/facing-deskless-labor-shortage-with-technology)) | Return "no work email likely" for frontline roles instead of guessing |
| The company uses free email | Almost half of US small businesses had no company-branded email in 2015 ([Verisign](https://blog.verisign.com/getting-online/4-myths-about-using-a-branded-email-for-business/)); the figure is old | Pattern logic does not apply; personal addresses carry more privacy risk, so do not guess them |
| Catch-all or gateway domain | 1,616 of 5,000 test contacts (about a third) were on catch-all domains, which "cannot be confirmed with certainty by any verifier" ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)) | Evidence scoring (section 2.6); return a confidence, never a certainty |
| The person has moved on | Median tenure 4.1 years ([BLS](https://www.bls.gov/opub/ted/2026/median-tenure-with-current-employer-was-4-1-years-in-january-2026.htm)) | Employment checks (section 1.7) and fast feedback (section 2.10) |
| Public sources are closing | Registrars that redact registration data now publish a contact address or web form that hides the registrant's email, under ICANN policy in force since August 21, 2025 ([ICANN](https://www.icann.org/en/contracted-parties/consensus-policies/registration-data-policy)); GitHub lets users keep their email private and block pushes that expose it ([GitHub](https://docs.github.com/en/account-and-profile/concepts/email-addresses)) | Rely more on your own send data and licensed sources over time |
| Unusual or private formats | Large firms run more than one format, plus collisions and aliases (section 1.3) | Domain-level exceptions learnt from bounces and replies |
| Wrong or thin input | Brand site instead of mail domain, nicknames, transliteration (sections 1.1 and 1.5) | Better normalisation and domain mapping |
| You may not collect it | Restricted-visibility contacts were the first KASPR breach ([CNIL](https://www.cnil.fr/en/data-scraping-kaspr-fined-eu240000)) | Leave them out; coverage is not worth a fine |

### 7.2 Levers that push coverage toward the ceiling

In our judgement, from largest to smallest gain:

1. **Catch-all resolution.** About a third of contacts sit on catch-all domains, and in the benchmark the leaders resolved 90-92% of them against about 71-73% for the next tier ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)).
2. **A waterfall of two to four sources,** each result re-verified by you, since every extra source adds false positives as well as finds (section 5.3).
3. **Feedback from real sends,** which corrects patterns, catches job changes and labels catch-alls (section 2.10).
4. **Domain mapping and name normalisation,** which fix misses before any probe runs (sections 1.1, 1.5 and 1.7).
5. **Your own crawl and evidence store,** which grows coverage on the long tail that vendors miss (section 1.4).
6. **An honest "not found".** It lowers coverage on paper but protects precision, which is what customers pay for.

## 8. The verification ceiling: what no verifier can confirm

No verifier can confirm every address with certainty without sending mail to it. A probe only learns whether a server accepts a recipient at that moment, and a growing share of servers accept everything, decide later, or hide the answer on purpose. Certainty is achievable only on domains whose server rejects unknown recipients honestly at RCPT TO, probed from clean infrastructure, recently.

### 8.1 Where certainty runs out

| Case | Why a probe cannot settle it | Evidence |
| --- | --- | --- |
| Catch-all domains | The server answers 250 to any address | 38% of domains in Hunter's sample; accept-all addresses bounced at 27% against 1% for valid (section 2.6); about a third of senior B2B contacts sit on catch-alls ([Anymail Finder](https://anymailfinder.com/email-finder-benchmark)) |
| Security gateways | Many accept at the edge and decide after DATA; behaviour depends on each customer's settings | Mimecast's six validation modes and Proofpoint's downstream check (section 2.5); in Anymail Finder's 2026 test the best tool was right on 81.3% of contested gateway and catch-all cases ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)) |
| Microsoft 365 on shared IPs, hybrid or internal relay | Unknown recipients can get 250 at RCPT TO and be rejected only after DATA | Section 2.5 ([Microsoft Tech Community](https://techcommunity.microsoft.com/discussions/exchange_general/weird-behavior-of-exchange-online-for-none-existing-email-address/3636225)) |
| Rejection after the message body | Some servers and DATA-stage greylisting decide only after content, which a probe never sends | [RFC 6647](https://www.rfc-editor.org/rfc/rfc6647.html) section 2.5 |
| Departed employees whose address stays open | Companies keep a leaver's address alive as a shared mailbox, a forward or a catch-all route, so it verifies as valid though the person is gone | Microsoft documents converting a former employee's mailbox to a shared mailbox or forwarding it ([Microsoft](https://learn.microsoft.com/en-us/microsoft-365/admin/add-users/remove-former-employee-step-4)); Google lets admins route mail for inactive accounts to a catch-all ([Google Workspace](https://support.google.com/a/answer/12943537)) |
| Consumer providers hiding the answer | Anti-enumeration acceptance | 5-15% false valids on Yahoo-family domains, a vendor estimate ([Prospeo](https://prospeo.io/s/validate-yahoo-email-address)) |
| Spam traps | A pristine trap is a real, accepting address that nobody reads, and owners do not disclose them | [Spamhaus](https://www.spamhaus.org/resource-hub/deliverability/spamtraps-fix-the-problem-not-the-symptom/) |
| Blocked or greylisted probes | No answer about the mailbox at all | Returned as unknown, which bounced at 31.2% in one practitioner's test (section 2.12) |
| Time | A verdict is true only when made | About a quarter of a list decays each year (section 2.9) |

### 8.2 How close the best results get

- **On honest domains:** the practitioner test above saw 1.8% hard bounces on "valid" (section 2.12), and the best single verifier in FullEnrich's send test let 3.2% of its "valid" bounce ([FullEnrich](https://fullenrich.com/email-verifier-comparison)). Stacking three verifiers brought that to 1.3% in the same test.
- **On the hard cases:** the best published figure is 81.3% correct on contested catch-all and gateway addresses, from a vendor testing itself; refusing to answer is the common alternative, with one well-known tool giving a verdict on only 4.4% of them ([Anymail Finder](https://anymailfinder.com/blog/email-verifier-benchmark)).
- **Our estimate:** across a typical B2B list, a well-built verifier can reach about 98-99% delivery on what it calls valid, give a definite answer on roughly 85-95% of addresses, and must return a scored accept\_all or unknown on the rest. This is our reasoning from the figures above, not a sourced number; your own calibrated measurements (section 2.12) should replace it.

### 8.3 Levers that get closest

In our judgement, from largest gain to smallest:

1. **Feedback from real sends** through customers' connected sending platforms and inboxes, which is the only ground truth and catches leavers and silent catch-alls (section 2.10).
2. **Provider-aware probing** that knows Microsoft 365, Google, each gateway mode and each domain's history, rather than one generic handshake (section 2.5).
3. **Evidence scoring for catch-alls** from web sightings, your own delivered sends and recent employment confirmation, calibrated per segment (sections 2.6 and 2.12).
4. **Clean, identified probing infrastructure,** because a burned IP turns honest servers into unknowns (section 3).
5. **Re-verifying close to the send,** within a few days, and on every bounce report (section 2.9).
6. **A second verifier on disagreements only,** since stacking cut bounces in FullEnrich's test, at the cost of an extra fee per checked address.
7. **An honest unknown.** Returning accept\_all or unknown with a score, and not billing for it, keeps the valid label trustworthy.

One lever we leave out on purpose: checking whether an account exists through providers' sign-in or directory pages. It may breach those providers' terms (section 2.6), so take legal advice before considering it.

## Sources

All pages opened between December 15 and 16, 2026. Vendor pages and vendor-run benchmarks are claims.

**Standards and providers**

- [RFC 5321, Simple Mail Transfer Protocol](https://rfc-editor.org/rfc/rfc5321)
- [Microsoft: Directory-Based Edge Blocking](https://learn.microsoft.com/en-us/exchange/mail-flow-best-practices/use-directory-based-edge-blocking?redirectedfrom=MSDN)
- [Microsoft Tech Community: Exchange Online acceptance of nonexistent addresses](https://techcommunity.microsoft.com/discussions/exchange_general/weird-behavior-of-exchange-online-for-none-existing-email-address/3636225)
- [Google Workspace: Gmail SMTP errors and codes](https://knowledge.workspace.google.com/admin/support/troubleshooting/gmail-smtp-errors-and-codes?hl=en)
- [Google: email sender guidelines](https://support.google.com/a/answer/14229414?hl=ense)
- [RFC 6647, Email greylisting](https://www.rfc-editor.org/rfc/rfc6647.html)
- [Google Workspace: catch-all mailbox for misaddressed email](https://support.google.com/a/answer/12943537)
- [Microsoft: keeping a former employee's email](https://learn.microsoft.com/en-us/microsoft-365/admin/add-users/remove-former-employee-step-4)
- [Mimecast: recipient validation management](https://mimecastsupport.zendesk.com/hc/en-us/articles/34000799597459)
- [Proofpoint Essentials: SMTP Discovery](https://help.proofpoint.com/Proofpoint_Essentials/Email_Security/User_Topics/010_aboutproofpointessentials/SMTP_Discovery_Management)
- [Barracuda Campus: rejecting mail for invalid recipients](https://documentation.campus.barracuda.com/wiki/spaces/BSFv51/pages/6685332/How+to+Configure+MS+Exchange+to+Reject+Emails+for+Invalid+Recipients)
- [Spamhaus: blocklist overview](https://www.spamhaus.org/dnsbl-overview/)
- [Spamhaus Technology: free Data Query Service](https://www.spamhaus.com/data-access/free-data-query-service/)
- [Twilio: Gmail Postmaster Tools changes](https://www.twilio.com/en-us/blog/insights/gmail-postmaster-tools-changes)
- [Postmastery: the 2026 SNDS update](https://www.postmastery.com/the-first-big-snds-update-in-years-what-changed-and-why-it-matters/)
- [scikit-learn: probability calibration](https://scikit-learn.org/stable/modules/calibration)
- [AWS: port 25 restriction on EC2](https://repost.aws/knowledge-center/ec2-port-25-throttle)
- [Spamhaus: on the dubious merits of email verification services](https://www.spamhaus.org/resource-hub/deliverability/on-the-dubious-merits-of-email-verification-services)
- [Spamhaus: spamtraps, fix the problem not the symptom](https://www.spamhaus.org/resource-hub/deliverability/spamtraps-fix-the-problem-not-the-symptom/)
- [Suped: can Gmail give false-positive bounces](https://www.suped.com/learn/email-deliverability/can-gmail-give-false-positive-smtp-bounce-responses)

**Law and regulators**

- [CNIL: KASPR fined €240,000](https://www.cnil.fr/en/data-scraping-kaspr-fined-eu240000)
- [ICO: business-to-business marketing](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/)
- [FTC: CAN-SPAM Act compliance guide](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)
- [CRTC: CASL guidance on implied consent](https://crtc.gc.ca/eng/com500/guide.htm)
- [EDPB, respecting individuals' rights](https://www.edpb.europa.eu/sme-data-protection-guide/respect-individuals-rights_en)
- [CalPrivacy, processing DROP requests](https://privacy.ca.gov/drop-for-data-brokers/process-drop-requests/)
- [Prothom Alo, ordinances gazetted](https://en.prothomalo.com/bangladesh/government/teeopu4dfv)
- [Daily Sun, ordinance amended](https://www.daily-sun.com/bangladesh/856282/personal-data-protection-ordinance-reissued-after-amendment)
- [The Daily Star, key takeaways of the ordinance](https://www.thedailystar.net/tech-startup/news/bangladeshs-personal-data-protection-ordinance-2025-key-takeaways-4015401)
- [ICANN, Registration Data Policy](https://www.icann.org/en/contracted-parties/consensus-policies/registration-data-policy)

**Engineering write-ups and open source**

- [Reacher check-if-email-exists (GitHub)](https://github.com/reacherhq/check-if-email-exists)
- [Findmemail: building SMTP verification at scale](https://dev.to/findmemailio/how-i-built-smtp-email-verification-at-scale-for-findmemailio-1g00)
- [There's no clean way to verify an email address (dev.to)](https://dev.to/apa512/theres-no-clean-way-to-verify-an-email-address-heres-what-works-anyway-36bn)
- [LeadMagic: SMTP verification mechanics](https://leadmagic.io/blog/smtp-email-verification-mechanics)
- [LeadMagic: why enterprise domains accept all](https://leadmagic.io/blog/enterprise-catch-all-security-gateways)
- [LeadMagic: catch-all vs risky vs unknown](https://leadmagic.io/blog/email-verifier-catch-all-risky-unknown-exposed)
- [RFC 3463, enhanced mail status codes](https://datatracker.ietf.org/doc/html/rfc3463)
- [AWS, SES bounce event contents](https://docs.aws.amazon.com/ses/latest/dg/event-publishing-retrieving-sns-contents.html)
- [Reacher backend (archived)](https://github.com/reacherhq/backend)
- [Common Crawl, August 2026 archive](https://commoncrawl.org/blog/august-2026-crawl-archive-now-available)
- [GitHub, email addresses](https://docs.github.com/en/account-and-profile/concepts/email-addresses)
- [Explorium, handling auto-replies and job changes](https://www.explorium.ai/blog/data-for-gtm/how-to-handle-ooo-and-job-change-replies-in-ai-outbound-2026-for-outbound-teams/)

**Patterns and data**

- [VCbacked: how startup founders format email addresses](https://www.vcbacked.co/blog/how-startup-founders-format-email-addresses)
- [Prospeo: email permutation (cites Interseller data)](https://prospeo.io/s/email-permutation)
- [Tomba: email address formats](https://tomba.io/blog/email-address-formats)
- [Wikipedia, Bengali name](https://en.wikipedia.org/wiki/Bengali_name)
- [BLS, median tenure January 2026](https://www.bls.gov/opub/ted/2026/median-tenure-with-current-employer-was-4-1-years-in-january-2026.htm)
- [Instantly, B2B contact data staleness](https://instantly.ai/blog/b2b-contact-data-staleness-refresh-rates/)
- [BCG, deskless workforce](https://bcg.com/publications/2024/facing-deskless-labor-shortage-with-technology)
- [Verisign, branded email myths](https://blog.verisign.com/getting-online/4-myths-about-using-a-branded-email-for-business/)

**Vendors and benchmarks**

- [Hunter: how Hunter uses AI](https://hunter.io/transparency/ai)
- [Hunter: accept-all guide](https://hunter.io/email-verification-guide/accept-all-catch-all)
- [Apollo: how Apollo verifies emails](https://knowledge.apollo.io/hc/en-us/articles/10826699994381-How-Apollo-Verifies-Emails)
- [ZoomInfo: email accuracy and verification](https://pipeline.zoominfo.com/sales/data-demystified-email-accuracy-verification)
- [ZoomInfo Lite (Community Edition) data](https://www.zoominfo.com/b2b/community-edition-data)
- [Clearbit: future of Clearbit's free tools](https://clearbit.com/blog/the-future-of-clearbits-free-tools)
- [Prospeo: Lusha vs RocketReach](https://prospeo.io/s/lusha-vs-rocketreach)
- [ZeroBounce: status codes](https://www.zerobounce.net/docs/email-validation-api-quickstart/v2-status-codes)
- [ZeroBounce: catch-all emails](https://www.zerobounce.net/catch-all-emails)
- [BounceBan: verifying accept-all emails](https://bounceban.tawk.help/article/verifying-accept-all-emails)
- [RevenueBase: catch-all is not a mailbox status](https://revenuebase.ai/blog/catch-all-isnt-a-mailbox-status-its-a-verifiers-we-dont-know)
- [Clay: work email waterfall](https://university.clay.com/docs/work-email-waterfall)
- [Anymail Finder: email finder benchmark 2026](https://anymailfinder.com/email-finder-benchmark)
- [Anymail Finder: best email finder tools](https://anymailfinder.com/blog/best-email-finder-tools)
- [Anymail Finder: email verifier benchmark](https://anymailfinder.com/blog/email-verifier-benchmark)
- [FullEnrich: email verifier comparison](https://fullenrich.com/email-verifier-comparison)
- [Icypeas: email finder benchmark](https://www.icypeas.com/product/benchmark-email-finders)
- [Sales.co: email verification tools compared](https://howtoverifyemails.com/blog/email-verification-tools-compared/)
- [Nerdbot: bulk verifier prices at 10,000](https://nerdbot.com/2026/08/25/7-best-bulk-email-verification-tools-in-2026-price-at-10000-volume-compared/)
- [NeverBounce: verifying a list](https://developers.neverbounce.com/docs/verifying-a-list)
- [Emailable: email score](https://emailable.com/docs/email-verification/email-verification-results/score/)
- [Hunter: email verifier and confidence score](https://help.hunter.io/using-hunter/email-verifier-and-confidence-score)
- [Prospeo: validating Yahoo addresses](https://prospeo.io/s/validate-yahoo-email-address)
- [BounceZero: is iCloud a catch-all domain](https://bouncezero.io/is-icloud-catch-all)
- [dev.to: verification statuses and observed bounce rates](https://dev.to/zackrag/email-verification-status-codes-decoded-what-risky-unknown-and-accept-all-actually-mean-across-10dc)
