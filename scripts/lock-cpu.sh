#!/bin/sh
set -eu

python_version=$(sh scripts/python-base.sh version)

if [ "$#" -gt 1 ]; then
    echo "OUBI-DOCKER-022: Expected at most one CPU constraints file." >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    set -- --constraint "$1"
fi

for target in 'amd64 x86_64' 'arm64 aarch64'; do
    architecture=${target% *}
    platform=${target#* }
    uv pip compile "$@" requirements.txt dependencies/cpu-wheels.txt --upgrade \
        --no-header --no-annotate --generate-hashes --only-binary=:all: \
        --python-version "$python_version" --python-platform "${platform}-manylinux_2_40" \
        --index https://download.pytorch.org/whl/cpu --default-index https://pypi.org/simple \
        --index-strategy unsafe-best-match --output-file "dependencies/cpu-$architecture.lock.txt" >/dev/null
done

awk '/^[[:alnum:]][[:alnum:]._-]*==/ && !/^torch(vision)?==/ {print $1}' \
    dependencies/cpu-amd64.lock.txt > dependencies/shared.txt
