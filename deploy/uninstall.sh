#!/usr/bin/env bash
# Removes everything install.sh made. The tables, backups and change log stay unless you add
# --with-data. Nothing else on the server is touched.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run with sudo" >&2; exit 1; }
systemctl disable --now oikko-backup.timer oikko-web oikko-worker 2>/dev/null || true
rm -f /etc/systemd/system/oikko-*.{service,timer} /usr/local/bin/oikko
systemctl daemon-reload
echo "$(date -Is) by=${SUDO_USER:-root} uninstalled $*" >> /var/log/oikko/changes.log
if [ "${1:-}" = --with-data ]; then
  sudo -u postgres psql -v ON_ERROR_STOP=1 -d oikkoai -c "DROP SCHEMA IF EXISTS oikko CASCADE" \
    -c "DROP OWNED BY oikko" -c "DROP ROLE oikko"
  rm -rf /etc/oikko /var/lib/oikko /var/backups/oikko
  userdel oikko
fi
rm -rf /opt/oikko
