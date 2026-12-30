FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS cryptomator
ARG TARGETARCH

RUN --mount=type=bind,source=dependencies/os-refresh.txt,target=/tmp/os-refresh.txt apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends ca-certificates python3 unzip
COPY scripts/cryptomator-cli.py scripts/cryptomator-runtime.py dependencies/cryptomator*.json /tmp/
RUN python3 /tmp/cryptomator-cli.py download /tmp/cryptomator.json /tmp/cryptomator-cli.zip --architecture "$TARGETARCH" \
    && unzip -q /tmp/cryptomator-cli.zip -d /opt \
    && python3 /tmp/cryptomator-runtime.py install /tmp/cryptomator-runtime.json /opt/cryptomator-cli

FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd
ARG TARGETARCH
LABEL org.opencontainers.image.title="Oubi"
ARG PYTHON_VERSION=3.14
ENV PATH="/opt/oubi-python/bin:$PATH"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/cache \
    HUGGINGFACE_HUB_CACHE=/cache \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN --mount=type=bind,source=dependencies/os-refresh.txt,target=/tmp/os-refresh.txt apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates fuse3 libdrm-amdgpu1 libelf1t64 libgomp1 libnuma1 \
        python${PYTHON_VERSION}-venv systemd libtss2-esys-3.0.2-0t64 libtss2-rc0t64 libtss2-mu-4.0.1-0t64 libtss2-tcti-device0t64 tzdata udev \
    && rm -f /usr/bin/pebble \
    && rm -rf /var/lib/apt/lists/*

# The shared codec is available to the CPU and GPU runtimes.
COPY dependencies/pip.txt dependencies/cpu-*.lock.txt dependencies/jxl.txt /tmp/
RUN case "$TARGETARCH" in amd64|arm64) ;; *) echo 'OUBI-DOCKER-001: Unsupported architecture.' >&2; exit 1 ;; esac \
    && python${PYTHON_VERSION} -m venv /opt/oubi-python \
    && pip install --no-cache-dir --only-binary=:all: --no-deps -r /tmp/pip.txt \
    && pip install --no-cache-dir --only-binary=:all: --require-hashes --no-deps \
        --extra-index-url https://download.pytorch.org/whl/cpu -r "/tmp/cpu-$TARGETARCH.lock.txt" \
    && pip check \
    && pip install --no-cache-dir --no-deps --only-binary=:all: --target /opt/oubi -r /tmp/jxl.txt \
    && python -m pip uninstall --yes pip

COPY requirements.txt /opt/oubi/requirements.txt
COPY dependencies/gpu.json dependencies/pip.txt dependencies/shared.txt dependencies/default-model.txt /opt/oubi/dependencies/

COPY --from=cryptomator /opt/cryptomator-cli /opt/cryptomator-cli
RUN ln -s /opt/cryptomator-cli/bin/cryptomator-cli /usr/local/bin/cryptomator-cli
RUN install -d -m 1777 /mnt/oubi-crypt

# fusermount3 resolves the default Compose UID through the user database.
RUN if ! getent group 1000 >/dev/null; then groupadd --gid 1000 oubi; fi \
    && if ! getent passwd 1000 >/dev/null; then \
        useradd --uid 1000 --gid 1000 --no-create-home --no-log-init --home-dir /data --shell /usr/sbin/nologin oubi; \
    fi

COPY VERSION tag_folder.py sort_images.py oubi_files.py oubi_index.py oubi_duplicates.py oubi_thumbnails.py oubi_cryptomator.py oubi_gpu.py oubi_rocm.py oubi_nvidia.py oubi_schedule.py oubi_migration.py oubi_web.py oubi_page.html /opt/oubi/
COPY assets /opt/oubi/assets
COPY languages /opt/oubi/languages
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 755 /usr/local/bin/entrypoint.sh /opt/oubi/tag_folder.py /opt/oubi/sort_images.py /opt/oubi/oubi_web.py

RUN case "$(cat /opt/oubi/VERSION)" in *-dev.*) install -d -o 1000 -g 1000 /data /cache /images /output ;; esac
WORKDIR /data
COPY --chmod=755 scripts/check-channel.sh /usr/local/bin/
ENTRYPOINT ["/usr/local/bin/check-channel.sh", "/usr/local/bin/entrypoint.sh"]
