#!/usr/bin/env bash
set -euo pipefail

[[ $SCAN_SOURCE =~ ^[0-9a-f]{40}$ && $(git rev-parse HEAD) == "$SCAN_SOURCE" ]]
[[ $(git ls-remote origin refs/heads/main | cut -f 1) == "$SCAN_SOURCE" ]]
report_dir=$(mktemp -d)
trap 'rm -rf "$report_dir"' EXIT
fixes="$report_dir/security-plan.json"
python3 scripts/triage-security.py "$REPORTS" "$SCAN_SOURCE" "$fixes" "$UPDATE_KIND"
if [[ $UPDATE_KIND == minor ]]; then
    if [[ -f $report_dir/waivers.yaml ]]; then cp "$report_dir/waivers.yaml" .trivyignore.yaml; fi
    uv run --no-project --python "$(sh scripts/python-base.sh version)" --with 'pip==26.3' \
        python -m pip install --quiet --dry-run --ignore-installed --only-binary=:all: \
        --index-url https://download.pytorch.org/whl/cpu --report "$report_dir/resolve.json" 'torch<3' 'torchvision<1'
    python3 scripts/update-torch-pins.py "$report_dir/resolve.json"
    python3 scripts/cryptomator-cli.py update dependencies/cryptomator.json
    python3 scripts/cryptomator-runtime.py update dependencies/cryptomator-runtime.json
fi
has_fixes=false
if jq -e '.findings | length > 0' "$fixes" >/dev/null; then
    has_fixes=true
    python3 scripts/apply-security-fixes.py "$fixes"
    if jq -e '.findings | any(.type == "ubuntu" or (.type == "gobinary" and .name == "stdlib"))' "$fixes" >/dev/null; then
        jq -S '[.findings[] | select(.type == "ubuntu" or (.type == "gobinary" and .name == "stdlib")) | [.advisory,.type,.name,.installed,.fixed]] | unique' \
            "$fixes" | sha256sum | cut -d ' ' -f 1 > dependencies/os-refresh.txt
    fi
    mapfile -t modules < <(jq -r '.go | to_entries[] | "\(.key)@\(.value)"' "$fixes")
    if (( ${#modules[@]} )); then (cd tpm && go get "${modules[@]}"); fi
fi
if [[ $UPDATE_KIND == minor ]] || $has_fixes; then
    python3 scripts/patch-constraints.py "$fixes" "$UPDATE_KIND" > "$report_dir/constraints.txt"
    sh scripts/lock-cpu.sh "$report_dir/constraints.txt"
fi
if [[ $UPDATE_KIND == minor ]]; then python3 scripts/update-gpu-pins.py; fi
if git diff --quiet -- dependencies tpm/go.mod tpm/go.sum .trivyignore.yaml; then exit 0; fi
if $has_fixes; then
    jq '{source,findings}' "$fixes" > dependencies/security-refresh.txt
fi
git add dependencies tpm/go.mod tpm/go.sum .trivyignore.yaml
if [[ $UPDATE_KIND == major ]]; then
    bash scripts/propose-pr.sh security 'Fix security findings requiring major updates'
else
    bash scripts/propose-pr.sh security 'Refresh dependency locks and apply verified non-major security fixes'
fi
