#!/usr/bin/env bash
# The only thing the pipeline's key can start, as user oikko-deploy:
#   deploy <version> <who> <run>   new code as a .tar.gz on standard input
#   rollback <version> <who> <run>
#   status
set -euo pipefail
umask 022
home=/opt/oikko
read -r action version who run _ <<< "${SSH_ORIGINAL_COMMAND:-status} - - -"
log() {
  echo "$(date -Is) by=$who run=$run $*" | tee -a /var/log/oikko/changes.log
  logger -t oikko-changes "by=$who run=$run $*"  # a second copy this user cannot change
}
fail() { echo "$*" >&2; exit 1; }
for word in "$version" "$who" "$run"; do
  [[ $word =~ ^[A-Za-z0-9._-]{1,80}$ ]] || fail "Bad argument"
done
current() { basename "$(readlink "$home/current" 2>/dev/null || echo none)"; }
as_oikko() { (cd / && sudo -u oikko /usr/local/bin/oikko --here "$@"); }

switch() {  # point at a version, restart what is turned on, and check that it answers
  ln -sfn "$home/releases/$1" "$home/current.new" && mv -T "$home/current.new" "$home/current"
  as_oikko --version >/dev/null || return 1
  for unit in oikko-web oikko-worker; do
    if systemctl is-enabled --quiet $unit 2>/dev/null; then
      sudo systemctl restart $unit.service || return 1
    fi
  done
  if systemctl is-enabled --quiet oikko-web 2>/dev/null; then
    for _ in $(seq 30); do
      curl -fs -o /dev/null -m 3 http://127.0.0.1:8010/readyz && return 0; sleep 1
    done
    return 1
  fi
}

exec 9> "$home/.lock"; flock -n 9 || fail "Another deployment is running"
before=$(current)
case $action in
  status)
    echo "running: $before"; echo "kept:"; ls -1t "$home/releases"
    tail -n 5 /var/log/oikko/changes.log; exit ;;
  rollback)
    [ -x "$home/releases/$version/.venv/bin/oikko-email" ] || fail "Not on the server: $version" ;;
  deploy)
    [[ $version =~ ^[0-9a-f]{12}$ ]] || fail "The version must be a git commit"
    release=$home/releases/$version
    if [ ! -x "$release/.venv/bin/oikko-email" ]; then
      rm -rf "$release.part" "$release"; mkdir "$release.part"
      head -c 100M | tar -xz --no-same-owner --no-same-permissions -C "$release.part"
      mv "$release.part" "$release"
      (cd "$release" && UV_PYTHON_INSTALL_DIR=$home/python UV_CACHE_DIR=$home/cache \
        /usr/local/lib/oikko/uv sync --quiet --locked --no-dev --no-editable --python 3.12)
    fi
    [ "$before" = none ] || sudo systemctl start oikko-backup.service
    # Migrations only add, so the version that is running keeps working meanwhile.
    as_oikko --release "$version" --migrate ;;
  *) fail "Unknown action" ;;
esac

if switch "$version"; then
  log "$action: now $version (before: $before)"
else
  log "$action of $version FAILED its check"
  if [ "$before" != none ] && [ "$before" != "$version" ]; then
    switch "$before" && log "went back to $before"
  elif [ "$before" = none ]; then
    rm -f "$home/current"
  fi
  exit 1
fi
# Keep the running version and four others.
# shellcheck disable=SC2010
ls -1dt "$home"/releases/* | grep -v "/$(current)$" | tail -n +5 | xargs -r rm -rf
