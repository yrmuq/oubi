#!/usr/bin/env bash
set -euo pipefail

number=${1:?original PR number}
[[ $number =~ ^[1-9][0-9]*$ ]]
pulls="repos/$GITHUB_REPOSITORY/pulls"
pr=$(gh api "$pulls/$number")
if ! jq -e --arg repo "$GITHUB_REPOSITORY" '
    .state == "open" and (.draft | not) and .base.ref == "main" and
    .user.login == "dependabot[bot]" and .head.repo.full_name == $repo and
    (.head.ref | startswith("dependabot/"))
' <<<"$pr" >/dev/null; then
    exit 0
fi
head=$(jq -er '.head.sha' <<<"$pr")
branch=$(jq -er '.head.ref' <<<"$pr")
git fetch origin main deps
git fetch origin "refs/pull/$number/head"
[[ $(git rev-parse FETCH_HEAD) == "$head" ]]
directory=$(mktemp -d)
trap 'rm -rf "$directory"' EXIT
patch="$directory/security.patch"
git diff --binary --full-index "origin/main...$head" > "$patch"
[[ -s $patch ]]
while IFS= read -r -d '' path; do
    case $path in
        Dockerfile|tpm/Dockerfile|tpm/go.mod|tpm/go.sum|requirements.txt|dependencies/*.txt|dependencies/*.json|.github/workflows/*.yml) ;;
        *) echo "Security PR $number also modifies $path. Review it before routing." >&2; exit 1 ;;
    esac
done < <(git diff --no-renames --name-only -z "origin/main...$head")

# Use an isolated index so processing a PR never executes code from its tree.
export GIT_INDEX_FILE="$directory/index"
git read-tree origin/deps
current_head() {
    gh api "$pulls/$number" --jq 'select(.state == "open" and .base.ref == "main") | .head.sha'
}
if git apply --cached --reverse --check "$patch" >/dev/null 2>&1; then
    [[ $(current_head) == "$head" ]]
    gh api --method PATCH "$pulls/$number" -f state=closed >/dev/null
    ref="refs/heads/$branch"
    current=$(gh api "repos/$GITHUB_REPOSITORY/git/matching-refs/heads/$branch" \
      | jq -r --arg ref "$ref" '.[] | select(.ref == $ref) | .object.sha')
    if [[ $current == "$head" ]]; then
        gh api --method DELETE "repos/$GITHUB_REPOSITORY/git/$ref"
    fi
    exit 0
fi

if git diff --binary --full-index "origin/deps...$head" > "$directory/retarget.patch" &&
   cmp -s "$patch" "$directory/retarget.patch"; then
    [[ $(current_head) == "$head" ]]
    if gh api --method PATCH "$pulls/$number" -f base=deps >/dev/null; then
        echo "number=$number" >> "$GITHUB_OUTPUT"
        exit 0
    fi
fi

# Preserve the original PR until the complete patch is verifiable on deps.
if ! git apply --cached --3way "$patch"; then
    echo "Security PR $number conflicts with deps. The original PR stays open." >&2
    exit 1
fi
tree=$(git write-tree)
replacement="automation/security-$number-$tree"
existing=$(gh pr list --base deps --head "$replacement" --json number --jq '.[0].number // empty')
if [[ -z $existing ]]; then
    [[ $(current_head) == "$head" ]]
    commit=$(git -c user.name='github-actions[bot]' \
      -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
      commit-tree "$tree" -p origin/deps -m "Apply the dependency security patch from #$number")
    if ! git ls-remote --exit-code origin "refs/heads/$replacement"; then
        git push origin "$commit:refs/heads/$replacement"
    fi
    existing=$(gh api --method POST "$pulls" -f head="$replacement" -f base=deps \
      -f title="Apply the dependency security patch from #$number" \
      -f body="Carries the dependency patch from #$number to deps for container checks." --jq .number)
fi
[[ $existing =~ ^[1-9][0-9]*$ ]]
echo "number=$existing" >> "$GITHUB_OUTPUT"
