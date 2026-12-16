#!/bin/sh
set -eu
if [ "${1:-}" != --shell ]; then
    python3 -m unittest discover -s tests
fi
for script in entrypoint.sh scripts/*.sh tpm/check.sh; do
    sh -n "$script"
done
