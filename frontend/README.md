# Oikko web app

React and Tailwind front end for the signed-in API (`/api/app`). FastAPI serves the
production build from `frontend/dist`. Icons are Lucide; the Figtree font is bundled.

## Run locally

```sh
npm --prefix frontend ci
npm --prefix frontend run build
uv sync --locked
export OIKKO_JOBS_DSN=postgresql://USER@127.0.0.1:5432/oikko   # your PostgreSQL
uv run --locked python -m oikko_email.jobs.worker --migrate     # create tables once
uv run --locked python -m oikko_email.jobs.worker &             # processes verification runs
uv run --locked uvicorn oikko_email.api.app:app_from_env --factory --host 127.0.0.1 --port 8766
```

Open http://127.0.0.1:8766 and create a workspace. For front-end work, run
`npm --prefix frontend run dev`; Vite proxies `/api` to port 8766.

API tokens (`OIKKO_JOB_TOKENS`) are optional and only needed for the `/api/v1`
machine API. The browser uses an HttpOnly session cookie and sends an
`X-Oikko-Client: web` header on every change.

For an existing PostgreSQL server, use the
[hosted database setup](../docs/POSTGRESQL.md).

## Pages

| Page | What it does |
| --- | --- |
| Find | Name and company (domain, website, work email or name) to a work email. Results are saved, searchable, exportable and can be checked again. |
| Verify | Up to 100 emails at once; more become a list. Same saved results table. |
| Lists | Upload or paste rows, set the columns, then verify, find, or both. Live progress, filters, sort, search, export, stop, resume, recheck unknown rows. |
| Blocked | Addresses and domains that are never checked, found or exported. |
| Health | Every mail check with what to do about it, hourly history, changes and run now. |
| Usage, Settings | Daily counts; profile, password, workspace and the activity log. |
| Campaigns | Optional add-on (`OIKKO_FEATURE_CAMPAIGNS=1`): contact lists, runs, evidence, campaigns. |

## How it is put together

- `lib/router.js`: hash routes. Filters, page and the open result are in the URL.
- `lib/api.js`: every request, its timeout, and the message shown for each failure. Losing
  the server shows a bar (`ui/connection.jsx`); pages reload when it answers again.
- `ui/kit.jsx`: shared controls. `ui/Results.jsx`: filters, sort, columns and
  selection for every results table (`ui/grid.jsx`). `ui/Lookups.jsx`: Find and Verify. `ui/ResultPanel.jsx`: the details panel.
- Colours come from the variables in `styles.css`. Chrome is neutral; colour marks verdicts
  and the main action.

## Checks

```sh
npm --prefix frontend test
npm --prefix frontend run build
```
