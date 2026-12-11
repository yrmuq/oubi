#!/bin/sh
set -eu

if git diff --quiet "$1" "$2" -- . ':!.github/**' ':!README.md' ':!docs/**' ':!chit/**' \
        ':!assets/**' ':!.trivyignore.yaml' ':!VERSION'; then
    printf 'false\n'
else
    status=$?
    [ "$status" -eq 1 ] || exit "$status"
    printf 'true\n'
fi
