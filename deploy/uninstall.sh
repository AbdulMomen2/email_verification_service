#!/usr/bin/env bash
# Removes what setup.sh made. Tables, settings, backups and the change log stay unless you add
# --with-data. Nothing else on the server is touched.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run with sudo" >&2; exit 1; }
echo "$(date -Is) by=${SUDO_USER:-root} uninstall ${1:-}" >> /var/log/oikko/changes.log
systemctl disable --quiet --now oikko-backup.timer oikko-web oikko-worker 2>/dev/null || true
rm -f /etc/systemd/system/oikko-*.service /etc/systemd/system/oikko-*.timer
rm -rf /etc/sudoers.d/oikko /etc/ssh/oikko /usr/local/bin/oikko /opt/oikko
systemctl daemon-reload
rm -rf /etc/nginx/sites-enabled/oikko /etc/nginx/sites-available/oikko /etc/nginx/oikko /var/lib/oikko-acme
if nginx -t 2>/dev/null; then systemctl reload nginx; fi
userdel oikko-deploy 2>/dev/null || true
if [ "${1:-}" = --with-data ]; then
  (cd / && sudo -u postgres psql -v ON_ERROR_STOP=1 -d oikkoai \
    -c "DROP SCHEMA IF EXISTS oikko CASCADE" -c "DROP OWNED BY oikko" -c "DROP ROLE oikko")
  rm -rf /etc/oikko /var/lib/oikko /var/backups/oikko
  userdel oikko 2>/dev/null || true
fi
rm -rf /usr/local/lib/oikko
