# Oikko on a server

One server with Docker and the Compose plugin. It runs the database, the web app, the list
workers, HTTPS (Caddy) and a nightly backup.

## Before installing

1. Look at what already runs there: `docker ps`, `ss -ltnp`, `df -h`, `free -h`.
2. Outbound port 25: `nc -vz gmail-smtp-in.l.google.com 25`
3. The server's IP must not be on a blocklist: <https://check.spamhaus.org>

## DNS

With `app.example.com` for the app, `check.example.net` as the check domain and `SERVER_IP`:

| Where | Record | Value |
| --- | --- | --- |
| Your DNS | `A app.example.com` | `SERVER_IP` |
| Your DNS | `A probe.check.example.net` | `SERVER_IP` |
| Your DNS | `MX check.example.net` | `10 probe.check.example.net` |
| Your DNS | `TXT check.example.net` | `v=spf1 a:probe.check.example.net -all` |
| OVH panel, reverse DNS of the IP | | `probe.check.example.net` |

## Install

```sh
cd deploy
cp .env.example .env && chmod 600 .env        # then fill it in
mkdir -p secrets backups && chmod 700 secrets backups
openssl rand -hex 32 > secrets/db_password
printf 'db:5432:oikko:oikko:%s\n' "$(cat secrets/db_password)" > secrets/pgpass
chmod 600 secrets/* && sudo chown 10001 secrets/pgpass   # the app runs as user 10001
docker compose build
docker compose run --rm web /app/.venv/bin/python -m oikko_email.jobs.worker --migrate
docker compose up -d
docker compose ps
```

Set `OIKKO_PROBE_HELO=probe.check.example.net` and
`OIKKO_PROBE_MAIL_FROM=verify@check.example.net` only when the DNS records above answer, then
`docker compose up -d` and `docker compose exec worker /app/.venv/bin/oikko-email probe-health`.

## Daily use

```sh
alias oikko='docker compose exec worker /app/.venv/bin/oikko-email'
oikko credits add client@example.com 5000 --note "December"
oikko limits show client@example.com
oikko egress            # checks used today, pauses
oikko report            # bounces, unknown answers, checks per earned credit
docker compose logs -f worker
```

Update: `git pull`, `docker compose build`, the migrate line above, `docker compose up -d`.
Lists that are running go on afterwards.

## Restore a backup

Backups are in `deploy/backups`; copy them to another machine too.

```sh
docker compose stop web worker
docker compose exec -T db dropdb -U oikko --force oikko
docker compose exec -T db createdb -U oikko oikko
docker compose exec -T db pg_restore -U oikko -d oikko < backups/oikko-2026-12-17.dump
docker compose up -d
```

## Other services on this server

If ports 80 and 443 are taken by another web server, leave it alone: set `HTTP_PORT` and
`HTTPS_PORT` in `.env` to free ports and let that server pass `OIKKO_HOST` on to them.
