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
| `40` | [error] batch of {count}: {error}; retrying one by one |
| `41` | [error] batch returned {got} instead of {expected}; retrying one by one |
| `61` | Batch size must be 1 or more. |
| `67` | [error] {path}: {error} |
| `77` | missing file |
| `81` | Now: the job was stopped. |
| `82` | Now: the job failed with error {code}. |
| `85` | Select at least one folder. |
| `86` | Folder not found. |
| `87` | File not found. |
| `88` | Page not found. |
| `89` | Invalid request. |
| `90` | Unknown theme. |
| `91` | Unknown language. |
| `92` | Invalid pane sizes. |
| `93` | Invalid genre list. |
| `98` | Could not save the language. |
| `99` | Model download is already in progress or a job is running. |
| `100` | Could not start the job. |
| `112` | Unknown AMD GPU architecture. |
| `113` | Pass the AMD GPU devices to Docker to enable GPU tagging. |
| `114` | The architecture could not be detected. Choose a gfx code. |
| `116` | The selected architecture does not match an accessible AMD GPU. |
| `117` | The AMD GPU test failed or the selected GPU is unavailable. |
| `119` | The GPU installer requires Linux x86_64. |
| `120` | Another GPU operation is in progress. Try again when it finishes. |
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
| `161` | Could not send the terminal response. |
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
| `186` | Could not delete the image. |
| `187` | The image changed or disappeared. Open it again before deleting. |
| `188` | Stop the current job before deleting an image. |
| `189` | The image was removed from the list, but some temporary files could not be deleted. |
| `199` | Could not start the recount. |
| `202` | Could not load tagged images. |
| `203` | Could not load the preview image. |
| `206` | The gallery list timed out. Select the folder again to retry. |
| `207` | The preview image timed out. Select the folder again to retry. |
| `208` | Could not update the saved vault index. |
| `209` | Could not clean up vault thumbnails. |
| `217` | Could not update favorite tags. |
| `226` | Could not read this Oubi settings file. |
| `228` | Could not export the settings. |
| `232` | Could not import the settings. |
| `233` | A job is using these GPU components. Wait for it to finish before changing them. |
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
| `250` | Could not get a response from Oubi while opening the vault. |
| `251` | Image not recognized |
| `257` | The starting folder is unavailable. Check OUBI_CRYPT_FOLDER. |
| `259` | The last vault index update did not finish. Rebuilding the index. |
| `262` | Could not load the saved vault index. Rebuilding the index. {error} |
| `276` | Could not open the duplicate database ({error}). |
| `277` | Could not walk a folder for duplicate search ({error}). |
| `278` | Could not check the image file {path} ({error}). |
| `279` | Could not decode {path} for perceptual hashing ({error}). |
| `280` | Could not save the completed duplicate search ({error}). |
| `281` | The duplicate queue position is invalid. |
| `282` | The duplicate review request has an invalid pair or decision. |
| `283` | Finish or stop the active job before reviewing duplicate pairs. |
| `284` | The file {path} changed or disappeared. Reopen the pair before deciding. |
| `285` | Could not save the decision to keep both images ({error}). |
| `286` | Could not remove the duplicate file {path} ({error}). |
| `287` | Deleted {path}, but could not save the updated duplicate queue ({error}). |
| `288` | Could not retrieve the duplicate queue. |
| `289` | Could not retrieve the result of the duplicate decision. |
| `290` | Could not display the comparison preview for {path}. |
| `292` | Could not process the duplicate search in SQLite ({error}). |
| `293` | The file {path} could not be verified after hashing ({error}). |
| `295` | This pair has already been reviewed or changed since it was opened. |
| `296` | Could not load a library required for duplicate search ({error}). |
| `297` | Could not look up the reviewed pair in SQLite ({error}). |
| `298` | Could not read duplicate results from SQLite ({error}). |
| `303` | Could not delete both duplicate files {left} and {right} ({error}). |
| `304` | Both images were deleted, but the updated duplicate queue could not be saved ({error}). |
| `305` | Both images were deleted, but the temporary deletion files could not be removed. |
| `306` | Could not delete cached previews for {path} ({error}). |
| `314` | Wait for the deletion queue to finish before starting another operation in this workspace. |
| `315` | Could not start the background deletion queue ({error}). |
| `316` | The background review operation was interrupted ({error}). |
| `317` | The original Cryptomator mount is unavailable for this deletion. |
| `318` | Could not load the original image for {path}. |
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
| `335` | Could not prepare or start the scheduled task. |
| `336` | Interrupted |
| `338` | The scheduled folder is unavailable. |
| `339` | The identification model is unavailable. |
| `340` | Identification failed. |
| `341` | Duplicate search failed. |
| `342` | This workspace is busy. Try again once it is free. |
| `343` | Could not mount Cryptomator for the scheduled task. |
| `344` | Could not unmount Cryptomator after the scheduled task. |
| `345` | Cryptomator is not configured. |
| `346` | Identification and duplicate search failed. |
| `363` | Could not load schedules. |
| `364` | Could not send the schedule change. |
| `365` | The TPM service is unavailable. Check that it is running and can open /dev/tpmrm0. |
| `366` | Open Edit and enter the Cryptomator password again to move this schedule to the TPM service. |
| `372` | Stop the queued or active run before removing this schedule. |
| `373` | Stop the queued or active run before editing this schedule. |
| `391` | No group contains more than half of the images. |
| `392` | An item with this name already exists at the destination. |
| `396` | Choose valid migration settings. |
| `397` | The selected migration folder is unavailable. |
| `398` | The migration bucket {path} overlaps a source or contains an incompatible item. |
| `399` | The image tag file or its directory is invalid. |
| `400` | Could not restore these items after a failed move: {paths}. |
| `401` | Wait for the job, deletion queue, or folder scan to finish before migrating. |
| `402` | Migration failed: {error} |
| `403` | Could not remove temporary index backups. |
| `404` | Could not update duplicate results: {error} |
| `406` | Could not list migration folders. |
| `407` | Could not start migration. |
| `408` | Refresh the page to migrate images across all years. |
| `409` | This move would affect an existing quarter folder or its contents. |
| `410` | Could not decode this JPEG XL image for the browser. |
| `411` | Could not read the image file: {error} |
| `412` | Could not read the image tags: {error} |
| `413` | Could not read the folder data: {error} |
| `425` | The tag index contains an incomplete row or has no file column. |
| `426` | File changed during sorting: {path} |
| `428` | Cannot save the offline model manifest. |
| `430` | Images that could not be tagged: {count} |
| `431` | Could not save genres. Retry before sorting. |
| `432` | Cannot verify the preview file revision. |
| `433` | Could not load folder contents. Refresh the folder. |
| `434` | Hugging Face did not return a valid model revision. |
| `435` | Duplicate search was incomplete. Unreadable or changed files: {count}. The previous list was kept. |
| `436` | Could not start the folder count. Try again. |
| `440` | Local model is missing a valid configuration or weights. |
| `441` | Model files are incomplete or damaged. |
| `442` | Could not read {count} folders or files. Results are incomplete. |
| `443` | The image changed during tagging. Retry it: {path} |
| `444` | Cannot recover unfinished tag records. Check the pending file beside the tag index. |
| `446` | Some unfinished records no longer match their image, tags or index: {count}. |
| `460` | Could not recover an interrupted file operation. Check both locations before continuing: {error} |
| `461` | Choose a destination outside existing year and quarter folders. |
| `480` | Could not start the schedule worker. Waiting tasks will be retried automatically. |
| `481` | Could not preserve damaged schedules. The original file is unchanged. |
| `482` | The duplicate database could not be opened. Restore it from a backup and repeat the search. |
| `483` | The duplicate database could not be opened and identification failed. |
| `487` | Invalid schedule entries were skipped. Check rows {rules}. |
| `500` | This version is unavailable for the selected GPU. Choose an installed version. |
| `501` | Could not save the GPU version selection. |
| `502` | Could not finish removing old GPU packages. Oubi will try again at startup. |
| `OUBI-DOCKER-001` | Unsupported architecture. |
| `OUBI-DOCKER-002` | Cryptomator has no signed {architecture} archive |
| `OUBI-DOCKER-003` | Unexpected Cryptomator signing fingerprint |
| `OUBI-DOCKER-004` | Cryptomator archive failed its SHA-256 check |
| `OUBI-DOCKER-005` | Invalid Cryptomator release tag: {tag} |
| `OUBI-DOCKER-006` | download requires a destination and architecture |
| `OUBI-DOCKER-007` | Invalid Maven checksum for {name} {version} |
| `OUBI-DOCKER-008` | Multiple bundled versions of {name} |
| `OUBI-DOCKER-009` | Maven checksum mismatch for {name} {version} |
| `OUBI-DOCKER-010` | install requires the Cryptomator CLI directory |
| `OUBI-DOCKER-011` | The candidate dropped a supported GPU architecture |
| `OUBI-DOCKER-012` | Expected both wheel versions from {channel} |
| `OUBI-DOCKER-013` | Unexpectedly large ROCm metadata archive |
| `OUBI-DOCKER-014` | The locked ROCm metadata archive changed upstream |
| `OUBI-DOCKER-015` | ROCm {tag} did not resolve for all supported devices |
| `OUBI-DOCKER-016` | CUDA {channel} did not resolve |
| `OUBI-DOCKER-017` | Expected compatible stable CPU wheels for torch and torchvision |
| `OUBI-DOCKER-018` | Missing {name} pin in {requirements} |
| `OUBI-DOCKER-019` | Expected one {name} pin in {requirements} |
| `OUBI-DOCKER-020` | Dockerfile must declare PYTHON_VERSION as major.minor. |
| `OUBI-DOCKER-021` | No image checks for variant $VARIANT. |
| `OUBI-DOCKER-022` | Expected at most one CPU constraints file. |
| `OUBI-DOCKER-023` | Expected image or version as the Python base query. |
| `OUBI-DOCKER-024` | The image channel does not match the deployment. |
| `OUBI-SMOKE-001` | Oubi did not start with a ready local model |
| `OUBI-SMOKE-002` | ROCm devices are visible in the CPU container. |
| `OUBI-SMOKE-003` | Unexpected ROCm packages in a fresh data volume. |
| `OUBI-SMOKE-004` | The ROCm installer is busy at startup. |
| `OUBI-SMOKE-005` | NVIDIA devices are visible in the CPU container. |
| `OUBI-SMOKE-006` | Unexpected NVIDIA packages in a fresh data volume. |
| `OUBI-SMOKE-007` | The NVIDIA installer is busy at startup. |
| `OUBI-SMOKE-008` | Vault controls are active without a vault. |
| `OUBI-SMOKE-009` | Cryptomator has no Linux FUSE provider. |
| `OUBI-SMOKE-010` | The credentials tool lacks TPM 2.0 support. |
| `OUBI-SMOKE-011` | The initial schedule state is incorrect. |
| `OUBI-SMOKE-012` | The vault mount parent has unexpected permissions. |
| `OUBI-SMOKE-013` | The English page has the wrong language. |
| `OUBI-SMOKE-014` | The Identify button is missing. |
| `OUBI-SMOKE-015` | The page has no Oubi icon link. |
| `OUBI-SMOKE-016` | The SVG icon has the wrong content type. |
| `OUBI-SMOKE-017` | The icon response contains no SVG. |
| `OUBI-SMOKE-018` | The web manifest has the wrong content type. |
| `OUBI-SMOKE-019` | A shortcut icon has the wrong content type. |
| `OUBI-SMOKE-020` | A shortcut icon has an invalid PNG header. |
| `OUBI-SMOKE-021` | The SQLite snapshot lost the saved image path. |
| `OUBI-SMOKE-022` | SQLite JSON queries returned an unexpected result. |
| `OUBI-SMOKE-023` | The PNG thumbnail has the wrong format or size. |
| `OUBI-SMOKE-024` | The tagger missed an uppercase JPEG XL extension. |
| `OUBI-SMOKE-025` | The JPEG XL decoder changed the source pixel. |
| `OUBI-SMOKE-026` | The JPEG XL thumbnail has the wrong format or size. |
| `OUBI-SMOKE-027` | The JPEG XL thumbnail lost transparency. |
| `OUBI-SMOKE-028` | The browser fallback has the wrong format or size. |
| `OUBI-SMOKE-029` | The browser fallback changed the JPEG XL pixel. |
| `OUBI-SMOKE-030` | The duplicate detector missed a resized JPEG copy. |
| `OUBI-SMOKE-031` | CPU image loaded CUDA |
| `OUBI-SMOKE-032` | The TPM service did not create its socket. |
| `OUBI-SMOKE-033` | The TPM service returned an unexpected probe response. |
| `OUBI-SMOKE-034` | The TPM service replied to an unauthorized user. |
| `OUBI-SMOKE-035` | The wrong channel did not stop before startup. |
| `OUBI-SMOKE-036` | CPU inference returned invalid scores. |
| `OUBI-SMOKE-037` | Unexpected application title. |
| `OUBI-SMOKE-038` | Unexpected shortcut name. |
| `OUBI-SMOKE-039` | Unexpected shortcut identity. |
| `OUBI-SMOKE-040` | Dev settings changed on replacement. |
| `OUBI-SMOKE-041` | Dev failed to restart. |
| `OUBI-SMOKE-042` | Stable identity or settings changed. |
| `OUBI-TPM-001` | OUBI_TPM_UID must be the numeric UID of Oubi |
| `OUBI-TPM-002` | read host machine ID: {error} |
| `OUBI-TPM-003` | host /etc/machine-id must contain a valid machine ID |
| `OUBI-TPM-004` | listen on TPM socket: {error} |
| `OUBI-TPM-005` | accept TPM socket client: {error} |
| `OUBI-CI-001` | Deprecated. OUBI_RELEASE_TOKEN is required to publish stable tags. |
| `OUBI-CI-002` | Deprecated. GitHub ref activity does not prove the main tip at the cutoff |
| `OUBI-CI-003` | Deprecated. Expected a Friday cutoff date in YYYY-MM-DD format |
| `OUBI-CI-004` | Deprecated. The former dependency prerelease source differed from its saved checkpoint. |
| `OUBI-CI-005` | Deprecated. Unknown publication channel $channel |
| `OUBI-CI-006` | Deprecated. Public manifest %s did not resolve to %s\n |
| `OUBI-CI-007` | Deprecated. Image tag %s already points to a different digest\n |
| `OUBI-CI-008` | Deprecated. main and dev have merge conflicts. Resolve them on dev. |
| `OUBI-CI-009` | Deprecated. main moved before GitHub refreshed the candidate. Recheck the PR. |
| `OUBI-CI-010` | Deprecated. Missing a Trivy report for the selected main commit |
| `OUBI-CI-011` | Deprecated. The scan artifact does not match the selected main commit |
| `OUBI-CI-012` | Deprecated. Canonical did not list an Ubuntu LTS release |
| `OUBI-CI-013` | Deprecated. OCI repository or license does not match Oubi. |
| `OUBI-CI-014` | Deprecated. The requested stable version or source SHA does not match the latest release tag. |
| `OUBI-CI-015` | Deprecated. The published OCI index does not match the source tag and release notes. |
| `OUBI-CI-016` | Deprecated. The stable release does not have exactly one verified SHA256SUMS asset. |
