#!/bin/sh
set -eu

base=$(awk '$1 == "FROM" && NF == 2 { print $2 }' Dockerfile)
version=$(sed -nE 's/^ARG PYTHON_VERSION=([0-9]+\.[0-9]+)$/\1/p' Dockerfile)
if [ -z "$version" ]; then
    echo "OUBI-DOCKER-020: Dockerfile must declare PYTHON_VERSION as major.minor." >&2
    exit 1
fi
case "${1:-}" in
    image) printf '%s\n' "$base" ;;
    version) printf '%s\n' "$version" ;;
    *) echo "OUBI-DOCKER-023: Expected image or version as the Python base query." >&2; exit 2 ;;
esac
