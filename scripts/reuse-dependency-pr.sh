#!/usr/bin/env bash
set -euo pipefail

# Reuse a PR only when it already contains the same changes to the dependency inputs.
mapfile -t paths < <(git diff --name-only HEAD^ HEAD -- dependencies tpm/go.mod tpm/go.sum Dockerfile tpm/Dockerfile .github/actions .github/workflows .trivyignore.yaml \
    ':!dependencies/security-refresh.txt')
if (("${#paths[@]}" == 0)); then
    exit 0
fi
data=$(gh api --paginate "repos/$GITHUB_REPOSITORY/pulls?state=open&base=main&per_page=100")
while IFS=$'\t' read -r number head; do
    [[ $number =~ ^[1-9][0-9]*$ && $head =~ ^[0-9a-f]{40}$ ]]
    git fetch --no-tags origin "refs/pull/$number/head" >&2
    [[ $(git rev-parse FETCH_HEAD) == "$head" ]] || continue
    if git diff --quiet HEAD FETCH_HEAD -- "${paths[@]}"; then
        printf '%s\n' "$number"
        exit 0
    fi
done < <(jq -r --arg repo "$GITHUB_REPOSITORY" '
    .[] | select((.draft | not) and .head.repo.full_name == $repo and
        (.user.login == "dependabot[bot]" or .user.login == "github-actions[bot]"))
    | [.number, .head.sha] | @tsv
' <<<"$data")
