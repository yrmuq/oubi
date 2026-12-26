# Oubi repository map

## Application

- [oubi_web.py](../oubi_web.py) serves the browser page and JSON API using Python `http.server`. `Handler` routes requests and `App` manages model download, folder counts, job subprocesses, GPU installation confirmation, and the shared image deletion queue. `tag_command` and `sort_command` connect the API to the CLI scripts.
- [oubi_page.html](../oubi_page.html) contains the HTML, CSS, and JavaScript for folder selection, image preview, tag filters, job controls, panel layout, and JSON import and export. It receives startup state from `page_bytes` and uses the `/api/*` routes to refresh or save it.
- [assets/](../assets/) contains the bell logo and web app icons. The [dark](../assets/screenshot-dark.webp) and [light](../assets/screenshot-light.webp) captures illustrate the same Sorting view in the README.
- [oubi_cryptomator.py](../oubi_cryptomator.py) runs Cryptomator CLI, detects the FUSE mount, and owns the browser session that opened it. `Workspace` in [oubi_web.py](../oubi_web.py) selects image, index, and output paths for that session.
- [oubi_schedule.py](../oubi_schedule.py) evaluates cron rules, persists the last run, and uses the Go TPM service in [tpm/](../tpm/) for vault credentials, with systemd-creds for older direct device mappings. [oubi_web.py](../oubi_web.py) reserves and runs the workspace in isolation from browser state.
- [oubi_migration.py](../oubi_migration.py) plans quarter-based moves, relocates original images with their sidecars, and updates stored image paths.
- [oubi_index.py](../oubi_index.py) stores vault folders, images, and searchable tags in a SQLite snapshot inside the vault. It supplies immediate-child file names and tagging status to the folder browser. The tagger and sorter report affected paths to the web process so it can refresh the corresponding entries.
- [oubi_duplicates.py](../oubi_duplicates.py) computes perceptual hashes, finds direct matches, and stores the latest review queue and decisions in the active workspace's SQLite database.
- [oubi_thumbnails.py](../oubi_thumbnails.py) encodes WebP thumbnails and full-size PNG renditions of JPEG XL. It removes encrypted thumbnail cache entries when source files disappear.
- [oubi_files.py](../oubi_files.py) shares image walking, JPEG XL decoding, and tag sidecar paths, and removes preview images and their index entries.
- [oubi_gpu.py](../oubi_gpu.py) manages optional Python environments, installation progress, and GPU smoke tests. [oubi_rocm.py](../oubi_rocm.py) detects AMD architectures through Linux KFD and selects ROCm packages. [oubi_nvidia.py](../oubi_nvidia.py) lists NVIDIA cards through `nvidia-smi` and selects CUDA packages by compute capability and driver.
- [tag_folder.py](../tag_folder.py) downloads and caches PixAI Tagger through Hugging Face Hub, runs inference through Transformers and PyTorch, and writes `tags.csv` and optional `.txt` sidecars.
- [sort_images.py](../sort_images.py) reads `tags.csv` and optional `genders.csv`, groups series, chooses genre and character destinations, and plans, copies, or moves images. It does not load the tagger.
- [languages/](../languages/) provides the English and Russian catalogs. `oubi_web.py` loads and validates the catalogs for the browser. The web interface and CLI scripts share message IDs. [The error catalog](../docs/errors.md) maps them and the Docker, startup and TPM diagnostics to their causes.

## Deployment and packaging

- [Dockerfile](../Dockerfile), [requirements.txt](../requirements.txt), [dependencies/](../dependencies/), and [entrypoint.sh](../entrypoint.sh) define the CPU image, the optional GPU wheel sets and shared constraints, the default model, and web startup.
- [docker-compose.yml](../docker-compose.yml) and [the environment example](../docs/examples/.env) define stable Oubi images with an optional `APP_TAG` pin, host paths, and environment options. The optional [AMD override](../docker-compose.amd.yml) and [NVIDIA override](../docker-compose.nvidia.yml) grant access to host GPUs. `/images` holds source files, `/output` holds sorted results, `/data` holds tag indexes, UI settings, and optional GPU environments, and `/cache` holds model files.
- [docker-compose.cryptomator.yml](../docker-compose.cryptomator.yml) adds the encrypted vault bind and FUSE permissions. [Dockerfile](../Dockerfile) packages the pinned Cryptomator CLI and `fuse3` in the shared image. [cryptomator-runtime.py](../scripts/cryptomator-runtime.py) keeps its FUSE-only Java runtime current.
- [docker-compose.tpm.yml](../docker-compose.tpm.yml) starts the Ubuntu service in [tpm/](../tpm/) with access to the TPM device and host machine ID. Oubi uses its Unix socket for scheduled vault credentials.
- [project.yml](../.github/project.yml) declares both Docker variants and native tests for the shared [yrmuq/.github](https://github.com/yrmuq/.github) workflows. [Local callers](../.github/workflows/) use the shared Docker development workflow for a numbered draft with both images. Trivy publishes one report per target returned by the shared build plan. [Renovate](../renovate.json) inherits the shared policy and tracks the Python pins, GPU channels, Cryptomator CLI and Maven libraries. [The package preview](../.github/workflows/ubuntu.yml) checks published images without releasing. Friday builds use [the dedicated cache input](../dependencies/os-refresh.txt) for Ubuntu updates through [shared automation](https://github.com/yrmuq/.github/commit/68bb666fd821bb36a007865b464934c583e5fcc0).
- [lock-cpu.sh](../scripts/lock-cpu.sh) generates the two CPU lock files and the constraints shared with GPU environments. [update-torch-pins.py](../scripts/update-torch-pins.py) and [update-gpu-pins.py](../scripts/update-gpu-pins.py) manage the CPU and GPU package selections.
- [check-image.sh](../scripts/check-image.sh) runs the candidate application suite and dispatches the [Oubi](../scripts/smoke-container.sh) and [TPM](../scripts/smoke-tpm.sh) startup checks.

## Tests

- [tests/](../tests/) covers application behavior, upgrades and recovery. [Packaging tests](../tests/test_packaging.py) compare the CPU locks to the selected wheels and shared constraints, check the error catalog and exercise Cryptomator download failures. Run [check.sh](../scripts/check.sh) locally. The TPM build also runs [check.sh](../tpm/check.sh) against swtpm.
