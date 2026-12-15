# Error codes

| Code | Meaning / Cause |
| --- | --- |
| `24` | Could not download the model. {error} |
| `26` | Cannot read {path}: {error} |
| `27` | Could not count folders: {error} |
| `32` | Unknown button. |
| `33` | Another job is already running. |
| `34` | The model has to finish downloading first. |
| `35` | The pictures folder is not mounted at /images. |
| `36` | OUBI_BATCH_SIZE must be 1 or more. |
| `37` | The result folder is not mounted at /output. |
| `38` | No tags.csv. Identify pictures first. |
| `39` | OUBI_NSFW_FROM must be q or e. |
| `61` | Batch size must be 1 or more. |
| `67` | [error] {path}: {error} |
| `85` | Select at least one folder. |
| `86` | Folder not found. |
| `89` | Invalid request. |
| `98` | Could not save the language. |
| `100` | Could not start the job. |
| `117` | The AMD GPU test failed or the selected GPU is unavailable. |
| `119` | The GPU installer requires Linux x86_64. |
| `120` | GPU support is already being installed. |
| `121` | AMD setup failed. See the container log for details. |
| `122` | Unknown tagging device. |
| `129` | Unknown NVIDIA GPU selection. |
| `130` | The selected NVIDIA GPU is unavailable in Docker. |
| `131` | The NVIDIA GPU test failed or the selected GPU is unavailable. |
| `133` | NVIDIA setup failed. See the container log for details. |
| `134` | No CUDA build matches this GPU and driver. |
| `144` | Enter y to confirm or n to cancel. |
| `145` | This GPU request is no longer pending. |
| `152` | Respond to the pending GPU request in the terminal. |
| `153` | GPU support for this selection is already installed and verified. |
| `154` | The CUDA build for this GPU changed. Make a new request for this card. |
| `164` | Incorrect Cryptomator password. |
| `165` | Enter a valid vault password. |
| `166` | The configured Cryptomator vault is unavailable. |
| `167` | The vault is already open in another browser session. |
| `168` | OUBI_CRYPT_OUTPUT must point to a folder inside the vault. |
| `169` | Could not mount the vault. Check Cryptomator, FUSE and access to the vault folder. |
| `170` | Could not close the Cryptomator vault. |
| `171` | Choose an available sort destination. |
| `172` | Open the vault in this browser to access its files. |
| `173` | Wait for the job to finish or stop it before closing the vault. |
| `187` | The image changed or disappeared. Open it again before deleting. |
| `188` | Stop the current job before deleting an image. |
| `199` | Could not start the recount. |
| `226` | Could not read this Oubi settings file. |
| `228` | Could not export the settings. |
| `233` | A job is using these GPU components. Wait for it to finish before removing them. |
| `236` | Could not remove the GPU components. |
| `237` | GPU components are unavailable for this selection. |
| `239` | Could not start the job. |
| `243` | Could not access the vault configuration file. |
| `244` | Could not prepare the mount directory {path}. |
| `245` | The mount directory {path} is not empty. |
| `246` | Could not run Cryptomator CLI. |
| `247` | Cryptomator did not mount {path} within {seconds} seconds. |
| `248` | Cryptomator exited with code {code} before mounting {path}. |
| `249` | The vault mounted, but Oubi could not prepare its data directory {path}. |
| `257` | The starting folder is unavailable. Check OUBI_CRYPT_FOLDER. |
| `262` | Could not load the saved vault index. Rebuilding the index. {error} |
| `276` | Could not open the duplicate database ({error}). |
| `277` | Could not walk a folder for duplicate search ({error}). |
| `278` | Could not check the image file {path} ({error}). |
| `279` | Could not decode {path} for perceptual hashing ({error}). |
| `280` | Could not save the completed duplicate search ({error}). |
| `283` | Finish or stop the active job before reviewing duplicate pairs. |
| `284` | The file {path} changed or disappeared. Reopen the pair before deciding. |
| `285` | Could not save the decision to keep both images ({error}). |
| `286` | Could not remove the duplicate file {path} ({error}). |
| `292` | Could not process the duplicate search in SQLite ({error}). |
| `293` | The file {path} could not be verified after hashing ({error}). |
| `295` | This pair has already been reviewed or changed since it was opened. |
| `303` | Could not delete both duplicate files {left} and {right} ({error}). |
| `304` | Both images were deleted, but the updated duplicate queue could not be saved ({error}). |
| `305` | Both images were deleted, but the temporary deletion files could not be removed. |
| `306` | Could not delete cached previews for {path} ({error}). |
| `314` | Wait for the deletion queue to finish before starting another operation in this workspace. |
| `315` | Could not start the background deletion queue ({error}). |
| `316` | The background review operation was interrupted ({error}). |
| `317` | The original Cryptomator mount is unavailable for this deletion. |
| `320` | {path} is already in the deletion queue. |
| `321` | Could not check {path} before queueing deletion: {error} |
| `322` | Could not delete {path}: {error} |
| `323` | Image added to the deletion queue. |
| `324` | Enter a valid five-field cron expression. |
| `325` | Enter a path relative to the selected workspace. |
| `326` | The container cannot access the TPM 2.0 device /dev/tpmrm0. |
| `327` | Could not encrypt the Cryptomator password using TPM 2.0 and the host key. |
| `328` | Could not decrypt the saved password. Open Edit and enter the Cryptomator password again. |
| `329` | Could not read the saved schedules. |
| `330` | Could not save the schedules. |
| `331` | Invalid schedule source, action, or operation. |
| `332` | This schedule does not exist. |
| `334` | Wait for the active run to finish before replacing its password. |
| `342` | This workspace is busy. Try again once it is free. |
| `345` | Cryptomator is not configured. |
| `364` | Could not send the schedule change. |
| `365` | The TPM service is unavailable. Check that it is running and can open /dev/tpmrm0. |
| `366` | Open Edit and enter the Cryptomator password again to move this schedule to the TPM service. |
| `372` | Stop the queued or active run before removing this schedule. |
| `373` | Stop the queued or active run before editing this schedule. |
| `396` | Choose valid migration settings. |
| `397` | The selected migration folder is unavailable. |
| `398` | The migration bucket {path} overlaps a source or contains an incompatible item. |
| `400` | Could not restore these items after a failed move: {paths}. |
| `401` | Wait for the job, deletion queue, or folder scan to finish before migrating. |
| `402` | Migration failed: {error} |
| `406` | Could not list migration folders. |
| `407` | Could not start migration. |
| `408` | Refresh the page to migrate images across all years. |
| `411` | Could not read the image file: {error} |
| `425` | The tag index contains an incomplete row or has no file column. |
| `426` | File changed during sorting: {path} |
| `428` | Cannot save the offline model manifest. |
| `430` | Images that could not be tagged: {count} |
| `431` | Could not save genres. Retry before sorting. |
| `432` | Cannot verify the preview file revision. |
| `433` | Could not load folder contents. Refresh the folder. |
| `OUBI-CI-001` | OUBI_RELEASE_TOKEN is required to publish stable tags. |
| `OUBI-CI-002` | GitHub ref activity does not prove the main tip at the cutoff |
| `OUBI-CI-003` | Expected a Friday cutoff date in YYYY-MM-DD format |
| `OUBI-CI-005` | Unknown publication channel $channel |
| `OUBI-CI-006` | Public manifest %s did not resolve to %s\n |
| `OUBI-CI-007` | Image tag %s already points to a different digest\n |
| `OUBI-CI-008` | main and dev have merge conflicts. Resolve them on dev. |
| `OUBI-CI-009` | main moved before GitHub refreshed the candidate. Recheck the PR. |
| `OUBI-CI-010` | Missing a Trivy report for the selected main commit |
| `OUBI-CI-011` | The scan artifact does not match the selected main commit |
| `OUBI-CI-012` | Canonical did not list an Ubuntu LTS release |
| `OUBI-CI-013` | OCI repository or license does not match Oubi. |
| `OUBI-CI-014` | The requested stable version or source SHA does not match the latest release tag. |
| `OUBI-CI-015` | The published OCI index does not match the source tag and release notes. |
| `OUBI-CI-016` | The stable release does not have exactly one verified SHA256SUMS asset. |
| `OUBI-DOCKER-002` | Cryptomator has no signed {architecture} archive |
| `OUBI-DOCKER-003` | Unexpected Cryptomator signing fingerprint |
| `OUBI-DOCKER-004` | Cryptomator archive failed its SHA-256 check |
| `OUBI-TPM-001` | OUBI_TPM_UID must be the numeric UID of Oubi |
| `OUBI-TPM-002` | read host machine ID: {error} |
| `OUBI-TPM-003` | host /etc/machine-id must contain a valid machine ID |
| `OUBI-TPM-004` | listen on TPM socket: {error} |
| `OUBI-TPM-005` | accept TPM socket client: {error} |
| `OUBI-CI-004` | Deprecated. The former dependency prerelease source differed from its saved checkpoint. |
