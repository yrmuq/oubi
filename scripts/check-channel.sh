#!/bin/sh
set -eu
version=$(cat /opt/oubi/VERSION)
case "$version" in
    *-dev.*) channel=dev ;;
    *) channel=stable ;;
esac
if [ "$channel" != "${OUBI_CHANNEL:-stable}" ]; then
    echo "OUBI-DOCKER-024: The image channel does not match the deployment." >&2
    exit 78
fi
exec "$@"
