#!/usr/bin/env bash
set -euo pipefail

[[ $SOURCE_SHA =~ ^[a-f0-9]{40}$ ]]
[[ $RELEASE_VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ $TARGET_ARCH == amd64 || $TARGET_ARCH == arm64 ]]
mkdir -p "$REPORTS"
printf '%s\n' "$SOURCE_SHA" > "$REPORTS/source"
printf 'linux/%s\n' "$TARGET_ARCH" > "$REPORTS/platform"
printf '{}\n' > "$REPORTS/no-ignore.yaml"
(cd "$ARCHIVES" && sha256sum oubi.tar tpm.tar) > "$REPORTS/archives.sha256"

work=$(mktemp -d)
printf 'cache=%s\n' "$work/database" >> "$GITHUB_OUTPUT"
for variant in oubi tpm; do
    digest=$(python3 scripts/image-manifest.py "$ARCHIVES/$variant.tar" "$SOURCE_SHA" "$RELEASE_VERSION" "$TARGET_ARCH")
    printf '%s\n' "$digest" > "$REPORTS/$variant.digest"
    layout="$work/$variant"
    mkdir "$layout"
    # Trivy selects the exact recorded manifest in the unpacked OCI layout.
    python3 -c 'import sys, tarfile; a=tarfile.open(sys.argv[1]); a.extractall(sys.argv[2], filter="data")' \
        "$ARCHIVES/$variant.tar" "$layout"
    printf '%s=%s@%s\n' "$variant" "$layout" "$digest" >> "$GITHUB_OUTPUT"
done
