#!/bin/sh
set -eu

python_version=$(sh scripts/python-base.sh version)

if [ "$#" -gt 1 ]; then
    exit 2
fi
if [ "$#" -eq 1 ]; then
    set -- --constraint "$1"
fi

uv pip compile "$@" requirements.txt dependencies/cpu-wheels.txt --upgrade \
    --no-header --no-annotate --generate-hashes --only-binary=:all: \
    --python-version "$python_version" --python-platform x86_64-manylinux_2_36 \
    --index https://download.pytorch.org/whl/cpu --default-index https://pypi.org/simple \
    --index-strategy unsafe-best-match --output-file dependencies/cpu.lock.txt >/dev/null

awk '/^[[:alnum:]][[:alnum:]._-]*==/ && !/^torch(vision)?==/ {print $1}' \
    dependencies/cpu.lock.txt > dependencies/shared.txt
