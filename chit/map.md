# Oubi repository map

## Application

- [oubi_web.py](../oubi_web.py) serves the browser page and JSON API using Python `http.server`. `Handler` routes requests and `App` manages model download, folder counts, job subprocesses, GPU installation confirmation, and the shared image deletion queue. `tag_command` and `sort_command` connect the API to the CLI scripts.
- [oubi_page.html](../oubi_page.html) contains the HTML, CSS, and JavaScript for folder selection, image preview, tag filters, job controls, panel layout, and JSON import and export. It receives startup state from `page_bytes` and uses the `/api/*` routes to refresh or save it.
- [assets/](../assets/) contains the shared Oubi bell logo and shortcut icons served with the web interface.
- [oubi_cryptomator.py](../oubi_cryptomator.py) runs Cryptomator CLI, detects the FUSE mount, and owns the browser session that opened it. `Workspace` in [oubi_web.py](../oubi_web.py) selects image, index, and output paths for that session.
- [oubi_schedule.py](../oubi_schedule.py) evaluates cron rules, persists the last run, and uses `systemd-creds` to protect scheduled vault passwords. [oubi_web.py](../oubi_web.py) reserves and runs the workspace in isolation from browser state.
- [oubi_migration.py](../oubi_migration.py) plans quarter-based moves, relocates original images with their sidecars, and updates stored image paths.
- [oubi_index.py](../oubi_index.py) stores vault folders, images, and searchable tags in a SQLite snapshot inside the vault. It supplies immediate-child file names and tagging status to the folder browser. The tagger and sorter report affected paths to the web process so it can refresh the corresponding entries.
- [oubi_duplicates.py](../oubi_duplicates.py) computes perceptual hashes, finds direct matches, and stores the latest review queue and decisions in the active workspace's SQLite database.
- [oubi_thumbnails.py](../oubi_thumbnails.py) encodes WebP thumbnails and full-size PNG renditions of JPEG XL. It removes encrypted thumbnail cache entries when source files disappear.
- [oubi_files.py](../oubi_files.py) shares image walking, JPEG XL decoding, and tag sidecar paths, and removes preview images and their index entries.
- [oubi_gpu.py](../oubi_gpu.py) manages optional Python environments, installation progress, and GPU smoke tests. [oubi_rocm.py](../oubi_rocm.py) detects AMD architectures through Linux KFD and selects ROCm packages. [oubi_nvidia.py](../oubi_nvidia.py) lists NVIDIA cards through `nvidia-smi` and selects CUDA packages by compute capability and driver.
- [tag_folder.py](../tag_folder.py) downloads and caches PixAI Tagger through Hugging Face Hub, runs inference through Transformers and PyTorch, and writes `tags.csv` and optional `.txt` sidecars.
- [sort_images.py](../sort_images.py) reads `tags.csv` and optional `genders.csv`, groups series, chooses genre and character destinations, and plans, copies, or moves images. It does not load the tagger.
- [languages/](../languages/) provides the English and Russian catalogs. `oubi_web.py` loads and validates the catalogs for the browser. Both CLI scripts use its `text` function for log messages.

## Deployment and packaging

- [Dockerfile](../Dockerfile), [requirements.txt](../requirements.txt), [dependencies/](../dependencies/), and [entrypoint.sh](../entrypoint.sh) define the CPU image, the optional GPU wheel sets and shared constraints, the default model, and web startup.
- [docker-compose.yml](../docker-compose.yml) and [the environment example](../docs/examples/.env) define the pinned Oubi image, host paths, and environment options. The optional [AMD override](../docker-compose.amd.yml) and [NVIDIA override](../docker-compose.nvidia.yml) grant access to host GPUs. `/images` holds source files, `/output` holds sorted results, `/data` holds tag indexes, UI settings, and optional GPU environments, and `/cache` holds model files.
- [docker-compose.cryptomator.yml](../docker-compose.cryptomator.yml) adds the encrypted vault bind and FUSE permissions. [Dockerfile](../Dockerfile) packages the pinned Cryptomator CLI and `fuse3` in the shared image. [cryptomator-runtime.py](../scripts/cryptomator-runtime.py) keeps its FUSE-only Java runtime current.
- [docker-compose.tpm.yml](../docker-compose.tpm.yml) starts the Ubuntu service in [tpm/](../tpm/) with access to the TPM device and host machine ID. Oubi uses its Unix socket for scheduled vault credentials.
- [image.yml](../.github/workflows/image.yml) validates `dev` pushes and publishes a draft for program changes. [release.yml](../.github/workflows/release.yml) handles feature releases, [weekly-release.yml](../.github/workflows/weekly-release.yml) handles stable patch releases, and [sync-main.yml](../.github/workflows/sync-main.yml) integrates `main` into `dev`. [publish-image.yml](../.github/workflows/publish-image.yml) builds, scans, and publishes OCI archives.
- [trivy.yml](../.github/workflows/trivy.yml) selects and builds read-only scan targets. [scan-candidates.yml](../.github/workflows/scan-candidates.yml) scans the repository and OCI archives for both Trivy runs and stable publication. [trivy-scheduled.yml](../.github/workflows/trivy-scheduled.yml) scans `main` weekly and hands its reports to [triage-security.py](../scripts/triage-security.py). [trivy-waivers.py](../scripts/trivy-waivers.py) uses Trivy's native filtering to evaluate temporary waivers. [dependency-pr.yml](../.github/workflows/dependency-pr.yml) checks and merges eligible dependency changes against `main`.
- [dependabot.yml](../.github/dependabot.yml) groups version updates and [platform-updates.yml](../.github/workflows/platform-updates.yml) updates GitHub runner labels. [release-cutoff.py](../scripts/release-cutoff.py) selects the original weekly snapshot from GitHub ref activity.
- [VERSION](../VERSION) and [bump-version.sh](../scripts/bump-version.sh) track and allocate release versions. [publish-image.sh](../scripts/publish-image.sh) verifies image metadata and updates GitHub Releases and GHCR aliases. [release-checksums.yml](../.github/workflows/release-checksums.yml) publishes and verifies stable OCI index checksums. [smoke-container.sh](../scripts/smoke-container.sh) checks startup through the container entrypoint.

## Tests

- [tests/](../tests/) covers the tagger helpers, sorter rules, web API helpers, persistent UI settings, and version increments. Run [check.sh](../scripts/check.sh) for the full local suite.
