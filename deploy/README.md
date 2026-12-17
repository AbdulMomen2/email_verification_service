# Oikko on the server

The server also runs other sites. Oikko keeps to itself: everything it owns is in this table,
and nothing else was changed.

| What | Where |
| --- | --- |
| Code, one folder per version (git commit) | `/opt/oikko/releases/<version>`, in use: `/opt/oikko/current` |
| Settings | `/etc/oikko/oikko.env`, `/etc/oikko/oikko.toml` |
| Tables | schema `oikko` in the PostgreSQL database `oikkoai`, role `oikko` (local only, no password) |
| Working files | `/var/lib/oikko` |
| Backups, every night, 14 days | `/var/backups/oikko` |
| Change log | `/var/log/oikko/changes.log`; the state before: `before-install.txt` |
| Units | `oikko-*` in `/etc/systemd/system` |
| Operator's tool | `/usr/local/bin/oikko` |

## Changing things

All changes start in the project's git repository; nothing is edited on the server except the
two settings files.

```sh
deploy/deploy.sh ubuntu@144.217.26.250    # from the project: installs the last commit
oikko version                             # on the server: what is running
oikko changes                             # who changed what, and when
oikko rollback <version>                  # back to an earlier one (the last five are kept)
```

A deployment backs up the tables, migrates them (migrations only add) and then switches over.

## Looking after it

```sh
oikko probe-health                        # can this server check mailboxes?
oikko egress                              # checks used today, pauses
oikko report                              # bounces, unknown answers, checks per credit
oikko credits add client@example.com 5000
systemctl list-timers oikko-backup.timer
journalctl -u 'oikko-*' --since today
```

Restore: `sudo -u oikko pg_restore -h /var/run/postgresql -d oikkoai --clean --if-exists -n oikko FILE`

Remove: `sudo /opt/oikko/uninstall.sh` (add `--with-data` to drop the tables and backups too).

## Live mailbox checks

They stay off until these exist and `OIKKO_PROBE_HELO` and `OIKKO_PROBE_MAIL_FROM` are set:

| Where | Record | Value |
| --- | --- | --- |
| DNS | `A probe.oikkoaigrowth.com` | `144.217.26.250` |
| DNS | `MX check.oikkoaigrowth.com` | `10 probe.oikkoaigrowth.com` |
| DNS | `TXT check.oikkoaigrowth.com` | `v=spf1 ip4:144.217.26.250 -all` |
| OVH panel | reverse DNS of `144.217.26.250` | `probe.oikkoaigrowth.com` |
