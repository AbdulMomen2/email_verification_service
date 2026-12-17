#!/usr/bin/env bash
# Runs setup.sh on the server: deploy/run-setup.sh ubuntu@SERVER [pipeline-key.pub]
# Only committed files are used, so the change log can name the exact version.
set -euo pipefail
server=${1:?usage: deploy/run-setup.sh user@server [pipeline-key.pub]}
key=${2:-}
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain deploy)" ] || { echo "Commit the changes in deploy/ first." >&2; exit 1; }
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
git archive HEAD deploy | tar -x -C "$work"
git rev-parse --short=12 HEAD > "$work/deploy/SETUP_VERSION"
cp "$(command -v uv)" "$work/deploy/uv"
[ -z "$key" ] || cp "$key" "$work/deploy/pipeline.pub"
tar -cz -C "$work" deploy | ssh "$server" \
  'set -e; box=$(mktemp -d); trap "rm -rf $box" EXIT; tar -xz -C "$box"; sudo bash "$box/deploy/setup.sh"'
