#!/usr/bin/env bash
# Runs on the server, as root, from deploy.sh. Safe to run again: it only adds what is missing.
# Everything it makes is listed in deploy/README.md and removed by uninstall.sh.
set -euo pipefail
box=$1 version=$2
home=/opt/oikko release=$home/releases/$version
log() { echo "$(date -Is) by=${SUDO_USER:-root} version=$version $*" | tee -a /var/log/oikko/changes.log; }

# ----- user and folders
id oikko >/dev/null 2>&1 || useradd --system --home-dir /var/lib/oikko --shell /usr/sbin/nologin oikko
install -d -m 755 "$home" "$home/releases"
install -d -m 750 -o oikko -g oikko /var/lib/oikko /var/backups/oikko
install -d -m 750 -o root -g oikko /etc/oikko
install -d -m 755 /var/log/oikko
[ -f /var/log/oikko/before-install.txt ] || {
  { date -Is; echo "--- services"; systemctl list-unit-files --state=enabled --no-legend --plain
    echo "--- users"; cut -d: -f1 /etc/passwd; echo "--- nginx"; md5sum /etc/nginx/sites-enabled/*
    echo "--- postgresql roles"; sudo -u postgres psql -Atc "SELECT rolname FROM pg_roles"
    md5sum /etc/postgresql/18/main/*.conf; } > /var/log/oikko/before-install.txt 2>&1
  log "first install; state before it is in /var/log/oikko/before-install.txt"
}

# ----- settings: made once, never overwritten
[ -f /etc/oikko/oikko.env ] || {
  sed "s/@SALT@/$(openssl rand -hex 32)/" "$box/code/deploy/oikko.env" > /etc/oikko/oikko.env
  chown root:oikko /etc/oikko/oikko.env; chmod 640 /etc/oikko/oikko.env
  log "created /etc/oikko/oikko.env"
}
[ -f /etc/oikko/oikko.toml ] || {
  install -m 644 "$box/code/deploy/oikko.toml" /etc/oikko/oikko.toml; log "created /etc/oikko/oikko.toml"
}

# ----- database: a role without a password (local socket only) and its own schema
sudo -u postgres psql -v ON_ERROR_STOP=1 -q -d oikkoai <<'SQL'
SELECT 'CREATE ROLE oikko LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oikko') \gexec
CREATE SCHEMA IF NOT EXISTS oikko AUTHORIZATION oikko;
COMMENT ON SCHEMA oikko IS 'Oikko email finder and verifier. Managed by /opt/oikko; see its README.';
ALTER ROLE oikko IN DATABASE oikkoai SET search_path = oikko;
ALTER ROLE oikko CONNECTION LIMIT 60;
GRANT CONNECT, TEMPORARY ON DATABASE oikkoai TO oikko;
SQL

# ----- code
if [ ! -x "$release/.venv/bin/oikko-email" ]; then
  rm -rf "$release"; cp -r "$box/code" "$release"; cp "$box/version.txt" "$release/VERSION"
  install -m 755 "$box/uv" "$home/uv"
  (cd "$release" && UV_PYTHON_INSTALL_DIR=$home/python UV_CACHE_DIR=$home/cache \
    "$home/uv" sync --quiet --locked --no-dev --no-editable --python 3.12)
  chmod -R go+rX "$home"
  log "installed the code in $release"
fi
install -m 755 "$release/deploy/oikko" /usr/local/bin/oikko
install -m 755 "$release/deploy/uninstall.sh" "$home/uninstall.sh"
install -m 644 "$release/deploy/README.md" "$home/README.md"

# ----- nightly backup
install -m 644 "$release"/deploy/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --quiet --now oikko-backup.timer

# ----- switch over: back up, migrate, then point `current` at the new version
before=$(basename "$(readlink -f "$home/current" 2>/dev/null)" 2>/dev/null || true)
if [ -n "$before" ] && [ "$before" != "$version" ]; then systemctl start oikko-backup.service; fi
(cd /var/lib/oikko && sudo -u oikko env $(grep -v '^#' /etc/oikko/oikko.env | xargs) \
  "$release/.venv/bin/python" -m oikko_email.jobs.worker --migrate)
ln -sfn "$release" "$home/current"
for unit in oikko-web oikko-worker; do  # only once they have been turned on
  if systemctl is-enabled --quiet $unit 2>/dev/null; then systemctl restart $unit; fi
done
log "now running $version (before: ${before:-nothing})"
ls -1dt "$home"/releases/* | tail -n +6 | xargs -r rm -rf  # keep the last five
