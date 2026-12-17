#!/usr/bin/env bash
# Put the committed version of this project on the server. Run from this computer:
#   deploy/deploy.sh ubuntu@144.217.26.250
# It refuses uncommitted changes, so every version on the server can be found in git.
set -euo pipefail
server=${1:?usage: deploy/deploy.sh user@server}
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "Commit your changes first." >&2; exit 1; }
version=$(git rev-parse --short=12 HEAD)
box=$(ssh "$server" 'mktemp -d')
git archive --format=tar.gz HEAD pyproject.toml uv.lock README.md src deploy |
  ssh "$server" "cat > $box/code.tar.gz"
scp -q "$(command -v uv)" "$server:$box/uv"
git log -1 --format='%H%n%an%n%cI%n%s' | ssh "$server" "cat > $box/version.txt"
ssh "$server" "mkdir $box/code && tar -xzf $box/code.tar.gz -C $box/code &&
  sudo bash $box/code/deploy/install.sh $box $version; status=\$?; rm -rf $box; exit \$status"
