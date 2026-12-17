#!/usr/bin/env bash
# Runs setup.sh on the server:
#   deploy/run-setup.sh ubuntu@SERVER [--key pipeline-key.pub] [--host app.example.com]
# Only committed files are used, so the change log can name the exact version.
set -euo pipefail
server=${1:?usage: deploy/run-setup.sh user@server [--key FILE.pub] [--host NAME]}
shift
key='' host=''
while [ $# -gt 0 ]; do
  case $1 in
    --key) key=$(realpath "$2") ;;
    --host) host=$2; [[ $host =~ ^[a-z0-9.-]+$ ]] || { echo "Not a host name: $host" >&2; exit 1; } ;;
    *) echo "Unknown option $1" >&2; exit 1 ;;
  esac
  shift 2
done
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain deploy)" ] || { echo "Commit the changes in deploy/ first." >&2; exit 1; }
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
git archive HEAD deploy | tar -x -C "$work"
git rev-parse --short=12 HEAD > "$work/deploy/SETUP_VERSION"
cp "$(command -v uv)" "$work/deploy/uv"
[ -z "$key" ] || cp "$key" "$work/deploy/pipeline.pub"
[ -z "$host" ] || echo "$host" > "$work/deploy/HOST"
tar -cz -C "$work" deploy | ssh "$server" \
  'set -e; box=$(mktemp -d); trap "rm -rf $box" EXIT; tar -xz -C "$box"; sudo bash "$box/deploy/setup.sh"'
