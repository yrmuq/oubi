<div align="center">

  <img src="assets/logo.webp" width="64" height="64" alt="Golden Oubi bell">
  <h1>oubi</h1>

  [![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
  [![Image](https://img.shields.io/badge/ghcr.io-image-2496ED?logo=docker&logoColor=white)](https://github.com/yrmuq/oubi/pkgs/container/oubi)

</div>

---

> [!NOTE]
> Oubi is in active development. Bugs and changes to saved settings are possible. If you edit files outside Oubi, use **Recount images** to refresh the folder and tag index.

---

`oubi` tags anime images with [PixAI Tagger](https://huggingface.co/pixai-labs/pixai-tagger-v1.0) and sorts them by series, rating, character, and genre. The self-hosted web interface uses Python's `http.server`. It saves tags separately from sorting rules so you can reorganize a library without running the model again.

<table align="center"><tr><td align="center"><img src="assets/screenshot-dark.webp" alt="Dark Theme"><br>Dark Theme</td><td align="center"><img src="assets/screenshot-light.webp" alt="Light Theme"><br>Light Theme</td></tr></table>

---

## Features

- Tag images locally on the CPU or a supported GPU. After the first model download, you can work offline.
- Process JPEG, PNG, WebP, BMP, GIF, and JPEG XL images manually or on a schedule.
- Find visually similar images across selected folders with Duplicates. Compare pairs side by side, keep either copy, delete both, or mark the pair as different.
- Plan a sort from `tags.csv`, then copy or move images. Numbered pages stay in their series and original art can be sorted by configured genres.
- Open a Cryptomator vault and choose whether sorted images stay inside it or go to the usual output folder.
- Filter the preview by tags, correct character genders through `genders.csv`, and customize the layout, theme, and language.

---

<details>
<summary><h2>Configuration</h2></summary>

| Input | Action |
| :--- | :--- |
| Folder tile | Click to select a source folder. Double-click or press Right Arrow to open it and see its subfolders and images. Hover over the folder badges to see the tagging and sorting counts. A green badge marks a tagged image and a white badge marks an untagged image. Use the up arrow to return to the parent folder. |
| Square selection button | Select the current folder, including its own files and all visible subfolders. Click again to clear the selection. Deselecting one subfolder switches to the remaining subfolders and leaves out files directly in the current folder. Oubi asks before dropping those files. |
| Tile size and order | Resize tiles with the slider. Folders always come first, with untagged images first among the files by default. The order button switches between this order and name order. Both modes compare names by symbols, numbers, then letters. |
| Image tile | Click to open the image in the preview. Press and hold, right-click, or press Shift+F10 on a focused tile to open its delete action. Confirm the file name before deleting. |
| Trash icon on the preview | Confirm permanent removal of the current image and add it to the deletion queue. |
| `Recount images` | Rescan the active workspace. |
| Queue | Show pending removals from the preview, image tiles, and Duplicates. The counter shows active operations and the red exclamation mark indicates an error. |
| Duplicate previews | Scroll over either image to zoom both and drag either zoomed image to move both. Click to open the full-screen comparison with the same controls. |
| Preview mode icon | Switch between the gallery of selected folders and the latest tagging result. Starting a job opens the work view. |
| `Identify` | Show the live count of images found in the selected folders, then the progress of checking existing tags and tagging the remaining images. |
| `Tagging device` | Choose CPU, AMD, or NVIDIA. Oubi selects an available installed GPU when the page opens. |
| `GPU support version` | Choose a saved version beside the AMD or NVIDIA selector. Oubi tests it on the card before saving the choice. If the test fails, the active version stays selected. |
| `Install` / `Uninstall` | Install the recommended version or remove all saved versions for the selected GPU. Confirm with `y` or cancel with `n` in the terminal. Shared CUDA packages stay available while another configured card uses them. |
| `Gallery` / `Duplicates` / `Sorting` | Start in Gallery on first use, then cycle through Duplicates and Sorting. Gallery hides sorting controls and badges. Returning to Sorting clears the active filters. |
| Panel borders | Drag a divider to resize adjacent panels. Oubi saves the layout for the next visit. |
| Language and theme | Choose a language or follow the browser. Cycle through Light, Dark and Auto to set the theme or follow the system. |
| `Import` / `Export` | Transfer favorites from the active library or the panel layout as JSON. Import merges favorites and replaces the panel layout. |
| Hold an image tag | Add or remove the tag from favorites. The Gallery groups saved tags by character or event. |
| `Sort` | Copy the selected folders' tagged images into their destinations. Set `OUBI_MOVE=1` to move them. Allow space for a full copy before removal. If interrupted before removal, originals and completed copies can coexist. Each series gets a unique directory and the highest rating of its pages. |
| Lock icon | Unlock or lock the Cryptomator vault from the folder controls. |
| Schedules | Run identification, duplicate search, or both in the background. View the last run and its result. |
| **Migration** | In Sorting mode, move images and their tag sidecars into folders by modification date. |
| `Sort destination` | With the vault open, choose the destination for both sorting and its plan. |
| `Sort plan` | Show destination paths before copying or moving. A plan may write `unknown_genders.txt`. |
| `+` / `−` | Add a genre field or remove the last one, keeping at least one field available. |
| `OUBI_FORCE=1` | Retag selected images and replace their TXT files when TXT export is enabled. |
| `OUBI_NO_TXT=1` | Skip writing tag sidecars. Resume from the CSV alone. |
| `OUBI_NSFW_FROM` | Use `q` to include `rating:q` and `rating:e`, or `e` to include only `rating:e`. |
| `OUBI_COPY_TXT=1` | Include tag sidecars at the destination. A move keeps the original CSV records under `moved-tags/` beside the source CSV. With export off, that archive also keeps the original sidecars. |
| `OUBI_BATCH_SIZE` | Set the number of images in a model pass. The CPU default is `1`. |
| `OUBI_MODEL` | Use a Hugging Face model ID or a model directory visible to the container. Oubi checks the Hub revision at startup and uses it for both manual and scheduled jobs. If the download fails, Oubi can use a complete cached revision. A local directory needs a valid `config.json` and all weight files. |
| `OUBI_GENRE_1`–`OUBI_GENRE_20` | Set initial genre tags in order. A saved genre list in the web interface takes precedence. |

**Identify** and scheduled jobs skip images with an existing sidecar such as `tags/photo.jpg.txt`, even when the image is missing from `tags.csv`. Sorting still needs categorized CSV entries. With `OUBI_NO_TXT=1`, identification resumes from the CSV alone. The preview and search prefer that entry and leave existing text files untouched.

Put optional gender overrides in `genders.csv` under the data directory as headerless rows like `hatsune_miku,f`. Copy entries from `unknown_genders.txt` into that file, add `f` or `m`, then sort again.

</details>

---

## Installation & Usage

### Architecture & Format Support

| Architecture | Status |
| :--- | :---: |
| `x86_64` | ✅ |
| `arm64` | ✅ |

The container uses CPU inference by default. On Linux x86_64 with compatible hardware, the web interface can install optional ROCm or CUDA packages in the data volume.

### Release Scheme

Manual releases increase the major version for breaking changes, the minor version for compatible features, and the patch version for fixes alone. Eligible weekly dependency and security updates also increase the patch version. Use the [latest stable release](https://github.com/yrmuq/oubi/releases/latest) for regular use and the [release list](https://github.com/yrmuq/oubi/releases) for versioned images.

Renovate targets `main`. Trivy checks the repository and both images on Fridays at 09:00 UTC. At 17:00 UTC the weekly workflow checks for eligible dependency changes and available Ubuntu upgrades across Oubi and TPM build stages on both architectures. Package upgrades alone can trigger a patch release. [Check Ubuntu updates](https://github.com/yrmuq/oubi/actions/workflows/ubuntu.yml) previews upgrades without publishing. Stable publication promotes the scanned images. Fixable High and Critical findings block publication, subject to approved temporary waivers and weekly deferrals for breaking upgrades.

### Docker / Self-Hosting

Put the [Compose file](docker-compose.yml) and [environment example](docs/examples/.env) in the same folder. For a new installation copy the example to `.env` and fill in the paths, `LOCATION`, `PUID` and `PGID`. On upgrade keep the existing `.env`, Compose project name, bind mounts and named volumes. Keep the same host and TPM keys for scheduled vault jobs.

The main service uses `ghcr.io/yrmuq/oubi:${APP_TAG:-latest}`. Leave `APP_TAG` unset to follow stable releases, including major upgrades. To pin both images, set `APP_TAG` in `.env` to a published tag including its `v` prefix. Use the Compose files from that release.

If you used `oubi:tpm-*` through v0.8.0, replace the old override with the [TPM Compose override](docker-compose.tpm.yml) from the release you are installing. It pulls `ghcr.io/yrmuq/oubi-tpm:${APP_TAG:-latest}`. Follow the [scheduled job instructions](#scheduled-jobs) to update both services together.

Create the host directories for `/data`, `/cache`, and `/output`, and give your configured container user write access. The user also needs write access to the source folder when writing sidecars or moving originals.

Before an update, finish active jobs, empty the deletion queue, close the vault and back up your data and vault.

To install or update the standard service, run these commands in the Compose directory. If you use an override, include the same files in both commands as shown below for your setup.

```bash
docker compose pull
docker compose up -d
```

Open `http://YOUR_SERVER:8080`, choose source folders, and use `Identify`, `Sort plan`, or `Sort`. To use a different host port, edit the left side of `8080:8080` under `ports` in the Compose file. For example, `8095:8080` opens Oubi on port `8095`. The application downloads model weights into `/cache` on startup. If the selected model requires Hugging Face authentication, set `HF_TOKEN` in your local `.env`.

The web interface has no built-in login. Keep it on a trusted network and use authenticated HTTPS for remote access.

Oubi writes tag sidecars, copies sorted images, and uses the `q` NSFW cutoff by default. Add a tagging or sorting override under `environment` in the Compose file only when you want to change that behavior.

| Container Path | Purpose |
| :--- | :--- |
| `/images` | Source images and optional tag sidecars. Keep this mount path because saved indexes use it. |
| `/output` | Sorted images. |
| `/data` | Saved tags, sorting history, gender overrides, web settings, and downloaded GPU environments. |
| `/cache` | Downloaded model weights, kept across image updates. |
| `/var/lib/oubi-tpm` | Host key in the optional TPM service volume. |

#### Updating persistent data

- **Model weights** stay in `/cache`. Allow one online startup to record a complete model revision for offline use.
- **GPU packages** stay in `/data`. On startup and after a successful installation, Oubi keeps up to two versions per AMD architecture or NVIDIA card. A new install keeps the version you were using as a fallback. Allow space for the download until the GPU test passes. After upgrading from 0.9.x, select a compatible saved version or click **Install** for the recommended one. If an older version is active, you can also choose **Install recommended version…** in the version list. Scheduled identification continues to use the CPU.
- **Saved tags and comparisons** survive image updates. On startup or vault unlock, Oubi checks for interrupted changes recorded by this version. If a replacement file prevents recovery, keep both versions and resolve the conflict before retrying. On the first **Identify** run after upgrading, Oubi keeps the last CSV row for each path. Run **Duplicates** again to rebuild older vault comparisons using content hashes.

#### AMD GPU tagging

Use the [AMD Compose override](docker-compose.amd.yml). The Linux Docker host needs a compatible GPU and an AMD driver that exposes `/dev/kfd` and the card's render device. Run the following commands on the server that runs Docker. See the [ROCm Docker guide](https://rocm.docs.amd.com/projects/install-on-linux/en/docs-7.2.0/how-to/docker.html) for how device access works.

1. List graphics cards and their render devices. If `lspci` is missing, install the `pciutils` package on the server.

   ```bash
   lspci -D | grep -Ei 'VGA|3D|Display'
   ls -l /dev/dri/by-path/*-render
   ```

   Find your AMD card in the first list and note its PCI address at the start of the line. If it starts with `0000:03:00.0`, look for `pci-0000:03:00.0-render` in the second list. A link ending in `-> ../renderD128` means the device is `/dev/dri/renderD128`. Put that full path in `OUBI_AMD_RENDER_DEVICE`. Use the number shown for your own card.

2. Read the numeric group ID for each device. Replace `/dev/dri/renderD128` with the path you found.

   ```bash
   stat -c '%n %g' /dev/kfd /dev/dri/renderD128
   ```

   The number after `/dev/kfd` goes into `OUBI_KFD_GID`. The number after your render device goes into `OUBI_RENDER_GID`. If both numbers are the same, enter that number for both variables.

3. Fill the three AMD settings in `.env`. For example, if your device is `renderD128` and both group IDs are `105`, use:

   ```dotenv
   OUBI_AMD_RENDER_DEVICE=/dev/dri/renderD128
   OUBI_KFD_GID=105
   OUBI_RENDER_GID=105
   ```

   If either device is missing, check that the AMD driver is active on the host before starting the AMD override.

```bash
docker compose -f docker-compose.yml -f docker-compose.amd.yml pull
docker compose -f docker-compose.yml -f docker-compose.amd.yml up -d
```

Leave `OUBI_ROCM_ARCH=auto` to let Oubi detect the exposed AMD card. To find the code before installing the AMD packages, choose `Auto` in the AMD dropdown and click `Install`. The terminal shows the selected ROCm architecture, such as `gfx1102` for a Radeon RX 7600. Enter `n` if you only want to look up the code. To make that architecture the default selection, enter the code as `OUBI_ROCM_ARCH` in `.env`. Oubi stores ROCm packages in `/data/rocm`. The model cache is shared between the CPU and GPU tagging environments.

#### NVIDIA GPU tagging

Use the [NVIDIA Compose override](docker-compose.nvidia.yml). The Linux Docker host needs a working NVIDIA driver and [NVIDIA Container Toolkit configured for Docker](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html).

Run `nvidia-smi -L` on the Docker host to check that the driver sees your cards. The NVIDIA override exposes them through the Container Toolkit. Pick the card by name in the Oubi header.

```bash
docker compose -f docker-compose.yml -f docker-compose.nvidia.yml pull
docker compose -f docker-compose.yml -f docker-compose.nvidia.yml up -d
```

With `Auto`, Oubi chooses a compatible card. It selects a PyTorch CUDA build using the card's compute capability and driver version. A downloaded build in `/data/nvidia` is shared by cards that use the same CUDA packages. Each selected card still runs its own GPU test.

#### Cryptomator vaults

Use the [Cryptomator Compose override](docker-compose.cryptomator.yml) on a Linux host with FUSE. Set `OUBI_CRYPT` in `.env` to the full path on the server of the directory containing `vault.cryptomator`. The container user needs write access to that directory. FUSE requires a user name for the configured UID inside the container. The image provides one for the default UID `1000`.

```bash
docker compose -f docker-compose.yml -f docker-compose.cryptomator.yml pull
docker compose -f docker-compose.yml -f docker-compose.cryptomator.yml up -d
```

If the browser loses its vault session, enter the password and confirm closing the old session. Unlock again to open the vault in this browser. Oubi waits for active work to finish before allowing a session to close.

The standard Oubi image includes Cryptomator CLI and `fuse3`. The override mounts encrypted files at `/crypt` and enables FUSE access. It grants `SYS_ADMIN` and selects `apparmor:unconfined` for FUSE mounting. When Oubi finds `/crypt/vault.cryptomator` at startup, it shows a lock in the folder controls. Click it and enter the password to switch to vault folders in the current browser session. On the first unlock, Oubi builds `.oubi/index.sqlite3` in the vault and shows progress in the terminal. Later unlocks reuse that index for browsing, counts, search, and suggestions. Tagging, sorting, and deletion in Oubi update the affected entries. The recount control rebuilds the index from the files and tag metadata. Click the lock again after any active job finishes or stops to return to the ordinary source folders.

Set `OUBI_CRYPT_FOLDER` in `.env` when using the Cryptomator override, for example `OUBI_CRYPT_FOLDER="Photos/Archive/To review"`. If you use a custom Compose file, pass `OUBI_CRYPT_FOLDER` in the Oubi service's `environment`. Recreate the container to apply the value. Oubi opens the path inside the vault after unlocking or reloading an unlocked vault. A leading slash also starts at the vault root. An empty value starts at the root. If the folder is unavailable, Oubi starts at the root and shows a notice. Use the up arrow to open parent folders.

Set `OUBI_CRYPT_OUTPUT` to a path relative to the vault root, such as `Archive/Sorted`. It defaults to `Sorted` and is excluded from the vault's source scan. The external destination uses `OUBI_OUTPUT` and stores files outside Cryptomator encryption. Vault indexes, sort history, favorite tags, and gender overrides use the vault’s `.oubi/` folder.

If opening fails, the password dialog identifies the failed step and shows the relevant error from Cryptomator or FUSE when available. Use that message when reporting a vault problem. If Oubi has to rebuild the index on unlock, the terminal shows the reason before discovery starts.

#### Migration by quarter

In **Sorting**, open **Migration**, select a source folder, and leave the destination inside the selected folder or choose another folder in the active workspace. Migration uses the image's modification time in the container's time zone and creates only the relevant year-and-quarter folders, such as `2017-Q1` and `2018-Q3`. Each image moves with its matching file in `tags/` and retains its position in the tag index under the new path.

Enable **Move subfolders as a whole** to count images throughout each immediate subfolder and move its tree to the year and quarter containing more than half of its images. Subfolders without a majority and items with a conflicting destination name stay in place and appear in the report. Migration skips existing `YYYY-Q1`–`YYYY-Q4` folders and their contents. A subfolder that contains one of these folders also stays in place and appears in the report. To reorganize an old `YYYY-other` folder, select it as the source and its parent as the destination.

#### Scheduled jobs

Open **Schedules** in the header and click **+ Add schedule**. Enter a folder path relative to the selected workspace, such as `Photos/Trips`. Leave **Folder** blank to process the whole workspace. The five cron fields are minute, hour, day of the month, month, and day of the week. For example, `0 3 * * *` runs daily at 03:00 in the container's `TZ` time zone. Scheduled identification uses the CPU. Duplicate search saves pairs for review in **Duplicates**. File deletion still requires a manual decision.

Jobs run with the container and wait for an active operation to finish. A scheduled vault job waits until the manually opened vault is locked. It then unlocks and locks the vault on its own, independently of the browser. In **Schedules**, click **Run** to start a saved rule without waiting for its cron time. The same row shows the current step, progress when measurable, and the final result. **Stop** cancels a queued run or interrupts the active one. Once the run ends, use **Edit** to update the rule or **Remove** to delete it and its saved password.

Oubi preserves leading and trailing spaces in folder names. When both actions are selected, identification still runs if the duplicate database cannot be opened.

After a restart, queued runs resume once the workspace is free. Active runs appear as **Interrupted** and can run again from **Run** or at the next scheduled time. If individual rules are damaged, Oubi lists their positions, saves the original as `/data/schedules-damaged-*.json` and keeps valid rules active.

Only the browser that unlocked the vault can see its scheduled folder names. Each successful duplicate search replaces the review list for the entire workspace. An incomplete search preserves the previous list.

Schedules in regular folders work with the standard Compose setup. For scheduled Cryptomator jobs, add the [TPM Compose override](docker-compose.tpm.yml). The Linux Docker host needs TPM 2.0 at `/dev/tpmrm0` and rootful Docker with ordinary UID mapping. The override runs a small Ubuntu service as the device owner, so it can open a `root:root` TPM device with mode `0600`. The service communicates with Oubi through a local socket. The numeric `PUID` from the usual Compose settings determines which user can connect.

```sh
docker compose -f docker-compose.yml -f docker-compose.cryptomator.yml -f docker-compose.tpm.yml pull
docker compose -f docker-compose.yml -f docker-compose.cryptomator.yml -f docker-compose.tpm.yml up -d
```

Enter the Cryptomator password when adding a vault schedule. The TPM service generates the key automatically and protects the password with TPM 2.0, the host's machine ID, and the Secure Boot policy (PCR 7). Keep the `/data` and `oubi-tpm-keys` volumes when updating.

Use **Edit** to re-enter the vault password after switching from direct TPM access to the TPM service. An incorrect or unreadable password pauses the rule until you replace it. Temporary TPM service outages leave the rule enabled for its next scheduled run.

Oubi mounts the unlocked vault under `/mnt/oubi-crypt` inside the container, using a path permitted by Ubuntu's standard `fusermount3` AppArmor profile. Oubi can read the tags and sort history created by earlier versions.

Oubi saves gallery thumbnails on demand in `.oubi/thumbnails/`. Open a preview to load the full-size image. For JPEG XL, Oubi serves a PNG rendition if the browser lacks native JPEG XL support. Existing vault indexes refresh once to discover JPEG XL files. Deletion through Oubi removes the corresponding thumbnail, and a recount removes cached thumbnails whose originals were deleted elsewhere.

Locking Cryptomator waits for the active duplicate removal to finish and pauses the remaining queue until the same vault is unlocked. Pending removals stay in server memory until the container stops.

---

## License & Attribution

The scripts and `Dockerfile` in this repository are licensed under [`GPL-3.0-only`](LICENSE).

| Component | Upstream | License | Integration Details |
| --- | --- | --- | --- |
| PixAI Tagger v1.0 | [pixai-labs/pixai-tagger-v1.0](https://huggingface.co/pixai-labs/pixai-tagger-v1.0) | `Apache-2.0` | Weights download into `/cache` when the app starts. |
| PyTorch | [pytorch/pytorch](https://github.com/pytorch/pytorch) | `BSD-3-Clause` | CPU build installed in the image. |
| Transformers | [huggingface/transformers](https://github.com/huggingface/transformers) | `Apache-2.0` | Loads the tagger pipeline. |
| timm | [huggingface/pytorch-image-models](https://github.com/huggingface/pytorch-image-models) | `Apache-2.0` | Required by the tagger model code. |
| Pillow JPEG XL plugin | [Isotr0py/pillow-jpegxl-plugin](https://github.com/Isotr0py/pillow-jpegxl-plugin) | `GPL-3.0-or-later` | Shared decoder with a bundled license and [matching source distribution](https://pypi.org/project/pillow-jxl-plugin/1.3.8/#files). |
| Cryptomator CLI | [cryptomator/cli](https://github.com/cryptomator/cli) | `AGPL-3.0-only` | Oubi bundles the signed upstream Linux CLI archive for the target architecture and its license for FUSE. The [CLI lock](dependencies/cryptomator.json) records the upstream archive checksum. The [runtime lock](dependencies/cryptomator-runtime.json) records the updated Java libraries. |
| Go TPM | [google/go-tpm](https://github.com/google/go-tpm) | `Apache-2.0` | The TPM service uses the library to seal and unseal the key used for scheduled vault credentials. |
