#!/bin/sh
set -eu

if ! command -v skopeo >/dev/null 2>&1; then
    sudo apt-get -o Acquire::Retries=3 update
    sudo apt-get -o Acquire::Retries=3 install -y --no-install-recommends skopeo
fi
