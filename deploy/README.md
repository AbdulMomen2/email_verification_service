# Oikko on the server

The server also runs other sites. Oikko keeps to itself: it owns what is in this table, and
nothing else is changed.

| What | Where |
| --- | --- |
| Code, one folder per version (git commit), the last five | `/opt/oikko/releases/<version>`; in use: `/opt/oikko/current` |
| Settings | `/etc/oikko/oikko.env`, `/etc/oikko/oikko.toml` |
| Tables | schema `oikko` in the PostgreSQL database `oikkoai`; role `oikko`, local only, no password |
| Working files | `/var/lib/oikko` |
| Backups, nightly and before each deployment, 14 days | `/var/backups/oikko` |
| Change log | `/var/log/oikko/changes.log`, copy in `journalctl -t oikko-changes`; the state before: `before-setup.txt` |
| Units | `oikko-web`, `oikko-worker`, `oikko-backup.timer` in `/etc/systemd/system` |
| Tools | `/usr/local/bin/oikko`, `/usr/local/lib/oikko` |
| Users | `oikko` runs the service, `oikko-deploy` brings new versions; neither is an administrator |

## How a change gets there

1. Push to `main` on GitHub. **Tests** runs: code style, all tests with 50 simulated clients,
   the web app. A red run cannot be deployed.
2. GitHub > Actions > **Deploy** > Run workflow. It tests again, sends that commit to the
   server, backs up the tables, migrates them (migrations only add), switches over and checks
   that it answers. If not, it goes back to the version before by itself.
3. To go back by hand: the same button with **rollback** and a version; **status** lists them.

Nothing is edited on the server except the two settings files. After changing
`oikko.env`: `sudo systemctl restart oikko-web oikko-worker`.

The pipeline's key can start `receive.sh` and nothing else. It cannot become administrator,
read the settings, or touch the other sites.

## Setting it up

Once, and again only after a change to `deploy/` (units, users, tools):

```sh
ssh-keygen -t ed25519 -N '' -C oikko-pipeline -f pipeline-key
deploy/run-setup.sh ubuntu@144.217.26.250 --key pipeline-key.pub --host app.example.com
ssh-keyscan -t ed25519 144.217.26.250     # compare with the server before trusting it
```

In the GitHub repository, Settings > Secrets and variables > Actions:

| Kind | Name | Value |
| --- | --- | --- |
| Secret | `SERVER_SSH_KEY` | the content of `pipeline-key`; delete the file afterwards |
| Variable | `SERVER_HOST` | `144.217.26.250` |
| Variable | `SERVER_HOST_KEY` | `ssh-ed25519 AAAA...` from `ssh-keyscan` |

The app listens on 127.0.0.1:8010 with Nginx in front (`/etc/nginx/sites-available/oikko`,
`/etc/nginx/oikko`). The certificate comes from Let's Encrypt and renews itself. Run the setup
again after the first deployment, or once the DNS record of the host exists: it does what is
still missing. Who may create an account is `OIKKO_SIGNUP_ALLOW` in `oikko.env`.

## Looking after it

```sh
oikko changes                # who changed what, and when
oikko invite jane@client.com # may create an account (an address or a whole domain)
oikko version
oikko probe-health           # can this server check mailboxes?
oikko egress                 # checks used today, pauses
oikko report                 # bounces, unknown answers, checks per credit
oikko credits add client@example.com 5000
journalctl -u 'oikko-*' --since today
systemctl list-timers oikko-backup.timer
```

Restore:
`sudo -u oikko pg_restore -h /var/run/postgresql -d oikkoai --clean --if-exists -n oikko FILE`

Remove: `sudo /usr/local/lib/oikko/uninstall.sh` (`--with-data` also drops the tables, settings
and backups).

## Live mailbox checks

They stay off until these records exist and `OIKKO_PROBE_HELO` and `OIKKO_PROBE_MAIL_FROM` are
set in `oikko.env`:

| Where | Record | Value |
| --- | --- | --- |
| DNS | `A probe.oikkoaigrowth.com` | `144.217.26.250` |
| DNS | `MX check.oikkoaigrowth.com` | `10 probe.oikkoaigrowth.com` |
| DNS | `TXT check.oikkoaigrowth.com` | `v=spf1 ip4:144.217.26.250 -all` |
| OVH panel | reverse DNS of `144.217.26.250` | `probe.oikkoaigrowth.com` |
