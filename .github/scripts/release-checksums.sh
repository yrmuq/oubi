#!/usr/bin/env bash
set -euo pipefail

repo=${GITHUB_REPOSITORY:?}
version=${RELEASE_VERSION:?}
source_sha=${SOURCE_SHA:?}
image="ghcr.io/$repo"
tag="v$version"
endpoint="repos/$repo/releases/latest"

if [[ ! $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ || ! $source_sha =~ ^[0-9a-f]{40}$ ]]; then
    echo 'OUBI-CI-014: Expected a stable version and its exact source SHA.' >&2
    exit 1
fi

release=$(gh api "$endpoint")
ref=$(gh api "repos/$repo/git/ref/tags/$tag")
if ! jq -e --arg tag "$tag" '.tag_name == $tag and (.draft | not) and (.prerelease | not)' <<<"$release" >/dev/null ||
   ! jq -e --arg sha "$source_sha" '.object.type == "commit" and .object.sha == $sha' <<<"$ref" >/dev/null; then
    printf 'OUBI-CI-014: Latest stable release %s or its tag does not match %s.\n' "$tag" "$source_sha" >&2
    exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

for variant in oubi tpm; do
    prefix=''
    if [[ $variant == tpm ]]; then prefix=tpm-; fi
    version_ref="$image:$prefix$version"
    source_ref="$image:${prefix}sha-$source_sha"
    skopeo inspect --raw --no-creds "docker://$version_ref" > "$work/index.json"
    expected=$(skopeo inspect --raw --no-creds "docker://$source_ref" | sha256sum | cut -d ' ' -f 1)
    digest=$(sha256sum "$work/index.json" | cut -d ' ' -f 1)
    note="$variant image: $image@sha256:$digest"
    if [[ $digest != "$expected" ]] ||
       ! jq -e '.manifests | type == "array" and length > 0' "$work/index.json" >/dev/null ||
       ! jq -e --arg note "$note" '.body | split("\n") | index($note) != null' <<<"$release" >/dev/null; then
        printf 'OUBI-CI-015: OCI index for %s does not match the source tag and release notes.\n' "$version_ref" >&2
        exit 1
    fi
    printf '%s  %s\n' "$digest" "$version_ref" >> "$work/SHA256SUMS"
done

checksum="sha256:$(sha256sum "$work/SHA256SUMS" | cut -d ' ' -f 1)"
if jq -e '.assets | length == 0' <<<"$release" >/dev/null; then
    gh release upload "$tag" "$work/SHA256SUMS" --repo "$repo"
fi
if ! gh api "$endpoint" | jq -e --arg tag "$tag" --arg digest "$checksum" '
    .tag_name == $tag and (.assets | length == 1) and
    (.assets[0] | .name == "SHA256SUMS" and .state == "uploaded" and .digest == $digest)
' >/dev/null; then
    printf 'OUBI-CI-016: Release %s must have one SHA256SUMS asset matching %s.\n' "$tag" "$checksum" >&2
    exit 1
fi
