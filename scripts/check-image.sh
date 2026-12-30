#!/bin/sh
set -eu
case "$VERSION" in
    *-dev.*) OUBI_CHANNEL=dev; wrong=stable ;;
    *) OUBI_CHANNEL=stable; wrong=dev ;;
esac
export OUBI_CHANNEL
result=0
docker run --rm --network none --entrypoint /usr/local/bin/check-channel.sh -e OUBI_CHANNEL="$wrong" "$IMAGE" /bin/true || result=$?
if [ "$result" != 78 ]; then
    echo "OUBI-SMOKE-035: The wrong channel did not stop before startup." >&2
    exit 1
fi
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
