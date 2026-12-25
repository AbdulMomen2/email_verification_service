# MCP server: Oikko email finder and verifier

One MCP server exposes both services. It runs locally over stdio, or remotely
over Streamable HTTP at `/mcp` on the Oikko API.

## Tools

| Tool | What it does |
| --- | --- |
| `verify_email(email, max_age_days?)` | Verdict (`valid`, `invalid`, `accept_all`, `risky`, `unknown`, `do_not_mail`), sub-status, confidence, reasons, `final`, `billable` and the evidence trail. |
| `verify_emails(emails, max_age_days?)` | Up to 100 addresses; one SMTP session per domain. |
| `get_lookup(request_id)` | The answer of a verify or find that returned `final: false`: `pending`, `done` or `failed`. |
| `find_email(full_name or first_name+last_name, domain or website or company_email)` | A person's work email. Status `valid` only when the mail server confirmed the mailbox; `not_found` carries the reason. |
| `find_emails(people)` | Up to 25 people; people at one company share pattern learning. |
| `check_domain(domain)` | MX, provider (Google, Microsoft 365, gateway, ...) and catch-all state. |
| `start_list_job(job_type, file_path or csv_text, column_mapping?)` | Any CSV/TSV/XLSX/JSON layout; columns are detected. `job_type`: `auto`, `verify`, `find`, `find_missing`. |
| `get_job(job_id)`, `get_job_rows(job_id, status?, offset, limit)` | Progress and row results. |
| `probe_health()` | Whether live probing works here (port 25, PTR, identity, blocklists). |
| `get_usage()` | Verification and find counts for 30 days. |

The finder needs a person. A company alone returns `person_required`.

## Local (stdio): Claude Code and Claude Desktop

```sh
# Demo against the built-in loopback mail server (no network):
claude mcp add oikko -- uv run --directory "/path/to/email verification" oikko-email mcp --fixture

# Live probing from this machine (see "Probe identity" below):
claude mcp add oikko \
  -e OIKKO_PROBE_HELO=probe.yourdomain.com \
  -e OIKKO_PROBE_MAIL_FROM=verify@yourdomain.com \
  -- uv run --directory "/path/to/email verification" oikko-email mcp --live
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "oikko": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/email verification", "oikko-email", "mcp", "--live"],
      "env": {
        "OIKKO_PROBE_HELO": "probe.yourdomain.com",
        "OIKKO_PROBE_MAIL_FROM": "verify@yourdomain.com"
      }
    }
  }
}
```

Without a job database, stdio list jobs run in memory (up to 2,000 rows). With
`OIKKO_JOBS_*` set, they are stored in PostgreSQL and processed by a background
worker.

To use a hosted Oikko from a local client, proxy to it:
`OIKKO_API_KEY=... oikko-email mcp --api-url https://oikko.example.com`.

## Remote with sign-in (OAuth): claude.ai, Claude Desktop, ChatGPT

The server at `https://verify.oikkoai.com/mcp/` supports OAuth 2.1 as MCP clients expect:
protected resource metadata (RFC 9728, named in the 401), authorization server metadata
(RFC 8414), dynamic client registration (RFC 7591), authorization code with PKCE S256, and
`iss` in the redirect (RFC 9207). Access tokens last an hour and are bound to the workspace
of the person who approved; refresh tokens rotate.

- **Claude** (claude.ai, Desktop, mobile): Settings → Connectors → Add custom connector →
  URL `https://verify.oikkoai.com/mcp/` → Connect → sign in with the Oikko account → Allow.
- **ChatGPT**: Settings → Connectors (developer mode) → Create → the same URL, OAuth.
- **Claude Code**: `claude mcp add --transport http oikko https://verify.oikkoai.com/mcp/`,
  then `/mcp` → Authenticate.

Return addresses must be HTTPS, or `http://localhost` / `127.0.0.1` for desktop and CLI
clients. Set `OIKKO_PUBLIC_URL` to the public address when a proxy changes the host.

## Remote with an API key (Streamable HTTP)

The API mounts the server at `https://<host>/mcp/` when API tokens are
configured (`OIKKO_JOB_TOKENS`). Clients send `Authorization: Bearer <API key>`;
the key selects the tenant. Requests without a valid key get 401.

```sh
claude mcp add --transport http oikko https://oikko.example.com/mcp/ \
  --header "Authorization: Bearer $OIKKO_API_KEY"
```

## Probe identity (operator input)

Live verification connects to recipients' mail servers on port 25 and stops after
`RCPT TO`. It never sends a message. Set an identity on a domain you control:

- `OIKKO_PROBE_HELO=probe.<your-domain>` (an A record pointing at the probe IP helps)
- `OIKKO_PROBE_MAIL_FROM=verify@<your-domain>` (an SPF record that includes the probe IP)

Run `oikko-email probe-health` to check port 25, PTR, identity and blocklists.
From a home connection expect more `unknown` results from Microsoft 365 and
security gateways (no PTR, Spamhaus PBL). A static IP with a matching PTR fixes
that.
