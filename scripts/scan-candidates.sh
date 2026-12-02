#!/usr/bin/env bash
set -euo pipefail

[[ $SOURCE_SHA =~ ^[0-9a-f]{40}$ ]]
[[ $RELEASE_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
mkdir -p "$REPORTS"
for variant in oubi tpm; do
    python3 scripts/image-manifest.py "$ARCHIVES/$variant.tar" "$SOURCE_SHA" "$RELEASE_VERSION" > "$REPORTS/$variant.digest"
done
printf '%s\n' "$SOURCE_SHA" > "$REPORTS/source"
(cd "$ARCHIVES" && sha256sum oubi.tar tpm.tar) > "$REPORTS/archives.sha256"

database=$(mktemp -d)
trap 'rm -rf "$database"' EXIT
export TRIVY_CACHE_DIR="$database"
trivy image --download-db-only
trivy image --download-java-db-only
flags=(--scanners vuln --format json --skip-db-update --skip-java-db-update --exit-code 0)
trivy fs "${flags[@]}" --output "$REPORTS/repository.json" .
for variant in oubi tpm; do
    trivy image "${flags[@]}" --input "$ARCHIVES/$variant.tar" --output "$REPORTS/$variant.json"
done
