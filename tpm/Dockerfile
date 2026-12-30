FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS test-client
RUN --mount=type=bind,source=dependencies/os-refresh.txt,target=/tmp/os-refresh.txt apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends python3
FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS build

ENV GOTOOLCHAIN=auto
WORKDIR /src
RUN --mount=type=bind,source=dependencies/os-refresh.txt,target=/tmp/os-refresh.txt apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends ca-certificates golang-go swtpm
COPY tpm/go.mod tpm/go.sum ./
RUN go mod download
COPY tpm/*.go tpm/check.sh ./
RUN sh check.sh \
    && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/oubi-tpm . \
    && cp "$(go list -m -f '{{.Dir}}' github.com/google/go-tpm)/LICENSE" /out/LICENSE.go-tpm \
    && cp "$(go list -m -f '{{.Dir}}' golang.org/x/sys)/LICENSE" /out/LICENSE.x-sys \
    && cp "$(go env GOROOT)/LICENSE" /out/LICENSE.go

FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd
LABEL org.opencontainers.image.title="Oubi TPM"
ENV GOMAXPROCS=1
RUN --mount=type=bind,source=dependencies/os-refresh.txt,target=/tmp/os-refresh.txt apt-get update \
    && apt-get upgrade -y --no-install-recommends && rm -f /usr/bin/pebble && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0755 /run/oubi-tpm && install -d -m 0700 /var/lib/oubi-tpm
COPY --from=build /out/oubi-tpm /usr/local/bin/oubi-tpm
COPY --from=build /out/LICENSE.* /usr/share/licenses/oubi-tpm/
COPY LICENSE /usr/share/licenses/oubi-tpm/LICENSE
COPY VERSION /opt/oubi/
COPY --chmod=755 scripts/check-channel.sh /usr/local/bin/
ENTRYPOINT ["/usr/local/bin/check-channel.sh", "/usr/local/bin/oubi-tpm"]
