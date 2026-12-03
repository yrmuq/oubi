#!/usr/bin/env bash
set -euo pipefail

sha=${1:?dev commit}
[[ $sha =~ ^[a-f0-9]{40}$ ]]
# Only an explicitly dispatched gate for this commit qualifies.
cutoff=$(date -u -d '6 hours ago' +%FT%TZ)
workflow=trivy.yml
# GitHub cannot dispatch a workflow until it has reached the default branch.
if ! git cat-file -e "$GITHUB_SHA^1:.github/workflows/trivy.yml" 2>/dev/null; then
    workflow=security.yml
fi
runs=$(gh api --method GET "repos/$GITHUB_REPOSITORY/actions/workflows/$workflow/runs" \
    -f event=workflow_dispatch -f branch=dev -f head_sha="$sha" -f status=success)
if ! jq -e --arg sha "$sha" --arg cutoff "$cutoff" '
    any(.workflow_runs[]; .head_sha == $sha and .display_title == ("Pre-release Trivy " + $sha)
        and .created_at >= $cutoff and .conclusion == "success")
' <<<"$runs" >/dev/null; then
    printf 'Dispatch %s on dev with pre_release=%s and wait for a fresh successful scan.\n' "$workflow" "$sha" >&2
    exit 1
fi
