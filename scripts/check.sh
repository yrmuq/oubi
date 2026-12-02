#!/bin/sh
set -eu

if [ "${1:-}" != --shell ]; then
    python -m unittest discover -s tests
fi
sh tests/bump-version.test.sh
sh -n entrypoint.sh
sh -n scripts/smoke-container.sh
sh -n scripts/smoke-tpm.sh
sh -n scripts/sync-deps.sh
sh -n scripts/lock-cpu.sh
sh -n scripts/python-base.sh
sh -n tpm/check.sh
bash -n scripts/publish-image.sh
bash -n scripts/route-security-pr.sh

sh -n scripts/install-oci-tools.sh
bash -n scripts/scan-candidates.sh
bash -n scripts/verify-release-scan.sh
bash -n scripts/propose-dependencies.sh
bash -n scripts/reuse-dependency-pr.sh
