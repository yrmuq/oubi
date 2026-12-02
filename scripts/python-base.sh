#!/bin/sh
set -eu

base=$(awk '$1 == "FROM" && $(NF - 1) == "AS" && $NF == "python-base" { print $2 }' Dockerfile)
version=$(printf '%s\n' "$base" | sed -nE 's/^python:([0-9]+\.[0-9]+)[0-9.]*[-@].*$/\1/p')
if [ -z "$version" ]; then
    echo "Dockerfile must declare a versioned Python base image." >&2
    exit 1
fi
case "${1:-}" in
    image) printf '%s\n' "$base" ;;
    version) printf '%s\n' "$version" ;;
    *) exit 2 ;;
esac
