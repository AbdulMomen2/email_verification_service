# RFC address and DNS routing acceptance

## Supported envelope grammar

The verifier accepts one modern SMTP mailbox, optionally wrapped in a display
name. It supports dot-atom and quoted local parts, plus tags, UTF-8 local parts,
and IDNA domain normalization. Local-part case is retained. The outbound form
is limited to 64 local-part octets and 254 envelope-address octets. Control-line
breaks, NUL, malformed addresses, and obsolete envelope forms outside the
supported parser are rejected. Public DNS routing excludes domain literals.
A parsed domain literal reports DOMAIN_LITERAL_UNSUPPORTED with UNKNOWN evidence.

A valid Unicode local part returns requires_smtputf8. An IDN domain with an
ASCII local part can use its A-label form and does not require SMTPUTF8.
The controlled loopback server verifies both EHLO scenarios. The session
uses SMTPUTF8 on MAIL only when advertised and sends no DATA. A peer without
that capability produces SMTPUTF8_UNSUPPORTED and mailbox status UNKNOWN.

## DNS routing contract

Explicit MX targets are checked for public A or AAAA addresses, with
preference and destination evidence. Implicit fallback runs only when the
recipient domain has no MX answer. Null MX, NXDOMAIN, no mail route, malformed
or unusable MX, blocked destinations, timeouts, resolver failures, and budget
exhaustion are distinct. DNS evidence does not report SMTP reachability or
mailbox acceptance.

The resolver uses bounded TTL-aware caching. Each domain check examines up to
five MX targets in priority order with a three-second deadline. For standard
and resumable bulk jobs with DNS enabled, the worker resolves eligible domains
in parallel and commits results in source order at renewable checkpoints.
It looks up each eligible domain once per checkpoint and reuses DNS answers up
to their TTL within the job. `OIKKO_JOB_DNS_WORKERS` defaults to 8 per worker
process and accepts 1 through 32. The operator can tune it for the resolver's
capacity. [Dnspython threading](https://dnspython.readthedocs.io/en/latest/threads.html)

The pipeline distinguishes historical DNS job budget exhaustion, temporary
resolver errors, and an exhausted MX candidate limit. Unchecked addresses
remain UNKNOWN when local rules or missing evidence prevent a routing result.
Temporary resolver failures remain available for export and recheck. Public address selection screens
special-use, multicast, mapped and translation ranges before recording
eligible destination evidence. It opens no SMTP connections.

## Usage

- CLI single address or bulk report. Pass `--dns` to `verify-email` or
  `verify-file`. Use `check-domain` for a domain-only diagnostic.
- Authenticated API. Pass `dns=true` to `POST /api/v1/jobs/inspect` or
  `POST /api/v1/jobs`. The job stores its DNS setting. The default remains
  local-only. Run the job schema migration before starting the updated service.
- Dashboard. Select **Check DNS routes** when submitting a CSV.
- JSON results include `requires_smtputf8`, `routing_status`, and typed
  `dns` routes. CSV includes the capability flag and routing status.

## Verification and deployment

The controlled acceptance suite uses socket-level DNS and SMTP fixtures on
loopback, and a disposable PostgreSQL database for API and worker validation.
It covers the address matrix, actual SMTPUTF8 negotiation in both directions,
DNS fallback and negatives, positive DNS cache reuse, immediate expiry of a
zero-TTL record, and tenant job persistence and exports.

No provider account is needed. To verify this on the intended deployment,
the infrastructure operator should supply a staging instance and point its
system DNS configuration at an approved recursive resolver. Deploy the
updated API and worker, run the migration, and run a small test with
domains the operator controls. Any claim of production mailbox reachability
still needs a separately approved verification route.

- [RFC 5321 SMTP](https://www.rfc-editor.org/rfc/rfc5321.html)
- [RFC 6531 SMTPUTF8](https://datatracker.ietf.org/doc/html/rfc6531)
- [RFC 7505 null MX](https://www.rfc-editor.org/rfc/rfc7505.html)
