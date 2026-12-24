# Gap analysis, 25 Dec 2026

What works, what users cannot see or do yet, and what is missing before a wider launch.
Checks run: 1074 backend tests, 13 frontend tests, production build, dependency audit (0
known vulnerabilities), a scan of all 131 API routes against the web app, and the 101-lead
live proof against Apollo.

## Works

- Finder and verifier end to end; list jobs, credits (1 per valid), limits, suppression,
  access requests, MCP and API, landing page.
- Finder quality on the proof set: 97 of 101 leads answered, 92 valid (Apollo: 94 valid).
- Safety: automatic pause of mail-server checks when our sender domain or IP is listed.

## Built in the backend, not visible to users

| Gap | Who needs it | Fix |
| --- | --- | --- |
| New result kinds have no labels: "confirmed by a second opinion", "server would not answer, confirmed elsewhere", the second-opinion and archive steps | every user reading a result | labels in `verdict.js` |
| Mail-server checks paused: the app does not say so, results just say "unknown" | every user | a notice on Find, Verify and Health |
| Instantly results (`oikko-email outcomes`) are command line only | senders | "Connect Instantly" in Settings (needs a stored, encrypted key per workspace) |
| A workspace's own Instantly key for second opinions | senders who already pay Instantly | same Settings card; used before the platform key |
| Segment learning, answer key, scoreboard | operator | super-admin section |

## Operator work that only exists on the command line

Invites (a root-owned env file), credits, limits, access requests, health, pausing checks,
version. There is no super-admin area in the app.

## Missing before a wider launch

1. A separate checking domain and IP (the campaign domain was listed; see
   `docs/runbooks/blocklists.md`).
2. Super-admin section (this round).
3. Encrypted per-workspace secrets, for the Instantly key.
4. Privacy page: say which outside services see addresses (Instantly, when the second
   opinion is on).
5. The bounce credit-back promise needs connected sending results first.
6. Developer endpoints for bulk upload and local workspaces are API-only by design; document
   them on the API page rather than build screens.

## This round

1. Labels and the paused notice.
2. Super-admin: overview (users, workspaces, lists, credits, requests, checking state and
   blocklists, version), workspaces (credits, limits), access requests, invites, and a
   switch that pauses mail-server checks. Only addresses in `OIKKO_SUPERADMIN_EMAILS` see it;
   every action is audited.
