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

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export TRIVY_CACHE_DIR="$work/database"
trivy image --download-db-only
trivy image --download-java-db-only
flags=(--scanners vuln --format json --skip-db-update --skip-java-db-update --exit-code 0)
trivy fs "${flags[@]}" --output "$REPORTS/repository.json" .
for variant in oubi tpm; do
    layout="$work/$variant"
    mkdir "$layout"
    # Trivy opens OCI layouts as directories and selects the exact recorded digest.
    python3 -c 'import sys, tarfile; a=tarfile.open(sys.argv[1]); a.extractall(sys.argv[2], filter="data")' \
        "$ARCHIVES/$variant.tar" "$layout"
    digest=$(cat "$REPORTS/$variant.digest")
    trivy image "${flags[@]}" --input "$layout@$digest" --output "$REPORTS/$variant.json"
    rm -rf "$layout"
done
