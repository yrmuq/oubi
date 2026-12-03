#!/usr/bin/env bash
set -euo pipefail

trusted=$(git rev-parse HEAD)
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git fetch origin deps
git diff --exit-code "$trusted" origin/deps -- scripts oubi_gpu.py oubi_rocm.py oubi_nvidia.py
if [[ -n $SCAN_SOURCE ]]; then
    [[ $SCAN_SOURCE =~ ^[0-9a-f]{40}$ ]]
    git merge-base --is-ancestor "$SCAN_SOURCE" origin/deps
    git switch --detach "$SCAN_SOURCE"
    git diff --exit-code "$trusted" HEAD -- scripts oubi_gpu.py oubi_rocm.py oubi_nvidia.py
    python3 scripts/triage-security.py "$REPORTS" "$SCAN_SOURCE" "$FIXES"
fi
git switch --detach origin/deps
if [[ -n $SCAN_SOURCE && $(git rev-parse HEAD) == "$SCAN_SOURCE" && -f $REPORTS/remaining-waivers.yaml ]]; then
    cp "$REPORTS/remaining-waivers.yaml" .trivyignore.yaml
fi
security_request=false
if [[ -f $FIXES ]] && jq -e '.findings | length > 0' "$FIXES" >/dev/null; then
    security_request=true
fi

report_dir=$(mktemp -d)
trap 'rm -rf "$report_dir"' EXIT
base=$(sh scripts/python-base.sh image)
docker run --rm -v "$report_dir:/report" "$base" \
    python -m pip install --quiet --dry-run --ignore-installed --only-binary=:all: \
    --index-url https://download.pytorch.org/whl/cpu --report /report/resolve.json torch torchvision
python3 scripts/update-torch-pins.py "$report_dir/resolve.json"
python3 scripts/cryptomator-cli.py update dependencies/cryptomator.json
python3 scripts/cryptomator-runtime.py update dependencies/cryptomator-runtime.json
if $security_request; then
    python3 scripts/apply-security-fixes.py "$FIXES"
    if jq -e '.findings | any(.type == "debian" or .type == "alpine")' "$FIXES" >/dev/null; then
        jq -S '[.findings[] | select(.type == "debian" or .type == "alpine")
            | [.advisory,.type,.name,.installed,.fixed]] | unique' "$FIXES" \
            | sha256sum | cut -d ' ' -f 1 > dependencies/os-refresh.txt
    fi
    if jq -e '.go | length > 0' "$FIXES" >/dev/null; then
        go_image=$(awk '$1 == "FROM" && $4 == "build" { print $2 }' tpm/Dockerfile)
        [[ $go_image =~ ^golang:[[:alnum:]._-]+@sha256:[a-f0-9]{64}$ ]]
        mapfile -t modules < <(jq -r '.go | to_entries[] | "\(.key)@\(.value)"' "$FIXES")
        docker run --rm --user "$(id -u):$(id -g)" -e GOCACHE=/tmp/gocache -e GOPATH=/tmp/go \
            -v "$PWD/tpm:/src" -w /src "$go_image" go get "${modules[@]}"
    fi
    jq -r '.python | to_entries[] | "\(.key)>=\(.value)"' "$FIXES" > "$report_dir/patched.txt"
    sh scripts/lock-cpu.sh "$report_dir/patched.txt"
else
    sh scripts/lock-cpu.sh
fi
python3 scripts/update-gpu-pins.py
if git diff --quiet -- dependencies tpm/go.mod tpm/go.sum Dockerfile tpm/Dockerfile .trivyignore.yaml; then
    if $security_request; then
        echo 'The confirmed findings require changes outside the candidate pins.' >> "$GITHUB_STEP_SUMMARY"
    fi
    exit 0
fi
if $security_request; then
    jq '{source,findings}' "$FIXES" > dependencies/security-refresh.txt
fi
git add dependencies tpm/go.mod tpm/go.sum Dockerfile tpm/Dockerfile .trivyignore.yaml
git commit -m 'Refresh dependency locks and system packages'
branch="automation/dependencies-$(git rev-parse 'HEAD^{tree}')"
number=$(gh pr list --base deps --head "$branch" --json number --jq '.[0].number // empty')
if [[ -z $number ]]; then
    number=$(bash scripts/reuse-dependency-pr.sh)
fi
if [[ -z $number ]]; then
    if ! git ls-remote --exit-code origin "refs/heads/$branch" >/dev/null; then
        git push origin "HEAD:refs/heads/$branch"
    fi
    number=$(gh api --method POST "repos/$GITHUB_REPOSITORY/pulls" \
        -f base=deps -f head="$branch" -f title='Refresh dependency locks and system packages' \
        -f body='Automated refresh of dependency pins and verified security fixes.' --jq .number)
fi
[[ $number =~ ^[1-9][0-9]*$ ]]
printf 'number=%s\n' "$number" >> "$GITHUB_OUTPUT"
if $security_request; then
    printf 'fixes=security-plan-%s\n' "$SCAN_SOURCE" >> "$GITHUB_OUTPUT"
fi
