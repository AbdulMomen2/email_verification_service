# Oikko AI Email Finder and Verifier

Oikko has two independent services that can also run in sequence:

- **Email verifier:** email → `valid`, `invalid`, `accept_all`, `risky`, `unknown` or `do_not_mail`, with a
  sub-status, a confidence score and the trail of checks behind it. It runs syntax, domain,
  DNS and SMTP RCPT checks and never sends a message.
- **Email finder:** person (name plus company domain, website or company) → the person's
  email, verified through the verifier.

List jobs accept any CSV, TSV, XLSX, pasted or JSON input with auto-detected column mapping.
An MCP server exposes both services. The earlier campaign workflow (profiles, waves, releases,
outcomes) is an optional add-on enabled with `OIKKO_FEATURE_CAMPAIGNS=1`.

## Local development

Install Python 3.12 with uv and sync the project environment.

```sh
uv python install 3.12
uv sync --locked
uv run --locked oikko-email --help
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
```

See [architecture](docs/ARCHITECTURE.md) for boundaries.
See the [build plan](docs/BUILD_PLAN.md) for milestones, acceptance gates and progress.
See the [dashboard guide](frontend/README.md) for the React build, Python API and container setup.
The repository maintains the [Oikko email verification skill](skills/oikko-email-verification/SKILL.md).
