# Oikko AI Email Finder and Verifier

Oikko has two independent services that can also run in sequence:

- **Email finder:** person (name plus company domain, website, work email or company name)
  → that person's work email, confirmed through the verifier.
- **Email verifier:** email → a status, with a sub-status, a confidence score and the
  trail of checks behind it. It checks syntax, domain, DNS and the mailbox itself over
  SMTP, and never sends a message.

Use them from the web app, the HTTP API, the command line or an MCP client such as Claude.
Lists can be CSV, TSV, XLSX, JSON or pasted text in any layout; columns are detected.

| Status | Meaning |
| --- | --- |
| `valid` | The mail server confirmed the mailbox. |
| `invalid` | The address is malformed, or its domain or mailbox cannot receive mail. |
| `accept_all` | The domain accepts every address, so the mailbox cannot be confirmed. |
| `risky` | Deliverable in doubt, for example a full mailbox or a low-confidence accept-all. |
| `unknown` | The mail server gave no definite answer (greylisted, blocked, timed out). |
| `do_not_mail` | Suppressed or otherwise unsafe to contact. |
| `not_found` | Finder only: no address could be confirmed for the person. |

## Quick start: demo mode

Demo mode uses a built-in sample mail server, so it needs no mail setup and contacts no
real one. Real addresses show as `invalid` in this mode; use the sample ones below.

You need [uv](https://docs.astral.sh/uv/), Node.js 20 or later and PostgreSQL with an empty
database.

```sh
uv python install 3.12
uv sync --locked
npm --prefix frontend ci
npm --prefix frontend run build

export OIKKO_JOBS_DSN=postgresql://USER@127.0.0.1:5432/oikko   # your database
export OIKKO_PROBE_FIXTURE=1                                   # demo mode
uv run --locked python -m oikko_email.jobs.worker --migrate    # create or update tables
uv run --locked uvicorn oikko_email.api.app:app_from_env --factory --host 127.0.0.1 --port 8766
```

Open http://127.0.0.1:8766 and choose **Create a workspace**. There is no default login.

| Page | Try | Result |
| --- | --- | --- |
| Verify | `known@fixture.example.org` | Valid |
| Verify | `nobody@fixture.example.org` | Invalid |
| Verify | `anyone@catchall.example.org` | Risky |
| Verify | `greylist@fixture.example.org` | Unknown, then retried |
| Find | Jane Doe at `people.example.org` | `jdoe@people.example.org` |

## Command line

`--fixture` uses the sample mail server; `--live` checks real ones (see below). These
commands need no database.

```sh
uv run --locked oikko-email verify-email known@fixture.example.org --fixture
uv run --locked oikko-email find-email "Jane Doe" --domain people.example.org --fixture
uv run --locked oikko-email run-list contacts.csv --output results --fixture   # results is a folder
```

`oikko-email --help` lists every command. `suppression` (the opt-out list) and `canaries`
(provider checks) use the job database.

## API and MCP

The finder and verifier routes are under `/api/v1`, with the schema at
`/api/v1/openapi.json`. Requests need a bearer token whose SHA-256 digest is listed in
`OIKKO_JOB_TOKENS`.

```sh
curl http://127.0.0.1:8766/api/v1/verify \
  -H "Authorization: Bearer $OIKKO_API_KEY" -H "Content-Type: application/json" \
  -d '{"email": "known@fixture.example.org"}'
```

A lookup answers within about 8 seconds. If the mail server is slower, the answer has
`final: false`; read the rest from `/api/v1/lookups/{request_id}`.

To connect Claude, see the [MCP guide](docs/MCP.md).

## Checking real mailboxes

Live checks need a server with outbound port 25 open, a domain you control, and reverse
DNS for the server's IP that matches the probe name. Most home and cloud networks block
port 25. On that server, leave `OIKKO_PROBE_FIXTURE` unset and set:

```sh
export OIKKO_PROBE_HELO=probe.yourdomain.com
export OIKKO_PROBE_MAIL_FROM=verify@yourdomain.com
uv run --locked oikko-email probe-health
```

`probe-health` reports what is still missing. Without this identity the app runs offline:
it checks syntax and DNS, and does not confirm mailboxes.

## Credits

A verified email costs a workspace 1 credit; every other result is free. New workspaces get
100. To show or add credits:

```sh
uv run --locked oikko-email credits show client@example.com
uv run --locked oikko-email credits add client@example.com 5000 --note "December"
```

## Configuration

Copy [.env.example](.env.example) to `.env` (gitignored, mode 600) and add
`--env-file .env` to `uv run`. Keep passwords and tokens out of the repository.

| Setting | Purpose |
| --- | --- |
| `OIKKO_JOBS_DSN`, or `OIKKO_JOBS_HOST` and related | PostgreSQL connection ([hosted setup](docs/POSTGRESQL.md)) |
| `OIKKO_PROBE_FIXTURE` | `1` for demo mode |
| `OIKKO_PROBE_HELO`, `OIKKO_PROBE_MAIL_FROM` | Identity for live checks |
| `OIKKO_JOB_TOKENS` | API token digests mapped to workspaces |
| `OIKKO_SUPPRESSION_SALT` | Optional salt for the opt-out list. Set it before the first opt-out and never change it |
| `OIKKO_LIST_WORKERS` | List workers inside the web process; `0` to run `oikko-email list-worker` separately |
| `OIKKO_CONFIG` | TOML file overriding [defaults.toml](src/oikko_email/defaults.toml), including provider canaries |
| `OIKKO_FEATURE_CAMPAIGNS` | `1` to turn on the campaign add-on |

The campaign add-on (contact lists, runs, waves and outcomes) is off by default. It also
needs its own worker: `uv run --locked python -m oikko_email.jobs.worker`.

## Tests

```sh
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked oikko-email benchmark --finder tests/fixtures/finder_people.csv
npm --prefix frontend test
```

Database tests are skipped unless `OIKKO_TEST_JOBS_DSN` points to a throwaway PostgreSQL
database. Never point it at real data.

## Documentation

- [Architecture](docs/ARCHITECTURE.md): service boundaries
- [Spec progress](docs/spec-gap-report.md): what is built and what comes next
- [Risk, retries, opt-outs and canaries](docs/RISK_AND_RETRY.md)
- [MCP server](docs/MCP.md)
- [PostgreSQL setup](docs/POSTGRESQL.md)
- [Web app guide](frontend/README.md)
- [Build plan](docs/BUILD_PLAN.md): milestones and acceptance gates
- [Project skill](skills/oikko-email-verification/SKILL.md): rules for contributors and agents
