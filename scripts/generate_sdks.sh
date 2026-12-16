#!/usr/bin/env bash
set -euo pipefail

sdk_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
generator_version=7.19.0
generator_sha=3d8140c691410e0004b1bb9b1e431c1293734830f30d6d5922f8e5dbf2e42e19
language=${1:?Choose node, python, go, java, or dotnet}
output=${2:?Choose an output directory}
python_bin=${PYTHON:-python}
cache=${OIKKO_SDK_CACHE:-/tmp/oikko-sdk-toolchain}
mkdir -p "$cache" "$output"
jar="$cache/openapi-generator.jar"
if [[ ! -f $jar ]]; then
  part=$(mktemp "$cache/generator.XXXXXXXX")
  trap 'rm -f -- "$part"' EXIT
  curl --fail --silent --show-error --location --max-time 120 \
    "https://repo.maven.apache.org/maven2/org/openapitools/openapi-generator-cli/$generator_version/openapi-generator-cli-$generator_version.jar" \
    --output "$part"
  printf '%s  %s\n' "$generator_sha" "$part" | sha256sum --check --status
  mv -- "$part" "$jar"
fi
printf '%s  %s\n' "$generator_sha" "$jar" | sha256sum --check --status

case "$language" in
  node) options=(-g typescript-fetch --additional-properties=npmName=@oikko/verification-sdk,npmVersion=1.1.0,supportsES6=true) ;;
  python) options=(-g python --additional-properties=packageName=oikko_verification,projectName=oikko-verification-sdk,packageVersion=1.1.0) ;;
  go) options=(-g go --git-user-id oikko --git-repo-id verification-sdk-go --additional-properties=packageName=oikko,generatorHideTimestamp=true,packageVersion=1.1.0) ;;
  java) options=(-g java --additional-properties=artifactId=oikko-verification-sdk,artifactVersion=1.1.0,groupId=ai.oikko,apiPackage=ai.oikko.api,modelPackage=ai.oikko.model,invokerPackage=ai.oikko.client) ;;
  dotnet) options=(-g csharp --additional-properties=packageName=Oikko.Verification,packageVersion=1.1.0,targetFramework=net8.0) ;;
  *) printf 'Unsupported SDK language: %s\n' "$language" >&2; exit 2 ;;
esac

contract=$(mktemp "$cache/contract.XXXXXXXX.json")
trap 'rm -f -- "$contract"' EXIT
"$python_bin" "$sdk_root/scripts/export_sdk_contract.py" > "$contract"
java -jar "$jar" generate -i "$contract" -o "$output" "${options[@]}" \
  --global-property=apiTests=false,modelTests=false
