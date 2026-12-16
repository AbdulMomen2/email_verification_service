# Domain intelligence, mailbox retry, and score evaluation

## #5 · Domain and trap evidence

Set `OIKKO_RISK_CATALOG` to the absolute path of the same operator-managed
JSON catalog in the API and worker environments. The input is bounded and
loaded once per process. Restart both services when publishing a new
version. An absent catalog keeps trap status UNKNOWN and leaves age and
parking signals unavailable.

The document has a unique `version`, optional `protected_domains` array,
optional `domains` object keyed by domain, and optional `trap_feed` object.
Every domain observation and trap feed includes a source identifier,
timezone-qualified `observed_at` and `expires_at`. Domain records support
`registered_at`, `parked` and `toxic`. Obtain registration events from
authoritative RDAP data or a data export with permission to use it.
Obtain parked and toxic observations from a vetted provider or authorized
domain review. Supply only the field values, provenance and dates the
operator has verified. The application does not fetch arbitrary websites.

A trap feed contains lowercase SHA-256 digests of the verifier's normalized
addresses with local-part case retained. Treat that file as restricted
data and obtain contractual rights to use the feed and validate its labels.
A fresh match blocks campaign use before network checks. An absent or
expired feed gives UNKNOWN. A fresh no-match means only that the address
was absent from the supplied feed. A parked, young, or lookalike domain is
a separate signal with a timestamp, source, confidence band and contribution.
The lookalike rule compares configured names using a limited confusable
mapping and one-edit similarity on the same suffix. It is not a
comprehensive impersonation detector. Heuristic findings do not establish
that an address is a spam trap.

## #7 · Greylist recovery

Run the job migration before starting updated services.

```sh
uv run --locked python -m oikko_email.jobs.worker --migrate
```

The stage worker enqueues explicit recipient greylisting from an enabled
mailbox route, with one record per job, normalized mailbox and route.
It uses PostgreSQL time, recoverable leases, an ordered event history, and
three retries after nominal delays of 5, 15 and 60 minutes. Generic
temporary replies, quota responses and policy denials do not start
greylist queues. An explicit deferral followed by a transient outage may
continue within the same attempt budget. Cancellation invalidates an
in-flight lease and prevents its stale outcome from being written. Expiry
cascades to retries and events. Job results and counts update when a retry
produces evidence. The dashboard renders state, attempts, next due time,
event history, cancellation and refreshed counts.

For local acceptance, run the Python worker with `--local-smtp-fixture`
against disposable PostgreSQL. The fixture opens a loopback listener only,
recognizes built-in synthetic addresses such as
`greylist@fixture.example.org`, and never sends DATA. The jobs UI and
exports label fixture jobs as synthetic. The normal worker runs with no
external mailbox adapter. For a live deployment, obtain authorization for
an SMTP test host and labeled addresses on a domain Oikko controls, then
validate an approved adapter and provider-specific retry window. Current
test evidence covers the fixed default schedule in local PostgreSQL, with
due-time advancement to exercise retries without wall-clock waiting.

## #8 · Taxonomy, scores and evaluation

Case results distinguish mailbox quota, explicit greylisting, generic
temporary failure, policy refusal, unconfirmed acceptance, catch-all,
not-found and inconclusive outcomes. DNS timeout remains separate.
`risk-heuristic-v1` keeps recipient presence confidence, sender risk and
campaign fit independent. Confidence and risk can be unknown. A non-catch-all
accepted mailbox carries a heuristic presence score of 85, unconfirmed
acceptance 40, catch-all 30 and explicit not-found 0. These are model values,
not observed delivery percentages. Sender risk adds the versioned signal
contributions up to 100. Fresh exact trap or toxic matches add 100,
parked adds 30, young age adds 15 and lookalikes contribute 15 or 30.
Disposable and system-role flags add 50 and 25, respectively, and an
explicit missing mailbox contributes 60. The dashboard shows the
sub-status, the score inputs, feed status and signal provenance.

Use **Evaluate scores against labeled outcomes** in the jobs dashboard,
or run `oikko-email evaluate-scores LABELS.csv`. The CSV uses opaque case
IDs and separates synthetic, controlled, historical and pilot cohorts.
The evaluator reports coverage and false positives among scored benign
cases and observed mailbox-present rates by score band. The underlying
API does not persist the uploaded evaluation file.

A local HTTP test used eight synthetic observations. At a threshold of
30, it produced zero false positives among three scored benign cases,
with one benign case unscored. It scored two of four labeled mailbox
cases. This verifies the measurement path only. A real closing evaluation
requires a held-out authorized domain and mailbox set with benign and
risky cases, plus a later approved pilot export linking recipient-level
send outcomes to the recorded score version. Report denominators and
unscored coverage before any accuracy claim.

- [SMTP greylisting guidance](https://datatracker.ietf.org/doc/html/rfc6647)
- [SMTP enhanced status codes](https://datatracker.ietf.org/doc/html/rfc3463)
- [RDAP response and event format](https://datatracker.ietf.org/doc/html/rfc9083)
