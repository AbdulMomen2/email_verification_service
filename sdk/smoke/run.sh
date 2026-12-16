#!/usr/bin/env bash
set -euo pipefail

smoke_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
language=${1:?Choose node, python, go, java, or dotnet}
generated=$(cd -- "${2:?Supply the generated SDK directory}" && pwd)
python_bin=${PYTHON:-python}
smoke_work=$(mktemp -d /tmp/oikko-sdk-smoke.XXXXXXXX)
server_pid=
cleanup() {
  if [[ -n $server_pid ]]; then
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
  fi
  rm -rf -- "$smoke_work"
}
trap cleanup EXIT

"$python_bin" -m uvicorn fixture:app --app-dir "$smoke_dir" --host 127.0.0.1 --port 0 --no-access-log \
  >"$smoke_work/server.log" 2>&1 &
server_pid=$!
fixture_url=
for ((attempt=0; attempt<100; attempt++)); do
  fixture_url=$(sed -nE 's|.*running on (http://127\.0\.0\.1:[0-9]+).*|\1|p' "$smoke_work/server.log")
  if [[ -n $fixture_url ]]; then break; fi
  if ! kill -0 "$server_pid" 2>/dev/null; then break; fi
  sleep 0.05
done
if [[ -z $fixture_url ]]; then cat "$smoke_work/server.log" >&2; exit 1; fi
export OIKKO_SDK_URL="$fixture_url"
export OIKKO_SDK_TOKEN=local-sdk-smoke

cd "$smoke_work"
case "$language" in
  node)
    npm --prefix "$generated" install --ignore-scripts --no-package-lock --save-dev typescript@5.9.3
    npm --prefix "$generated" run build
    npm pack --ignore-scripts "$generated" --pack-destination "$smoke_work"
    npm install --ignore-scripts --no-package-lock "$smoke_work"/oikko-verification-sdk-*.tgz
    cp "$smoke_dir/node.cjs" .
    node node.cjs
    ;;
  python)
    "$python_bin" -m venv consumer
    consumer/bin/python -m pip install "$generated"
    consumer/bin/python "$smoke_dir/python.py"
    ;;
  go)
    export GOCACHE="$smoke_work/gocache"
    cp "$smoke_dir/go.go" main.go
    go mod init oikko.example/sdk-smoke
    go mod edit -require=github.com/oikko/verification-sdk-go@v1.1.0
    go mod edit "-replace=github.com/oikko/verification-sdk-go=$generated"
    go mod tidy
    go run .
    ;;
  java)
    maven_repo="$smoke_work/maven"
    mvn -B -q -Dmaven.repo.local="$maven_repo" -f "$generated/pom.xml" -Dmaven.test.skip=true install
    mkdir -p src/main/java
    cp "$smoke_dir/Smoke.java" src/main/java/
    cp "$smoke_dir/pom.xml" .
    mvn -B -q -Dmaven.repo.local="$maven_repo" compile \
      org.codehaus.mojo:exec-maven-plugin:3.5.0:java -Dexec.mainClass=Smoke
    ;;
  dotnet)
    export NUGET_PACKAGES="$smoke_work/nuget"
    dotnet pack "$generated/src/Oikko.Verification/Oikko.Verification.csproj" -o packages
    cp "$smoke_dir/Program.cs" "$smoke_dir/Smoke.csproj" .
    dotnet restore Smoke.csproj --source "$smoke_work/packages" --source https://api.nuget.org/v3/index.json
    dotnet run --project Smoke.csproj --no-restore
    ;;
  *) printf 'Unsupported SDK language: %s\n' "$language" >&2; exit 2 ;;
esac
printf '%s SDK clean-install throttle smoke passed\n' "$language"
