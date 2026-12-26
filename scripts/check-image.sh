#!/bin/sh
set -eu
case "$VARIANT" in
    default)
        docker run --rm --network none --user "$(id -u):$(id -g)" \
          -e PYTHONPATH=/opt/oubi -v "$PWD:/source:ro" -w /source \
          --entrypoint python "$IMAGE" -m unittest discover -s tests
        sh scripts/smoke-container.sh "$IMAGE" "linux/$ARCH"
        ;;
    tpm)
        docker buildx build --target test-client --load --platform "linux/$ARCH" \
          -t oubi-client:test -f tpm/Dockerfile .
        sh scripts/smoke-tpm.sh "$IMAGE" oubi-client:test
        ;;
    *) echo "OUBI-DOCKER-021: No image checks for variant $VARIANT." >&2; exit 1 ;;
esac
