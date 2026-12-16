# Oikko workspace app

React + Tailwind front end for the signed-in workspace API (`/api/app`). FastAPI
serves the production build from `frontend/dist`. Feral UI elements are used as
accents: the `feral-blob` mascot (sign-in, empty states, confirmations, sign-out),
the `pullcord` dark-mode switch and `torph` animated counters. All are MIT licensed.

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

## What the workspace stores

| Page | Data and actions |
| --- | --- |
| Contact lists | Upload a CSV (all columns kept), rename, describe, delete; add, edit, search, filter, bulk-delete contacts; export with latest decisions. |
| Verification runs | Run a list with a campaign profile; progress, Target/Review/Excluded split, blockers with next actions, stage counts, downloads, "needs verification" file with cost estimate; delete or re-run. Runs are kept until deleted. |
| Mailbox evidence | Import Bouncer, ZeroBounce or generic results with check date and expiry; delete imports. High-risk addresses are suppressed automatically. |
| Suppression | Add, import, search, edit reason, remove and export email and domain entries. |
| Campaigns | Create/edit/pause/complete/delete; readiness checklist; release waves (re-checks suppression and evidence, skips already released); manifests; download wave CSV with company columns; mark sent or cancel; import ESP events; bounce/complaint rates, exact 95% bound and stop rules. |
| Settings | Profile, password, workspace name and default sending domain, campaign profile reference. |

## Checks

```sh
npm --prefix frontend test
npm --prefix frontend run build
```
