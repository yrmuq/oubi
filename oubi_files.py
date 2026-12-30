"""Paths shared by the tagger, sorter, and web viewer."""

import csv
import errno
import hashlib
import json
import os
import re
import shutil
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, NamedTemporaryFile
from uuid import uuid4

JPEG_XL_SUFFIX = ".jxl"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", JPEG_XL_SUFFIX}
VAULT_MOUNT = Path("/mnt/oubi-crypt/mount")
VAULT_METADATA_ROOT = Path("/run/oubi-crypt/mount")
WORKSPACE_METADATA_DIR = ".oubi"


@contextmanager
def atomic_text(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(path)
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            if path.exists():
                temporary.chmod(stat.S_IMODE(path.stat().st_mode))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def content_revision(path, expected):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if image_revision(path) != expected:
        raise ValueError(path)
    return digest


def indexed_image_path(value, root):
    path = Path(value)
    if root == VAULT_MOUNT and path.is_relative_to(VAULT_METADATA_ROOT):
        path = path.relative_to(VAULT_METADATA_ROOT)
    return root / path


def stored_image_path(path):
    # Keep metadata readable by containers that still mount the vault at the old path.
    if path.is_relative_to(VAULT_MOUNT):
        return VAULT_METADATA_ROOT / path.relative_to(VAULT_MOUNT)
    return path


def sidecar_path(image):
    image = Path(image)
    return image.parent / "tags" / (image.name + ".txt")


def is_workspace_metadata(path):
    return WORKSPACE_METADATA_DIR in Path(path).parts


def open_image(source, *, jpeg_xl=False):
    from PIL import Image

    if jpeg_xl:
        try:
            import pillow_jxl  # Registers the JPEG XL Pillow plugin.
        except ImportError as error:
            raise OSError("JPEG XL decoder is unavailable") from error
    return Image.open(source)


def direct_image_files(folder):
    with os.scandir(folder) as entries:
        for entry in entries:
            if Path(entry.name).suffix.lower() in IMAGE_EXTS and entry.is_file(follow_symlinks=False):
                yield Path(entry.path)


def image_files(folder, exclude=None, *, cancelled=None, visit=None, onerror=None):
    if is_workspace_metadata(folder):
        return
    excluded = Path(exclude).resolve() if exclude else None
    for directory, subdirs, names in os.walk(folder, onerror=onerror):
        if cancelled and cancelled():
            return
        parent = Path(directory)
        if excluded and parent.resolve().is_relative_to(excluded):
            subdirs.clear()
            continue
        subdirs[:] = [name for name in subdirs if name != "tags" and not name.startswith(".")
                      and not (excluded and (parent / name).resolve() == excluded)]
        if visit is not None:
            subdirs[:] = [name for name in subdirs if not (parent / name).is_symlink()]
            visit(parent)
        for name in names:
            if cancelled and cancelled():
                return
            image = parent / name
            if image.suffix.lower() not in IMAGE_EXTS:
                continue
            try:
                if stat.S_ISREG(image.stat(follow_symlinks=not excluded).st_mode):
                    yield image
            except OSError as error:
                if onerror is not None:
                    onerror(error)


class ImageChangedError(ValueError):
    """The file no longer matches the preview selected for removal."""


def image_revision(path):
    return file_revision(path.lstat())


def file_revision(info):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Image must be a regular file")
    fields = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return "-".join(str(field) for field in fields)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    except OSError as error:
        if error.errno not in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
            raise
    finally:
        os.close(fd)


def _archive_rows(directory, header, rows):
    if not rows:
        return
    if directory.parent.is_symlink() or directory.is_symlink():
        raise ValueError(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = directory / ("tags.csv" if header else "sorted.txt")
    with file.open("x", encoding="utf-8", newline="") as output:
        if header:
            writer = csv.writer(output)
            writer.writerow(header)
            writer.writerows(rows)
        else:
            output.writelines(rows)
        output.flush()
        os.fsync(output.fileno())
    for path in (directory, directory.parent, directory.parent.parent):
        sync_directory(path)


def _updated_index(index, root, images, *, table, cleanup, moved=None, archive=None):
    if index.is_symlink():
        raise ValueError(index)
    if not _exists(index):
        if table and moved is None and archive is not None:
            raise ImageChangedError(index)
        return None
    original = image_revision(index)
    staging = Path(cleanup.enter_context(TemporaryDirectory(prefix=".oubi-index-", dir=index.parent)))
    updated = staging / "updated"
    targets = set(moved.values()) if moved is not None else set()
    required = set(images) if table and moved is None and archive is not None else set()
    relocated = {}
    archived = []
    changed = False
    header = None

    def normalized(raw):
        return Path(os.path.normpath(indexed_image_path(raw, root)))

    def relocate(raw, path):
        return str(stored_image_path(path) if Path(raw).is_absolute() else path.relative_to(root))

    with index.open(encoding="utf-8-sig", newline="") as source, updated.open("w", encoding="utf-8", newline="") as output:
        if table:
            csv.field_size_limit(10**9)
            reader = csv.reader(source, strict=True)
            header = next(reader, [])
            if header.count("file") != 1 or len(set(header)) != len(header):
                raise ValueError(index)
            field = header.index("file")
            writer = csv.writer(output)
            writer.writerow(header)
            for row in reader:
                if not row:
                    continue
                if len(row) != len(header) or not row[field]:
                    raise ValueError(index)
                name = normalized(row[field])
                if name in images:
                    changed = True
                    if moved is not None:
                        if name in relocated:
                            archived.append(relocated[name])
                        relocated[name] = row
                    elif archive is not None:
                        archived.append(row)
                        required.discard(name)
                elif name in targets:
                    changed = True
                    archived.append(row)
                else:
                    writer.writerow(row)
            if required:
                raise ImageChangedError(index)
            for name, row in relocated.items():
                row[field] = relocate(row[field], moved[name])
                writer.writerow(row)
        else:
            for line in source:
                raw = line.rstrip("\r\n")
                name = normalized(raw)
                if name in images:
                    changed = True
                    if moved is not None:
                        output.write(relocate(raw, moved[name]) + line[len(raw):])
                elif name in targets:
                    changed = True
                    archived.append(line)
                else:
                    output.write(line)
        if not changed:
            return None
        output.flush()
        os.fsync(output.fileno())
    if image_revision(index) != original:
        raise OSError(str(index))
    if archived:
        _archive_rows(archive, header, archived)
    updated.chmod(stat.S_IMODE(index.stat().st_mode))
    return updated, original


def stage_migrated_indexes(root, moved, index, sorted_list, cleanup):
    changes = []
    archive = Path(index).parent / "moved-tags" / uuid4().hex
    for path, table in ((Path(index), True), (Path(sorted_list), False)):
        updated = _updated_index(path, root, moved, table=table, cleanup=cleanup, moved=moved, archive=archive)
        if updated is not None:
            changes.append((path, *updated))
    return changes


JOURNAL = ".oubi-operation.json"


def _exists(path):
    # Do not mistake a temporary storage or permission error for an absent file.
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _digest(file):
    return content_revision(file, image_revision(file))


def _restore_file(backup, path):
    # FUSE implementations without hard links still support exclusive creation.
    try:
        os.link(backup, path)
    except FileExistsError:
        raise
    except OSError:
        with backup.open("rb") as source, path.open("xb") as destination:
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
        shutil.copystat(backup, path)
        if _digest(backup) != _digest(path):
            raise OSError(str(path))
    sync_directory(path.parent)
    backup.unlink()


class RecoveryConflict(OSError):
    """Some original names could not safely be restored."""


def _rollback(records, moves):
    conflicts = []
    for path, backup, _, replacement_digest in reversed(records):
        try:
            if not _exists(backup):
                if not _exists(path):
                    raise FileNotFoundError(path)
                continue
            if not stat.S_ISREG(backup.lstat().st_mode):
                raise ValueError(backup)
            if _exists(path):
                if not path.is_symlink() and path.samefile(backup):
                    backup.unlink()
                    sync_directory(path.parent)
                    continue
                if not replacement_digest or _digest(path) != replacement_digest:
                    raise FileExistsError(path)
                # Retain the installed index until the previous one is back in place.
                displaced = backup.with_suffix(".updated")
                if _exists(displaced):
                    raise FileExistsError(displaced)
                path.rename(displaced)
                if _digest(displaced) != replacement_digest:
                    raise ValueError(displaced)
            _restore_file(backup, path)
            displaced = backup.with_suffix(".updated")
            if replacement_digest and displaced.is_file() and _digest(displaced) == replacement_digest:
                displaced.unlink()
            sync_directory(path.parent)
        except (OSError, ValueError):
            conflicts.append(f"{path} / {backup}")
    for source, target in reversed(moves):
        try:
            if not _exists(target):
                if not _exists(source):
                    raise FileNotFoundError(source)
                continue
            if _exists(source):
                if not source.is_symlink() and not target.is_symlink() and source.samefile(target):
                    target.unlink()
                    sync_directory(target.parent)
                    continue
                raise FileExistsError(source)
            if stat.S_ISDIR(target.lstat().st_mode):
                source.mkdir()
                target.rename(source)
            elif stat.S_ISREG(target.lstat().st_mode):
                _restore_file(target, source)
            else:
                raise ValueError(target)
            sync_directory(source.parent)
            sync_directory(target.parent)
        except (OSError, ValueError):
            conflicts.append(f"{source} / {target}")
    if conflicts:
        raise RecoveryConflict(", ".join(conflicts))


def _cleanup(records, verified=None):
    errors = []
    for _, backup, digest, _ in records:
        try:
            if not _exists(backup):
                continue
            if verified is not None:
                unchanged = image_revision(backup) == verified[backup]
            else:
                unchanged = _digest(backup) == digest
            if not unchanged:
                raise ValueError(backup)
            backup.unlink()
        except (OSError, ValueError):
            errors.append(str(backup))
    if errors:
        raise OSError(", ".join(errors))
    for folder in {path.parent for path, *_ in records}:
        sync_directory(folder)


def recover_operations(workspace):
    return recover_files(workspace.images, workspace.csv, workspace.sorted_list)


def recover_files(root, index, sorted_list):
    """Recover one serialized transaction at startup, before allowing new writes."""
    root = Path(root).resolve()
    index = Path(index).absolute()
    journal = index.parent / JOURNAL
    if not _exists(journal):
        return False
    indexes = {index}
    if sorted_list:
        indexes.add(Path(sorted_list).absolute())

    def checked(raw):
        path = Path(raw)
        if previous != root:
            path = root / path.relative_to(previous)
        if not path.is_absolute() or path.parent.resolve() != path.parent or path.is_symlink():
            raise ValueError(path)
        if path not in indexes and (not path.is_relative_to(root) or path == root
                                   or is_workspace_metadata(path.relative_to(root))):
            raise ValueError(path)
        return path

    try:
        if journal.is_symlink() or not journal.is_file():
            raise ValueError(journal)
        data = json.loads(journal.read_text(encoding="utf-8"))
        previous = Path(data["root"])
        # A vault carries its own journal, whereas a normal /data can be reused with another library.
        if previous != root and not (data.get("vault") is True and journal.parent == root / WORKSPACE_METADATA_DIR):
            raise ValueError(journal)
        if not previous.is_absolute() or data["state"] not in ("pending", "committed"):
            raise ValueError(journal)
        records, moves = [], []
        for raw, name, digest, replacement in data["files"]:
            path = checked(raw)
            if not re.fullmatch(r"\.oubi-delete-[0-9a-f]{32}", name):
                raise ValueError(name)
            if path not in indexes:
                image = Path(path.stem) if path.parent.name == "tags" and path.suffix == ".txt" else path
                if image.suffix.lower() not in IMAGE_EXTS or replacement is not None:
                    raise ValueError(path)
            records.append((path, path.with_name(name), digest, replacement))
        for raw, destination in data["moves"]:
            source, target = checked(raw), checked(destination)
            if (source in indexes or target in indexes or source.name != target.name
                    or not any(re.fullmatch(r"[0-9]{4}-Q[1-4]", part) for part in target.relative_to(root).parts)):
                raise ValueError(target)
            moves.append((source, target))
    except (ValueError, KeyError, TypeError, RuntimeError) as error:
        raise OSError(str(journal)) from error
    if data["state"] == "committed":
        _cleanup(records)
    else:
        _rollback(records, moves)
    journal.unlink()
    sync_directory(journal.parent)
    return True


def apply_index_changes(changes, root, index, *, moves=(), move_files=None, before_commit=None,
                        check_staged=None, final_check=None):
    """Journal moves and index replacements together, with one durable commit point."""
    journal = Path(index).absolute().parent / JOURNAL
    if _exists(journal):
        raise OSError(str(journal))
    records = []
    for path, replacement, revision in changes:
        path = path.absolute()
        backup = path.with_name(".oubi-delete-" + uuid4().hex)
        if image_revision(path) != revision:
            raise ImageChangedError(path)
        digest = content_revision(path, revision)
        records.append((path, backup, digest, _digest(replacement) if replacement else None))

    vault = journal.parent == root / WORKSPACE_METADATA_DIR

    def saved(path):
        return str(stored_image_path(path) if vault else path)

    data = {"root": saved(root), "vault": vault, "state": "pending",
            "moves": [[saved(a), saved(b)] for a, b in moves],
            "files": [[saved(a), b.name, digest, updated] for a, b, digest, updated in records]}

    def save():
        with atomic_text(journal) as stream:
            json.dump(data, stream)

    if before_commit is not None:
        before_commit()
    save()
    verified = {}
    try:
        sync_directory(journal.parent)
        if move_files is not None:
            move_files()
        for (path, backup, _, _), (_, replacement, expected) in zip(records, changes):
            if path.parent.resolve() != path.parent or image_revision(path) != expected:
                raise ImageChangedError(path)
            path.rename(backup)
            if replacement is not None:
                if _exists(path):
                    raise FileExistsError(path)
                replacement.replace(path)
        for directory in {path.parent for path, *_ in records} | {path.parent for move in moves for path in move}:
            sync_directory(directory)
        for path, backup, digest, replacement in records:
            verified[backup] = image_revision(backup)
            if (content_revision(backup, verified[backup]) != digest
                    or (replacement is not None and _digest(path) != replacement)):
                raise ImageChangedError(path)
            if replacement is None and check_staged is not None:
                check_staged(path, digest)
        if final_check is not None:
            final_check()
        for path, backup, _, replacement in records:
            if image_revision(backup) != verified[backup] or (replacement is None and _exists(path)):
                raise ImageChangedError(path)
        data["state"] = "committed"
        save()
    except Exception:
        _rollback(records, moves)
        journal.unlink()
        sync_directory(journal.parent)
        raise
    try:
        # A visible commit must never be rolled back because cleanup or fsync failed.
        sync_directory(journal.parent)
        _cleanup(records, verified)
        journal.unlink()
        sync_directory(journal.parent)
    except OSError:
        return True
    return False


def delete_source_image(root, relative, revision, *, index, sorted_list, excluded=None, before_commit=None):
    return delete_source_images(root, [(relative, revision)], index=index, sorted_list=sorted_list,
                                excluded=excluded, before_commit=before_commit)


def source_image_path(root, relative, excluded=None):
    path = Path(relative)
    image = root / path
    if (path.is_absolute() or not path.parts or any(part in {"..", "tags", WORKSPACE_METADATA_DIR} for part in path.parts)
            or path.suffix.lower() not in IMAGE_EXTS or image.parent.resolve() != image.parent
            or (excluded and image.is_relative_to(excluded))):
        raise ValueError("Invalid source image")
    return image


def delete_source_images(root, files, *, index, sorted_list, excluded=None, before_commit=None,
                         check_staged=None, final_check=None, archive=None):
    root = Path(root).resolve()
    excluded = Path(excluded).resolve() if excluded else None
    images = {}
    changes = []

    def check_revision(image, relative, revision):
        if image.parent.resolve() != image.parent:
            raise ImageChangedError(relative)
        try:
            current = image_revision(image)
        except FileNotFoundError as error:
            raise ImageChangedError(relative) from error
        if current != revision:
            raise ImageChangedError(relative)

    for relative, revision in files:
        image = source_image_path(root, relative, excluded)
        if image in images:
            raise ValueError("Invalid source image")
        check_revision(image, relative, revision)
        images[image] = (relative, revision)
        changes.append((image, None, revision))
        tags = sidecar_path(image)
        if tags.parent.is_symlink() or tags.is_symlink():
            raise ValueError("Invalid image sidecar")
        if _exists(tags):
            changes.append((tags, None, image_revision(tags)))

    with ExitStack() as cleanup:
        for path, table in ((Path(index), True), (Path(sorted_list) if sorted_list else None, False)):
            if path is None:
                continue
            updated = _updated_index(path, root, images, table=table, cleanup=cleanup, archive=archive)
            if updated is not None:
                changes.append((path, *updated))
        for image, (relative, revision) in images.items():
            check_revision(image, relative, revision)
        if archive is not None:
            archived = archive / "tags.csv"
            archived_revision = image_revision(archived)

        def verify_copies():
            if final_check is not None:
                final_check()
            if archive is not None and image_revision(archived) != archived_revision:
                raise ImageChangedError(archived)

        return apply_index_changes(changes, root, index, before_commit=before_commit,
                                   check_staged=check_staged, final_check=verify_copies)
