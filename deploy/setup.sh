#!/usr/bin/env bash
# One-time setup of the server, as root. Safe to run again after changing a file in deploy/.
# From this computer: deploy/run-setup.sh ubuntu@SERVER
# New versions do not need this: the pipeline brings them, without root (deploy/README.md).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
version=$(cat "$here/SETUP_VERSION" 2>/dev/null || echo unknown)
changes=/var/log/oikko/changes.log
log() {
  echo "$(date -Is) by=${SUDO_USER:-root} setup=$version $*" | tee -a "$changes"
  logger -t oikko-changes "by=${SUDO_USER:-root} setup=$version $*"
}

# ----- two users: one runs the service, one brings new versions and cannot run as root
id oikko >/dev/null 2>&1 ||
  useradd --system --user-group --home-dir /var/lib/oikko --shell /usr/sbin/nologin oikko
id oikko-deploy >/dev/null 2>&1 ||
  useradd --system --user-group --home-dir /opt/oikko --shell /bin/bash oikko-deploy
install -d -m 755 -o oikko-deploy -g oikko-deploy /opt/oikko /opt/oikko/releases
install -d -m 750 -o oikko -g oikko /var/lib/oikko /var/backups/oikko
install -d -m 750 -o root -g oikko /etc/oikko
install -d -m 755 -o root -g root /var/log/oikko /usr/local/lib/oikko

# ----- what was here before, and a change log that can only grow
if [ ! -f /var/log/oikko/before-setup.txt ]; then
  {
    date -Is
    echo "--- enabled services"; systemctl list-unit-files --state=enabled --no-legend --plain
    echo "--- users"; cut -d: -f1 /etc/passwd
    echo "--- nginx"; md5sum /etc/nginx/sites-enabled/* 2>/dev/null || true
    echo "--- postgresql"; md5sum /etc/postgresql/*/main/*.conf 2>/dev/null || true
    (cd / && sudo -u postgres psql -Atc "SELECT rolname FROM pg_roles")
  } > /var/log/oikko/before-setup.txt
fi
if [ ! -f "$changes" ]; then
  install -m 664 -o root -g oikko-deploy /dev/null "$changes"
  chattr +a "$changes" 2>/dev/null || true
fi

# ----- settings: made once, never overwritten
if [ ! -f /etc/oikko/oikko.env ]; then
  # Nobody can sign up until the operator names someone.
  sed -e "s/@SALT@/$(openssl rand -hex 32)/" -e "s/@SIGNUP@/nobody.invalid/" "$here/oikko.env" > /etc/oikko/oikko.env
  chown root:oikko /etc/oikko/oikko.env
  chmod 640 /etc/oikko/oikko.env
  log "created /etc/oikko/oikko.env"
fi
if [ ! -f /etc/oikko/oikko.toml ]; then
  install -m 644 "$here/oikko.toml" /etc/oikko/oikko.toml
  log "created /etc/oikko/oikko.toml"
fi

# ----- database: a role that can only sign in on this machine, and a schema of its own
(cd / && sudo -u postgres psql -v ON_ERROR_STOP=1 -q -d oikkoai) <<'SQL'
SELECT 'CREATE ROLE oikko LOGIN CONNECTION LIMIT 60'
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oikko') \gexec
GRANT CONNECT, TEMPORARY ON DATABASE oikkoai TO oikko;
CREATE SCHEMA IF NOT EXISTS oikko AUTHORIZATION oikko;
COMMENT ON SCHEMA oikko IS 'Oikko email finder and verifier. See /opt/oikko/current/deploy/README.md';
ALTER ROLE oikko IN DATABASE oikkoai SET search_path = oikko;
SQL

# ----- tools owned by root; the pipeline can use them, not change them
install -m 755 "$here/receive.sh" "$here/backup.sh" "$here/uninstall.sh" /usr/local/lib/oikko/
install -m 755 "$here/oikko" /usr/local/bin/oikko
[ ! -f "$here/uv" ] || install -m 755 "$here/uv" /usr/local/lib/oikko/uv
install -m 644 "$here"/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --quiet --now oikko-backup.timer

# ----- what oikko-deploy may do with sudo: act as oikko, and restart Oikko's own units
cat > /etc/sudoers.d/oikko.new <<'SUDO'
oikko-deploy ALL=(oikko) NOPASSWD: ALL
oikko-deploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart oikko-web.service, /usr/bin/systemctl restart oikko-worker.service, /usr/bin/systemctl start oikko-backup.service
SUDO
chmod 440 /etc/sudoers.d/oikko.new
visudo -cqf /etc/sudoers.d/oikko.new
mv /etc/sudoers.d/oikko.new /etc/sudoers.d/oikko

# ----- the pipeline's key can start receive.sh and nothing else
if [ -f "$here/pipeline.pub" ]; then
  install -d -m 755 -o root -g root /etc/ssh/oikko
  echo "restrict,command=\"/usr/local/lib/oikko/receive.sh\" $(cat "$here/pipeline.pub")" \
    > /etc/ssh/oikko/authorized_keys
  chmod 644 /etc/ssh/oikko/authorized_keys
  install -d -m 755 -o root -g root /opt/oikko/.ssh
  ln -sfn /etc/ssh/oikko/authorized_keys /opt/oikko/.ssh/authorized_keys
fi

# ----- web address (deploy/run-setup.sh ... --host NAME): Nginx and a certificate
site=/etc/nginx/sites-available/oikko
put_site() {  # a site Nginx does not accept is taken back, so the other sites keep working
  [ ! -f $site ] || cp $site /tmp/oikko-site.old
  sed "s/@HOST@/$host/g" "$here/nginx/$1" > $site
  ln -sfn $site /etc/nginx/sites-enabled/oikko
  if nginx -t 2>/tmp/oikko-nginx.log; then
    systemctl reload nginx
  else
    cat /tmp/oikko-nginx.log >&2
    if [ -f /tmp/oikko-site.old ]; then cp /tmp/oikko-site.old $site; else rm -f $site /etc/nginx/sites-enabled/oikko; fi
    log "Nginx refused $1; it was taken back"; exit 1
  fi
  rm -f /tmp/oikko-site.old /tmp/oikko-nginx.log
}
if [ -f "$here/HOST" ]; then
  host=$(cat "$here/HOST")
  install -d -m 755 /etc/nginx/oikko /var/lib/oikko-acme
  install -m 644 "$here/nginx/common.conf" "$here/nginx/proxy.conf" /etc/nginx/oikko/
  if [ ! -d "/etc/letsencrypt/live/$host" ]; then
    put_site site-http.conf
    if certbot certonly --quiet --non-interactive --agree-tos --webroot -w /var/lib/oikko-acme \
      -d "$host" --deploy-hook "systemctl reload nginx"; then
      log "certificate for $host, renewed by certbot's own timer"
    else
      log "no certificate for $host yet: does its DNS record point here?"
    fi
  fi
  if [ -d "/etc/letsencrypt/live/$host" ]; then put_site site-https.conf; log "site $host is on"; fi
fi

# ----- the app runs from the first deployment on
if [ -e /opt/oikko/current ]; then systemctl enable --quiet --now oikko-web oikko-worker; fi
log "setup finished"
