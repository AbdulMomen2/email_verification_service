# Handoff: where Oikko stands (2026-12-28)

Read this first when you pick the work up again. It holds no secrets: keys stay in their private files.

## What is live

- **Site:** https://verify.oikkoai.com, on an OVH server (`ubuntu@144.217.26.250`).
- **Version:** `bdfb2e1fc22c`, deployed from branch `landing-page`. That branch is pushed but **not merged into `main`**. Pressing Deploy on GitHub ships `main`, which would remove the landing page.
- **Latest commit:** `6730610` (adds the connection steps to `docs/MCP.md`).
- **Checks before handoff:**
  - pytest: 1079 passed
  - Ruff lint and format: clean
  - frontend: 14 tests passed, build OK
  - npm audit: 0 vulnerabilities

### Features

- **Landing page:** rendered into the HTML at build time (`scripts/prerender.mjs`). It includes FAQPage structured data, `llms.txt`, a `robots.txt` that names the AI crawlers, and a sitemap with dates.
- **FAQ:** 11 expandable questions, all present in the page's HTML. Links like `/#faq` and `/#pricing` open that section of the public page (`PUBLIC_SECTIONS` in `frontend/src/lib/router.js`).
- **MCP server** at `https://verify.oikkoai.com/mcp/`, with 11 tools. It accepts two kinds of access:
  - **API key**, for Cursor, n8n and similar. The key is in `local-data/server-api-key.txt`.
  - **OAuth 2.1**, for Claude and ChatGPT. It supports finding the sign-in details automatically, self-registration, PKCE S256, the issuer in the redirect, rotating refresh tokens and revocation. Code is in `api/oauth.py` and `saas/oauth_store.py`; tests are in `tests/test_oauth.py`.
  - `OIKKO_PUBLIC_URL=https://verify.oikkoai.com` is set in production.
- **Super-admin section** at `#/admin` (API under `/api/app/admin/*`). It covers overview, workspaces, credits, limits, requests, invites and the checking switch. It shows only to the emails listed in `OIKKO_SUPERADMIN_EMAILS`, **which is not set in production yet**.
- **Mail-server checking is PAUSED** in production (`OIKKO_PROBE_PAUSED=1` in `/etc/oikko/oikko.env`). Checking also pauses by itself when the sender domain is on the Spamhaus DBL blocklist, rechecked every 15 minutes. While it is paused, verify and find answer "unknown"; domain checks, health and list jobs still work.

## Why checking is paused

Spamhaus DBL lists our checking domains, and its servers disagree with each other:

| Domain | Listed on |
|---|---|
| `oikkoaigrowth.com` | 3 of 6 servers |
| `probe.oikkoaigrowth.com` | 5 of 6 servers |
| `check.oikkoaigrowth.com` | 3 of 5 servers |

`oikkoai.com` and the server's IP address are clean. The domain's mail setup is fine (Google mail servers, SPF, DKIM, DMARC set to quarantine). The fix is in `docs/runbooks/blocklists.md`: request delisting, pause the oikkoaigrowth campaigns, and move checking to a separate domain.

## Accuracy so far (101 test leads)

| Run | Valid |
|---|---|
| First run | 54 |
| With Instantly as a second opinion | 92 |
| Apollo | 94 |

- Where both we and Apollo called a lead valid, we picked the same address 77 times out of 86.
- Instantly contradicted none of our answers that a mail server had proven.
- Details are in `docs/research/apollo-vs-oikko-2026-12-25.md` and `docs/research/closing-the-apollo-gap.md` (111 sources).
- Built since then:
  - priors per segment that update themselves (`finder/segments.py`);
  - second opinions spent where the guess is weakest;
  - learning from delivery results (`saas/send_results.py`, command `oikko-email outcomes`);
  - the Internet Archive as an evidence source;
  - a fixed answer key of 99 entries, in `local-data/benchmark/answer-key.jsonl` (top-1 0.434, top-3 0.889).

## Waiting on the user (decisions, not engineering)

1. **Connect Claude:** in claude.ai go to Settings → Connectors → Add custom connector, use the URL `https://verify.oikkoai.com/mcp/`, sign in and click Allow. Report any error. For ChatGPT: Settings → Connectors (developer mode) → Create, with the same URL and OAuth.
2. **Super-admin:** which email goes into `OIKKO_SUPERADMIN_EMAILS`.
3. **Checking domain:** buy a separate checking domain (about $10 a year) before checking is turned back on. Request Spamhaus delisting.
4. **Second opinion in production:** whether to turn on Instantly. If yes, the privacy page must say so.
5. **"Connect Instantly" settings card:** whether to build it. It needs each workspace's key stored encrypted.
6. **More test data:** whether to test new segments (bigger companies, South Asia, the Gulf, Latin America). This may use up to 82 Apollo credits, which renew on 2 Jan.
7. **SEO next steps:** separate topic pages, and submitting the site to Google Search Console and Bing Webmaster Tools.

## Rules to keep

- **Never** turn checking back on without the user's yes.
- Never send mail from the verifier. Keep email addresses and secrets out of logs, chat and source files.
- **Production env file** `/etc/oikko/oikko.env`:
  - must stay `root:oikko 640`;
  - back it up with `sudo cp -p`;
  - append to it with `sudo tee -a`.
- **Deploying by hand:**
  - build the archive in a folder with mode 755, not `mktemp -d`;
  - send it with `ssh ubuntu@144.217.26.250 'cd / && sudo -u oikko-deploy env SSH_ORIGINAL_COMMAND="deploy <sha12> <who> manual" /usr/local/lib/oikko/receive.sh' < archive.tar.gz`.
- Do not put a contact address back on the site.
- **Sign-ups on other platforms:**
  - use the email on the first line of `local-data/email.txt`;
  - the user types every password;
  - ask the user for every 2FA code.
- The emails and statuses in `local-data/proof/people.csv` are fake; never treat them as truth.
- Ask before spending Apollo credits beyond the 98 already approved and used. Instantly has about 967 free-trial credits left.
- Before handing off, run pytest, `ruff check` and `ruff format --check`.

## Useful places

- **Local demo:** `local-data/demo` (start.sh and stop.sh), on port 8766.
- **Proof database on the server:** `~/oikko-proof/pgdata`, port 55440, currently stopped.
- **Research and analysis:** `docs/research/`, `docs/gap-analysis-2026-12-25.md`, `docs/runbooks/blocklists.md`, `docs/MCP.md`.
- **Plan draft:** `~/.claude/plans/6f482aea-7191-440f-a026-6f1abfc8430a-drafts/plan-for-review.md`.
- **Leftover file:** `index.html` at the project root is an unrelated 3D scene file. It was left untouched.
