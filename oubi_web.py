#!/usr/bin/env python3
"""Страница oubi: при старте только скачивает модель, разметку и раскладку запускают кнопки."""
import csv
from functools import lru_cache
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections import defaultdict
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Formatter
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from oubi_cryptomator import COOKIE_NAME, Vault, VaultError
from oubi_files import (IMAGE_EXTS, JPEG_XL_SUFFIX, JOURNAL, WORKSPACE_METADATA_DIR, ImageChangedError, delete_source_images,
                        atomic_text, content_revision, direct_image_files, image_files, image_revision, indexed_image_path,
                        is_workspace_metadata, recover_operations, sidecar_path, source_image_path)
from oubi_duplicates import DATABASE_NAME, DuplicateError, DuplicateStore, duplicate_file, scan_duplicates
from oubi_index import (TAG_COLUMNS, CHANGE_EVENT, DIRTY_NAME, INDEX_NAME, VaultIndex, csv_only,
                        folder_sidecars, image_metadata, read_metadata, relative_path)
from oubi_migration import QUARTER_FOLDER, MigrationError, migrate, migration_folder, migration_options
from oubi_gpu import GPU_BUSY_STATES, GpuError
from oubi_nvidia import NvidiaRuntime
from oubi_rocm import RocmRuntime
from oubi_schedule import ScheduleError, Schedules, tpm_available, tpm_service_configured
from oubi_thumbnails import VaultThumbnails, render_jpeg_xl_for_browser, render_thumbnail
from tag_folder import DEFAULT_MODEL, journal_path, recover_tags

# ===== SETTINGS =====
HERE = Path(__file__).resolve().parent
VERSION = (HERE / "VERSION").read_text(encoding="ascii").strip()
DEV = "-dev." in VERSION
IMAGES = "/images"
OUTPUT = "/output"
CSV_PATH = "/data/tags.csv"
GENDERS_PATH = "/data/genders.csv"
THEME_PATH = "/data/theme"
LAYOUT_PATH = "/data/layout.json"
GENRES_PATH = "/data/genres.txt"
MAX_GENRES = 20
THEMES = {"light", "dark", "auto"}
MODES = {"all", "tag", "sort", "plan", "duplicates"}
PAGE_PATH = HERE / "oubi_page.html"
APP_ASSETS = {
    "/assets/oubi.svg": "image/svg+xml",
    "/assets/oubi-192.png": "image/png",
    "/assets/oubi-512.png": "image/png",
    "/assets/oubi.webmanifest": "application/manifest+json",
}
SORTED_LIST = "/data/sorted.txt"
LANG_PATH = "/data/language"
LANG_FILES = {"en": "English.ini", "ru": "Russian.ini"}
LANG_CHOICES = {"auto", *LANG_FILES}
TAG_PREVIEW_EVENT = "OUBI_TAG_PREVIEW "
TAG_SCAN_EVENT = "OUBI_TAG_SCAN "
FAVORITES_NAME = "favorites.json"
FAVORITE_GROUPS = ("character", "event")

@dataclass(frozen=True)
class Workspace:
    images: str
    output: str
    csv: str
    sorted_list: str
    genders: str
    excluded: str | None = None
    data: str | None = None
    start_folder: str | None = ""

    @classmethod
    def encrypted(cls, root):
        relative = Path(os.environ.get("OUBI_CRYPT_OUTPUT", "Sorted"))
        if relative.is_absolute() or not relative.parts or ".." in relative.parts:
            raise VaultError(168)
        data = root / WORKSPACE_METADATA_DIR
        output = (root / relative).resolve()
        if (not output.is_relative_to(root) or output == root or output.is_relative_to(data)
                or data.is_relative_to(output) or "tags" in relative.parts or data.is_symlink()
                or (output.exists() and not output.is_dir())):
            raise VaultError(168)
        data.mkdir(mode=0o700, exist_ok=True)
        for name in ("tags.csv", "sorted.txt", "genders.csv", "unknown_genders.txt",
                     INDEX_NAME, DIRTY_NAME, FAVORITES_NAME, DATABASE_NAME):
            if (data / name).is_symlink():
                raise VaultError(168)
        start_folder = os.environ.get("OUBI_CRYPT_FOLDER", "")
        if start_folder:
            requested = Path(start_folder.strip().lstrip("/"))
            try:
                if ".." in requested.parts:
                    raise ValueError(start_folder)
                _, start_folder = resolve_source_folder(root, requested.as_posix(), output)
            except (OSError, ValueError, RuntimeError):
                start_folder = None
        return cls(str(root), str(output), str(data / "tags.csv"), str(data / "sorted.txt"),
                   str(data / "genders.csv"), str(output), str(data), start_folder=start_folder)


def normal_workspace():
    return Workspace(IMAGES, OUTPUT, CSV_PATH, SORTED_LIST, GENDERS_PATH)


def page_bytes(items, theme="auto", genres=None, layout=None, lang="en", catalogs=None, language_choice="auto",
               *, vault_enabled=False, vault_scope="", vault_folder=""):
    payload = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")
    chosen = theme if theme in THEMES else "auto"
    genre_payload = json.dumps(list(genres or [])[:MAX_GENRES], ensure_ascii=False).replace("<", "\\u003c")
    layout_payload = json.dumps(layout or {}, ensure_ascii=False).replace("<", "\\u003c")
    lang_code = lang if lang in LANG_FILES else "en"
    language_choice = language_choice if language_choice in LANG_CHOICES else "auto"
    lang_payload = json.dumps(catalogs or {}, ensure_ascii=False).replace("<", "\\u003c")
    html = PAGE_PATH.read_text(encoding="utf-8")
    values = {
        "__OUBI_NAME__": "oubi dev" if DEV else "oubi",
        "__OUBI_VERSION__": VERSION,
        "__OUBI_VAULT_HIDDEN__": "" if vault_enabled else " hidden",
        "__OUBI_VAULT_SCOPE__": json.dumps(vault_scope),
        "FOLDERS_JSON": payload, "__OUBI_THEME__": chosen, "__OUBI_GENRES__": genre_payload,
        "__OUBI_MAX_GENRES__": str(MAX_GENRES), "__OUBI_LAYOUT__": layout_payload,
        "__OUBI_LANG__": lang_code, "__OUBI_LANGUAGE_CHOICE__": language_choice,
        "__OUBI_LANGS__": lang_payload, "__OUBI_VAULT_FOLDER__": json.dumps(vault_folder).replace("<", "\\u003c"),
    }
    return re.sub("|".join(values), lambda match: values[match[0]], html).encode()


def parse_catalog(text):
    code = "en"
    rows = {}
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(";"):
            meta = line[1:].strip()
            if meta.lower().startswith("code") and "=" in meta:
                code = meta.split("=", 1)[1].strip().lower()
            continue
        parts = [part.strip() for part in line.split(" = ", 2)]
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        rows[int(parts[0])] = (parts[1], parts[2])
    return code, rows


def placeholder_fields(template):
    fields = []
    formatter = Formatter()

    def collect(value, depth=0):
        for _, field, spec, conversion in formatter.parse(value):
            if field is None:
                continue
            if depth > 1 or conversion not in {None, "s", "r", "a"}:
                raise ValueError("Invalid format field")
            fields.append((field, spec, conversion or ""))
            if spec:
                collect(spec, depth + 1)

    try:
        collect(template)
    except ValueError:
        return None
    numbered = [item for item in fields if not item[0].split(".")[0].split("[")[0]]
    return tuple(sorted(fields)), tuple(numbered)


@lru_cache(maxsize=4)
def load_catalogs(root=None):
    base = (Path(root) if root else HERE / "languages").resolve()
    catalogs = {}
    english = {}
    for code, name in LANG_FILES.items():
        try:
            file = (base / name).resolve()
            file.relative_to(base)
            declared_code, rows = parse_catalog(file.read_text(encoding="utf-8-sig"))
            if declared_code != code:
                rows = {}
        except (OSError, ValueError):
            rows = {}
        if code == "en":
            english = rows
        packed = {}
        for number, (original, _) in english.items():
            translated = rows.get(number, ("", ""))[1]
            fields = placeholder_fields(translated)
            if not translated or fields is None or fields != placeholder_fields(original):
                translated = original
            packed[str(number)] = translated
        catalogs[code] = packed
    return catalogs


def language_code(value):
    token = re.split(r"[-_.@]", (value or "").strip().lower(), maxsplit=1)[0]
    return token if token in LANG_FILES else ""


def detect_lang(header="", environ=None):
    preferred = []
    for part in header.split(","):
        tag, _, weight = part.strip().partition(";")
        try:
            quality = float(weight.strip().removeprefix("q=")) if weight else 1
        except ValueError:
            continue
        if 0 < quality <= 1 and (found := language_code(tag)):
            preferred.append((quality, found))
    if preferred:
        return max(preferred, key=lambda item: item[0])[1]
    env = environ if environ is not None else os.environ
    for key in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        for value in env.get(key, "").split(":"):
            if found := language_code(value):
                return found
    return "en"


def read_language_choice(path=None):
    path = LANG_PATH if path is None else path
    try:
        saved = Path(path).read_text(encoding="utf-8").strip().lower()
    except (OSError, UnicodeError):
        saved = ""
    return saved if saved in LANG_CHOICES else "auto"


def read_lang(path=None, header=""):
    saved = read_language_choice(path)
    return detect_lang(header) if saved == "auto" else saved


def write_lang(value, path=None):
    if not isinstance(value, str) or value not in LANG_CHOICES:
        return False
    file = Path(LANG_PATH if path is None else path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with atomic_text(file) as stream:
        stream.write(value)
    return True


def text(number, *, language=None, **values):
    packs = load_catalogs()
    pack = packs.get(language or os.environ.get("OUBI_JOB_LANGUAGE") or read_lang()) or packs.get("en") or {}
    template = pack.get(str(number)) or (packs.get("en") or {}).get(str(number)) or ""
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        english = (packs.get("en") or {}).get(str(number)) or ""
        try:
            return english.format(**values)
        except (KeyError, IndexError, ValueError):
            return english


def error_text(message_id, *, language=None, **values):
    return f"[{message_id}] " + text(message_id, language=language, **values)


def gpu_transfer_text(transfer, downloaded, expected, language):
    def mib(size):
        return f"{size / 1048576:.1f}"

    def eta(remaining):
        seconds = int(remaining / max(transfer["speed"], 1))
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}"

    remaining = max(0, transfer["total"] - transfer["received"])
    progress = text(155, language=language, file=transfer["file"], received=mib(transfer["received"]),
                    total=mib(transfer["total"]), speed=mib(transfer["speed"]),
                    remaining=mib(remaining), eta=eta(remaining))
    if expected > downloaded + remaining:
        progress += " " + text(156, language=language, remaining=mib(expected - downloaded),
                               eta=eta(expected - downloaded))
    return progress


def read_genres(path=GENRES_PATH):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = None
    if lines is not None:
        picked = [line.strip()[:80] for line in lines[:MAX_GENRES]]
        while picked and not picked[-1]:
            picked.pop()
        return picked
    picked = [os.environ.get(f"OUBI_GENRE_{number}", "").strip() for number in range(1, MAX_GENRES + 1)]
    while picked and not picked[-1]:
        picked.pop()
    return picked


def write_genres(values, path=GENRES_PATH):
    if not isinstance(values, list) or len(values) > MAX_GENRES:
        return False
    cleaned = [str(value or "").strip().replace("\n", "")[:80] for value in values]
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with atomic_text(file) as stream:
        stream.write("\n".join(cleaned) + ("\n" if cleaned else ""))
    return True


def read_theme(path=THEME_PATH):
    try:
        value = Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return "auto"
    return value if value in THEMES else "auto"


def write_theme(value, path=THEME_PATH):
    if not isinstance(value, str) or value not in THEMES:
        return False
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with atomic_text(file) as stream:
        stream.write(value)
    return True


LAYOUT_KEYS = ("left", "mid", "right", "preview", "genres", "info", "log")
LAYOUT_VERSION = 2
BLOCK_NAMES = ("buttons", "folders", "progress", "preview", "genres", "info", "filter", "log")
PANEL_NAMES = ("left", "mid", "right")
LEGACY_DEFAULT_BLOCKS = {
    "left": ["buttons", "folders", "progress", "log"],
    "mid": ["preview", "genres"],
    "right": ["info", "filter"],
}


def clean_blocks(value):
    if not isinstance(value, dict):
        return None
    seen = []
    clean = {}
    for panel in PANEL_NAMES:
        items = value.get(panel)
        if not isinstance(items, list):
            return None
        names = []
        for item in items:
            if not isinstance(item, str) or item not in BLOCK_NAMES or item in seen:
                return None
            seen.append(item)
            names.append(item)
        clean[panel] = names
    if "filter" not in seen and len(seen) == len(BLOCK_NAMES) - 1:
        placed = False
        for panel in PANEL_NAMES:
            if "info" in clean[panel]:
                clean[panel].insert(clean[panel].index("info") + 1, "filter")
                placed = True
                break
        if not placed:
            clean["right"].append("filter")
        seen.append("filter")
    if len(seen) != len(BLOCK_NAMES):
        return None
    return clean


def clean_heights(value):
    if not isinstance(value, dict):
        return None
    clean = {}
    for key, number in value.items():
        if key not in BLOCK_NAMES:
            continue
        if isinstance(number, (int, float)) and 24 <= float(number) <= 8000:
            clean[key] = int(number)
    return clean


def read_layout(path=LAYOUT_PATH):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    clean = {}
    for key in LAYOUT_KEYS:
        value = data.get(key)
        if isinstance(value, (int, float)) and 40 <= float(value) <= 8000:
            clean[key] = int(value)
    blocks = clean_blocks(data.get("blocks"))
    if blocks:
        if data.get("version", 1) == 1 and blocks == LEGACY_DEFAULT_BLOCKS:
            blocks["mid"] = ["preview", "filter"]
            blocks["right"] = ["info", "genres"]
        clean["blocks"] = blocks
    heights = clean_heights(data.get("heights")) if isinstance(data.get("heights"), dict) else None
    if heights:
        clean["heights"] = heights
    return clean


def write_layout(values, path=LAYOUT_PATH, *, replace=False):
    if not isinstance(values, dict):
        return False
    if replace and not {"left", "mid", "right", "blocks", "heights"} <= values.keys():
        return False
    current = {} if replace else read_layout(path)
    for key in LAYOUT_KEYS:
        if key not in values:
            continue
        value = values.get(key)
        if not isinstance(value, (int, float)) or not 40 <= float(value) <= 8000:
            return False
        current[key] = int(value)
    if "blocks" in values:
        blocks = clean_blocks(values.get("blocks"))
        if not blocks:
            return False
        current["blocks"] = blocks
    if "heights" in values:
        heights = clean_heights(values.get("heights"))
        if heights is None or (replace and len(heights) != len(values["heights"])):
            return False
        current["heights"] = heights
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    write_json_file(file, {**current, "version": LAYOUT_VERSION})
    return True


def images_with_tag(tag, path=CSV_PATH, root=IMAGES):
    return images_with_tags([tag], path, root)


def selected_tags(folders, path, root, exclude):
    base = Path(root).resolve()
    prefer_table = csv_only()
    sources = [resolve_source_folder(base, folder, exclude)[0] for folder in folders]
    rows = {}
    if Path(path).is_file():
        csv.field_size_limit(10**9)
        with Path(path).open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                name = relative_path(row.get("file"), base)
                if name:
                    rows[name] = row
    seen = set()
    for folder in sources:
        for image in image_files(folder, exclude):
            if image.is_symlink():
                continue
            name = image.relative_to(base).as_posix()
            if name in seen:
                continue
            seen.add(name)
            row = rows.get(name, {})
            tags = [tag.strip() for key in TAG_COLUMNS for tag in (row.get(key) or "").split(",")]
            sidecar = sidecar_path(image)
            if not (prefer_table and row) and not sidecar.parent.is_symlink() and not sidecar.is_symlink() and sidecar.is_file():
                tags.extend(sidecar.read_text(encoding="utf-8", errors="replace").split(","))
            yield name, [tag.strip() for tag in tags if tag.strip()]


def images_with_tags(tags, path=CSV_PATH, root=IMAGES, *, exclude=None, folders=None):
    required = {tag.strip().casefold() for tag in tags or [] if tag.strip()}
    if not required:
        return []
    sources = [""] if folders is None else folders
    return sorted(name for name, labels in selected_tags(sources, path, root, exclude)
                  if required <= {tag.casefold() for tag in labels})


def tags_in_folders(rels, path=CSV_PATH, root=IMAGES, *, exclude=None):
    labels = {}
    for _, tags in selected_tags(rels or [], path, root, exclude):
        for tag in tags:
            labels.setdefault(tag.casefold(), tag)
    return sorted(labels.values(), key=str.casefold)


def mark(done, total):
    if total <= 0 or done <= 0:
        return "none"
    if done >= total:
        return "done"
    return "part"


def resolve_under(root, rel):
    base = Path(root).resolve()
    rel = (rel or "").lstrip("/")
    path = base if rel in ("", ".") else (base / rel).resolve()
    if path != base and base not in path.parents:
        raise ValueError(rel)
    return path


def load_sorted_paths(path=SORTED_LIST, *, cancelled=None):
    found = set()
    file = Path(path)
    if not file.is_file():
        return found
    with file.open(encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            if cancelled and cancelled():
                break
            line = line.rstrip("\r\n")
            if line:
                found.add(line)
    return found


def load_csv_paths(path=CSV_PATH, *, cancelled=None):
    found = set()
    file = Path(path)
    if not file.is_file():
        return found
    import csv
    csv.field_size_limit(10**9)
    try:
        handle = file.open(encoding="utf-8-sig", errors="replace", newline="")
    except OSError:
        return found
    try:
        for row in csv.DictReader(handle):
            if cancelled and cancelled():
                break
            name = row.get("file") or ""
            if name:
                found.add(name)
    except (OSError, csv.Error):
        return found
    finally:
        handle.close()
    return found


def folder_names(root=IMAGES, *, exclude=None):
    base = Path(root)
    if not base.is_dir():
        return []
    try:
        children = [path for path in base.iterdir() if path.is_dir() and path.name != "tags"
                    and not path.name.startswith(".") and not in_output(path, exclude)]
    except OSError as error:
        if not exclude:
            print(error_text(26, path=root, error=error), flush=True)
        return []
    children.sort(key=lambda path: path.name.lower())
    if children:
        return [path.name for path in children]
    return [""]


def path_keys(path, root=None):
    keys = set()
    raw = str(path).strip()
    if not raw:
        return keys
    keys.add(raw)
    file = Path(raw)
    if root is not None:
        file = indexed_image_path(raw, Path(root))
        keys.add(str(file))
    try:
        resolved = file.resolve()
    except OSError:
        return keys
    keys.add(str(resolved))
    if root is not None:
        try:
            keys.add(resolved.relative_to(Path(root).resolve()).as_posix())
        except ValueError:
            pass
    return keys


def index_paths(paths, root=None, *, cancelled=None):
    found = set()
    for name in paths:
        if cancelled and cancelled():
            break
        found.update(path_keys(name, root))
    return found


def summarize_images(rel, images, csv_paths, sorted_paths, root=None, *, cancelled=None):
    return _summarize_images(rel, images, index_paths(csv_paths, root, cancelled=cancelled),
                             index_paths(sorted_paths, root, cancelled=cancelled), root, cancelled=cancelled)


def _summarize_images(rel, images, tagged_keys, sorted_keys, root, *, cancelled=None, checked=None):
    tagged = 0
    laid = 0
    for image in images:
        if cancelled and cancelled():
            break
        is_tagged, is_sorted = _image_marks(image, root, tagged_keys, sorted_keys)
        tagged += is_tagged
        laid += is_sorted
        if checked is not None:
            checked()
    return _folder_summary(rel, len(images), tagged, laid)


def _image_marks(image, root, tagged_keys, sorted_keys):
    try:
        keys = path_keys(image, root)
        txt = sidecar_path(image)
        return bool(keys & tagged_keys) or (txt.is_file() and not txt.is_dir()), bool(keys & sorted_keys)
    except OSError:
        return False, False


def _summarize_tree(candidates, root, tagged_keys, sorted_keys, *, cancelled, checked, index_image):
    counts = defaultdict(lambda: [0, 0, 0])
    for _, images in candidates:
        for image in images:
            if cancelled and cancelled():
                return []
            if index_image is None:
                tagged, laid = _image_marks(image, root, tagged_keys, sorted_keys)
            else:
                tagged, laid = index_image(image)
            for parent in image.relative_to(root).parents:
                rel = parent.as_posix() if parent.parts else ""
                totals = counts[rel]
                totals[0] += 1
                totals[1] += tagged
                totals[2] += laid
            if checked is not None:
                checked()
    return [_folder_summary(rel, *totals) for rel, totals in counts.items()]


def _folder_summary(rel, total=0, tagged=0, laid=0):
    return {
        "path": rel,
        "name": text(84) if rel == "" else Path(rel).name,
        "total": total,
        "tagged": tagged,
        "sorted": laid,
        "scan": mark(tagged, total),
        "sort": mark(laid, total),
    }


def in_output(path, exclude):
    return bool(exclude and Path(path).resolve().is_relative_to(exclude))


def images_under(folder, exclude=None, *, cancelled=None):
    return list(image_files(folder, exclude, cancelled=cancelled))


def resolve_source_folder(root, directory, exclude):
    folder = resolve_under(root, directory)
    rel = folder.relative_to(Path(root).resolve())
    if (not folder.is_dir() or in_output(folder, exclude)
            or any(part.startswith(".") or part == "tags" for part in rel.parts)):
        raise ValueError(directory)
    return folder, rel.as_posix() if rel.parts else ""


def folder_paths(root, directory, exclude):
    folder = Path(root)
    if directory:
        folder, directory = resolve_source_folder(root, directory, exclude)
    return ["/".join(part for part in (directory, name) if part)
            for name in folder_names(folder, exclude=exclude)]


def source_folders(root=IMAGES, *, directory="", csv=CSV_PATH, sorted_list=SORTED_LIST,
                   exclude=None, cancelled=None, progress=None, include_descendants=False,
                   visit_folder=None, index_image=None, collect_path=None):
    if visit_folder is not None or include_descendants:
        _, relative = resolve_source_folder(root, directory, exclude)
        names = [relative]
    else:
        names = folder_paths(root, directory, exclude)
    if not names:
        if progress is not None and not (cancelled and cancelled()):
            progress("done", 0, 0)
        return []
    base = Path(root)
    total = 0

    def scan_error(error):
        raise error

    def discover():
        nonlocal total
        for name in names:
            if cancelled and cancelled():
                return
            if visit_folder is not None and (base / name).is_symlink():
                continue
            images = []
            try:
                for image in image_files(base / name, exclude, cancelled=cancelled, visit=visit_folder,
                                         onerror=scan_error if visit_folder or include_descendants else None):
                    images.append(image)
                    if collect_path is not None:
                        collect_path(image.relative_to(base).as_posix())
                    if progress is not None:
                        total += 1
                        progress("discover", total)
            except OSError:
                if visit_folder is not None or include_descendants:
                    raise
            yield name, images

    candidates = discover()
    if progress is not None:
        candidates = list(candidates)
        if cancelled and cancelled():
            return []
        progress("checking", 0, total)

    tagged_keys = sorted_keys = set()
    if index_image is None:
        try:
            csv_paths = load_csv_paths(csv, cancelled=cancelled)
            sorted_paths = load_sorted_paths(sorted_list, cancelled=cancelled)
        except OSError:
            csv_paths, sorted_paths = set(), set()
        tagged_keys = index_paths(csv_paths, base, cancelled=cancelled)
        sorted_keys = index_paths(sorted_paths, base, cancelled=cancelled)

    processed = 0

    def checked():
        nonlocal processed
        processed += 1
        progress("checking", processed, total)

    on_checked = checked if progress is not None else None
    if include_descendants:
        summaries = _summarize_tree(candidates, base, tagged_keys, sorted_keys, cancelled=cancelled, checked=on_checked,
                                    index_image=index_image)
    else:
        summaries = []
        for name, images in candidates:
            if cancelled and cancelled():
                return []
            summaries.append(_summarize_images(name, images, tagged_keys, sorted_keys, base,
                                               cancelled=cancelled, checked=on_checked))
    if not (cancelled and cancelled()) and progress is not None:
        progress("done", total, total)
    return summaries


def absolute_folders(rels, root=IMAGES, *, language=None, exclude=None):
    if not isinstance(rels, list) or not rels:
        return None, error_text(85, language=language)
    paths = []
    for rel in rels:
        if not isinstance(rel, str):
            return None, error_text(86, language=language)
        try:
            path = resolve_under(root, rel)
        except ValueError:
            return None, error_text(86, language=language)
        if not path.is_dir() or is_workspace_metadata(path) or in_output(path, exclude):
            return None, error_text(86, language=language)
        paths.append(str(path))
    return paths, None


def content_type(path):
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        JPEG_XL_SUFFIX: "image/jxl",
        ".bmp": "image/bmp",
    }.get(Path(path).suffix.lower(), "application/octet-stream")


def browse_dir(root, rel):
    base = Path(root).resolve()
    path = resolve_under(base, rel)
    if not path.is_dir():
        raise ValueError(rel)
    items = []
    for child in path.iterdir():
        if child.name.startswith("."):
            continue
        items.append({
            "name": child.name,
            "dir": child.is_dir(),
            "path": str(child.relative_to(base)),
        })
    items.sort(key=lambda item: (not item["dir"], item["name"].lower()))
    parent = None if path == base else ("" if path.parent == base else str(path.parent.relative_to(base)))
    return {"path": "" if path == base else str(path.relative_to(base)), "parent": parent, "items": items}


def recent_tagged(rels, limit=40, *, root=IMAGES, exclude=None, csv=None):
    base = Path(root).resolve()
    indexed = {os.path.normpath(indexed_image_path(path, base)) for path in load_csv_paths(csv)} if csv else set()
    found = {}
    for rel in rels:
        folder = resolve_under(base, rel)
        for image in image_files(folder, exclude):
            txt = sidecar_path(image)
            try:
                if txt.is_file():
                    modified = txt.stat().st_mtime
                elif str(image) in indexed:
                    modified = image.stat().st_mtime
                else:
                    continue
                name = image.resolve().relative_to(base).as_posix()
            except (OSError, ValueError):
                continue
            found[name] = modified
    items = sorted(found, key=lambda item: (found[item], item))
    return items if limit is None else items[-limit:]


def first_character(value):
    return (value or "").split(",")[0].strip()


def read_favorites(path):
    if path.is_symlink():
        raise ValueError(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {group: [] for group in FAVORITE_GROUPS}
    if (not isinstance(data, dict) or any(not isinstance(data.get(group), list) or
            any(not isinstance(tag, str) for tag in data[group]) for group in FAVORITE_GROUPS)):
        raise ValueError(path)
    return data


def write_json_file(path, data):
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.stem}-", delete=False, mode="w", encoding="utf-8") as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def favorite_label(value):
    if not isinstance(value, str):
        raise ValueError(value)
    label = value.strip()
    if not label or len(label) > 512 or "\0" in label:
        raise ValueError(value)
    return label


def merge_favorites(current, incoming):
    if not isinstance(incoming, dict) or any(not isinstance(incoming.get(group), list) for group in FAVORITE_GROUPS):
        raise ValueError("Invalid favorite groups")
    incoming = {group: [favorite_label(value) for value in incoming[group]] for group in FAVORITE_GROUPS}
    merged = {group: [] for group in FAVORITE_GROUPS}
    seen = set()
    for source in (current, incoming):
        for group in FAVORITE_GROUPS:
            for label in source[group]:
                key = label.casefold()
                if key not in seen:
                    merged[group].append(label)
                    seen.add(key)
    return merged


def character_index(path=CSV_PATH, root=IMAGES, *, cache=None, encrypted=False):
    file = Path(path)
    if not file.is_file():
        if cache is not None:
            cache.clear()
        return {}
    stat = file.stat()
    stamp = (file, root, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    cached = cache.get("index") if cache is not None else None
    if cached is not None and cached[0] == stamp:
        return cached[1]
    import csv
    csv.field_size_limit(10**9)
    rows = {}
    base = Path(root).resolve() if encrypted else None
    try:
        handle = file.open(encoding="utf-8-sig", errors="replace", newline="")
    except OSError:
        return {}
    try:
        for row in csv.DictReader(handle):
            name = row.get("file") or ""
            if not name.strip():
                continue
            character = (row.get("character") or "", ", ".join(row[k] for k in TAG_COLUMNS if row.get(k))[:4000])
            if base is not None:
                # The vault tagger indexes paths without file symlinks.
                rows[os.path.normpath(indexed_image_path(name, base))] = character
            else:
                for key in path_keys(name, root):
                    rows[key] = character
    except (OSError, csv.Error):
        return {}
    finally:
        handle.close()
    if cache is not None:
        cache["index"] = (stamp, rows)
    return rows


def image_characters(image, root, csv, *, encrypted, cache):
    names = character_index(csv, root, cache=cache, encrypted=encrypted)
    keys = (str(image),) if encrypted else path_keys(image, root)
    return next((names[key][0] for key in keys if key in names), "")


def read_info(rel, *, root=IMAGES, csv=CSV_PATH, encrypted=False, cache=None):
    base = Path(root).resolve()
    image = resolve_under(base, rel)
    index = character_index(csv, root, cache=cache, encrypted=encrypted)
    characters, details = index.get(str(image), ("", ""))
    text = ""
    txt = sidecar_path(image)
    if not (csv_only() and str(image) in index) and txt.is_file() and not txt.is_symlink() and not txt.parent.is_symlink():
        text = txt.read_text(encoding="utf-8", errors="replace")[:4000].strip()
    return {"text": text or details, "character": first_character(characters),
            "source": "txt" if text else "csv" if str(image) in index else ""}


def parse_progress(line):
    text = line.strip()
    found = {}
    download = re.search(r"(?:Скачивание|Download):\s+(\d+)%", text)
    if download:
        found["percent"] = int(download.group(1))
        found["detail"] = text
        found["kind"] = "download"
        return found
    tagging = re.search(r"(?:Разметка|Tagging):\s+(\d+)%", text)
    if tagging:
        found["percent"] = int(tagging.group(1))
        found["detail"] = text
        found["kind"] = "tag"
        return found
    sorting = re.search(r"(?:Раскладка|Sorting):\s+(\d+)\s+(?:из|of)\s+(\d+)", text)
    if sorting:
        done, total = int(sorting.group(1)), int(sorting.group(2))
        found["percent"] = int(done * 100 / total) if total else 0
        found["detail"] = text
        found["kind"] = "sort"
        return found
    if text.startswith(("Сейчас:", "Now:")):
        found["step"] = text
    elif text.startswith((
        "Модель скачана", "Модель уже скачана", "Модель загружена", "Готово", "Итого:",
        "Model downloaded", "Model already downloaded", "Model loaded", "Done", "Result:",
    )):
        found["step"] = text
        if text.startswith(("Готово", "Итого:", "Done", "Result:")):
            found["percent"] = 100
    return found


def flag_on(value):
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def reject_reason(model_state, job_running, mode, *, language=None):
    if not isinstance(mode, str) or mode not in MODES:
        return error_text(32, language=language)
    if job_running:
        return error_text(33, language=language)
    if mode in {"tag", "all"} and model_state != "ready":
        return error_text(34, language=language)
    return None


def preflight(mode, *, language=None, workspace=None, output=None):
    workspace = workspace or normal_workspace()
    output = output or workspace.output
    if mode in {"tag", "all"} and not os.path.isdir(workspace.images):
        return error_text(35, language=language)
    batch = os.environ.get("OUBI_BATCH_SIZE", "").strip() or "1"
    if mode in {"tag", "all"} and (not batch.isdigit() or int(batch) < 1):
        return error_text(36, language=language)
    if mode in {"sort", "plan", "all"} and not os.path.isdir(output) and output != workspace.excluded:
        return error_text(37, language=language)
    if mode in {"sort", "plan"} and not os.path.isfile(workspace.csv):
        return error_text(38, language=language)
    if mode in {"sort", "plan", "all"} and os.environ.get("OUBI_NSFW_FROM", "q") not in {"q", "e"}:
        return error_text(39, language=language)
    return None


# ===== COMMANDS =====
def tag_command(folders, *, device="cpu", architecture=None, gpu=None, python=None, workspace=None):
    workspace = workspace or normal_workspace()
    command = [
        python or sys.executable,
        str(HERE / "tag_folder.py"),
        *folders,
        "--model",
        os.environ.get("OUBI_MODEL", "").strip() or DEFAULT_MODEL,
        "--csv",
        workspace.csv,
        "--batch-size",
        os.environ.get("OUBI_BATCH_SIZE", "").strip() or "1",
        "--device",
        device,
    ]
    if workspace.excluded:
        command.extend(["--exclude", workspace.excluded])
    if architecture:
        command.extend(["--gpu-arch", architecture])
    if gpu:
        command.extend(["--gpu-uuid", gpu])
    if flag_on(os.environ.get("OUBI_NO_TXT")):
        command.append("--no-txt")
    if flag_on(os.environ.get("OUBI_FORCE")):
        command.append("--force")
    return command


def sort_command(plan=False, folders=None, *, workspace=None, output=None):
    workspace = workspace or normal_workspace()
    command = [
        sys.executable,
        str(HERE / "sort_images.py"),
        "--csv",
        workspace.csv,
        "--out",
        output or workspace.output,
        "--nsfw-from",
        os.environ.get("OUBI_NSFW_FROM", "q"),
    ]
    command.extend(["--source-root", workspace.images])
    if workspace.excluded:
        command.extend(["--exclude", workspace.excluded])
    if os.path.isfile(workspace.genders):
        command.extend(["--genders", workspace.genders])
    if folders:
        command.append("--only")
        command.extend(folders)
    if flag_on(os.environ.get("OUBI_MOVE")):
        command.append("--move")
    if plan:
        command.append("--dry-run")
    elif folders:
        command.extend(["--sorted-list", workspace.sorted_list])
    if flag_on(os.environ.get("OUBI_COPY_TXT")):
        command.append("--copy-txt")
    genres = [item for item in read_genres() if item]
    if genres:
        command.extend(["--genres", ",".join(genres)])
    return command


# ===== STATE =====
class _ReviewPaused(Exception):
    """Vault shutdown requested while waiting to recover an earlier operation."""


class App:
    def __init__(self, workspace=None, *, devices=None, index_guard=None):
        self.workspace = workspace
        self.vault = None if workspace else Vault()
        self.thumbnails = VaultThumbnails(workspace.data) if workspace is not None else None
        self.duplicate_store = None
        self.duplicate_lock = threading.Lock()
        self.lock = threading.Lock()
        self.review_ready = threading.Condition(self.lock)
        self.reviews = []
        self.review_worker = None
        self.review_paused = False
        self.review_version = 0
        self.review_removed = 0
        self.review_failed = 0
        self.review_mount = None
        self.gpu_lock = threading.Lock()
        self.rocm, self.nvidia = devices or (RocmRuntime(), NvidiaRuntime())
        self.gpu_prompt = None
        self.lines = []
        self.model_state = "downloading"
        self.model_revision = None
        self.job_running = False
        self.migration = None
        self.migration_worker = None
        self.job_result = None
        self.schedule_scope = None
        self.schedule_generation = 0
        self.cancel_requested = False
        self.job_mode = None
        self.job_id = ""
        self.phase = "download"
        self.step = text(22)
        self.detail = ""
        self.percent = None
        self.proc = None
        self.preview_file = ""
        self.tag_scan = None
        self.character_cache = {}
        self.folder_cache = None
        self.catalog = None
        self.index_guard = index_guard or threading.RLock()
        self.index_changes = set()
        self.gallery_removed = set()
        self.folder_scan = None
        self.scan_progress = None
        if self.workspace is not None:
            catalog = VaultIndex(self.workspace)
            try:
                recovered = self._recover_library()
                if recovered:
                    catalog.mark_dirty()
                reason = "interrupted" if recovered else catalog.restore()
            except (ValueError, csv.Error):
                self.note(error_text(444))
            except (OSError, sqlite3.Error, AttributeError) as error:
                self.note(error_text(262, error=error))
            else:
                if reason is None:
                    self.catalog = catalog
                else:
                    self.note(text({"missing": 258, "interrupted": 259, "destination": 260, "invalid": 261}[reason]))
            if self.catalog is not None:
                try:
                    catalog.add_missing_root_images(workspace)
                except (OSError, sqlite3.Error, AttributeError, csv.Error, ValueError) as error:
                    self.note(error_text(208) + " " + str(error))
            else:
                catalog.db.close()

    def _recover_library(self):
        workspace = self.paths
        recovered = recover_operations(workspace)
        recovered = recover_tags(workspace) or recovered
        if recovered:
            with self.index_guard:
                if self.catalog is not None:
                    self.catalog.mark_dirty()
                    self.close_catalog()
                self.character_cache.clear()
                with self.lock:
                    self._invalidate_folders()
        return recovered

    def _append_line(self, line):
        self.lines.append(line)
        del self.lines[:-300]

    def note(self, line, echo=True, *, download=False):
        text = line.strip()
        if not text:
            return
        with self.lock:
            if text.startswith(CHANGE_EVENT):
                try:
                    changes = json.loads(text.removeprefix(CHANGE_EVENT))
                except ValueError:
                    return
                if self.workspace is not None and isinstance(changes, list):
                    self.index_changes.update(path for path in changes if isinstance(path, str))
                return
            if text.startswith(TAG_PREVIEW_EVENT):
                try:
                    path = json.loads(text.removeprefix(TAG_PREVIEW_EVENT))
                except ValueError:
                    return
                if isinstance(path, str) and Path(path).is_absolute():
                    self.preview_file = path
                return
            if text.startswith(TAG_SCAN_EVENT):
                try:
                    stage, done, total = json.loads(text.removeprefix(TAG_SCAN_EVENT))
                except (TypeError, ValueError):
                    return
                if stage is None:
                    self.tag_scan = None
                elif (type(done) is int and done >= 0 and
                      ((stage == "discover" and total is None) or
                       (stage == "checking" and type(total) is int and 0 <= done <= total and total > 0))):
                    started = (self.tag_scan["started"] if self.tag_scan and self.tag_scan["stage"] == stage
                               else time.monotonic())
                    self.tag_scan = {"stage": stage, "done": done, "total": total, "started": started}
                return
            self._append_line(text)
            parsed = {} if download and self.phase != "download" else parse_progress(text)
            if "percent" in parsed:
                self.percent = parsed["percent"]
            if "detail" in parsed:
                self.detail = parsed["detail"]
            if "step" in parsed:
                self.step = parsed["step"]
            if "kind" in parsed:
                self.phase = parsed["kind"]
        if echo and self.workspace is None:
            print(text, flush=True)

    def gpu_line(self, line):
        with self.lock:
            self._append_line(line)
        vault_app = self.vault.app if self.vault else None
        if vault_app is not None:
            with vault_app.lock:
                vault_app._append_line(line)

    def gpu_note(self, message_id, language, **values):
        self.gpu_line(text(message_id, language=language, **values))

    def request_gpu_action(self, vendor, choice, language, *, action="install", version=None):
        if action not in ("install", "uninstall", "select"):
            raise GpuError(89)
        with self.gpu_lock:
            if self.gpu_prompt:
                raise GpuError(152)
            if self.gpu_busy():
                raise GpuError(120)
            runtime = self.rocm if vendor == "amd" else self.nvidia
            runtime.check_platform()
            if vendor == "amd":
                target, gpu = runtime.resolve(choice), None
                package = f"AMD ROCm {target}"
            else:
                target, gpu = runtime.resolve(choice)
                name = next((card["name"] for card in runtime.gpus() if card["uuid"] == gpu), gpu)
                package = f"{name} (CUDA {target})"
            if action == "select":
                def notify(message_id):
                    self.gpu_note(message_id, language, device="AMD" if vendor == "amd" else "NVIDIA")

                runtime.launch_select(target, gpu, version, notify=notify)
                return
            if action == "uninstall":
                runtime.check_removable(target, gpu)
                message = text(230, language=language, package=package)
            else:
                if runtime.installed(target, gpu):
                    raise GpuError(153)
                expected = runtime.download_size(target)
                size = f"{expected / 1e9:.2f}".rstrip("0").rstrip(".")
                message = text(141 if expected else 142, language=language, package=package, size=size)
            self.gpu_prompt = {"id": uuid4().hex, "vendor": vendor, "target": target, "gpu": gpu,
                               "action": action, "message": message}
            self.gpu_line(message)

    def gpu_busy(self):
        return any(runtime.installation_status()["state"] in GPU_BUSY_STATES
                   for runtime in (self.rocm, self.nvidia))

    def answer_gpu_prompt(self, prompt_id, answer, language):
        if not isinstance(answer, str) or (answer := answer.strip().lower()) not in {"y", "n"}:
            raise GpuError(144)
        with self.gpu_lock:
            prompt = self.gpu_prompt
            if not prompt or prompt["id"] != prompt_id:
                raise GpuError(145)
            self.gpu_prompt = None
            self.gpu_line(f"> {answer}")
            uninstall = prompt["action"] == "uninstall"
            if answer == "n":
                self.gpu_note(231 if uninstall else 143, language)
                return
            vendor, target, gpu = prompt["vendor"], prompt["target"], prompt["gpu"]
            runtime = self.rocm if vendor == "amd" else self.nvidia
            expected = 0 if uninstall else runtime.download_size(target)
            device = "AMD" if vendor == "amd" else "NVIDIA"

            def notify(message_id, transfer=None, downloaded=0, **values):
                if transfer:
                    values = {"progress": gpu_transfer_text(transfer, downloaded, expected, language)}
                self.gpu_note(message_id, language, device=device, **values)

            try:
                if vendor == "amd":
                    runtime.resolve(target)
                elif runtime.resolve(gpu) != (target, gpu):
                    raise GpuError(154)
                if uninstall:
                    runtime.launch_uninstall(target, gpu, notify=notify)
                elif runtime.installed(target, gpu):
                    notify(151)
                else:
                    runtime.launch_install(target, gpu, notify=notify)
            except GpuError as error:
                notify(error.message_id)
                raise

    def gpu_status(self, language):
        with self.gpu_lock:
            prompt = self.gpu_prompt
            rocm, nvidia = self.rocm.status(), self.nvidia.status()
        status = None
        for vendor, runtime in (("amd", rocm), ("nvidia", nvidia)):
            install = runtime["install"]
            if install["state"] not in GPU_BUSY_STATES:
                continue
            if install["state"] == "removing":
                status = {"step": text(234, language=language), "detail": "", "percent": 0}
                continue
            expected, downloaded = install.get("expected", 0), install.get("downloaded", 0)
            transfer = install.get("transfer")
            status = {
                "step": text(110 if vendor == "amd" else 136, language=language),
                "detail": (gpu_transfer_text(transfer, downloaded, expected, language) if transfer
                           else text(install.get("stage", 146), language=language)),
                "percent": min(99, 100 * downloaded / expected) if expected else 0,
            }
            if install["state"] == "checking":
                status.update(step=text(111, language=language), detail="", percent=100)
        public_prompt = {"id": prompt["id"], "message": prompt["message"]} if prompt else None
        return {"gpu_prompt": public_prompt, "gpu_progress": status,
                "rocm": rocm, "nvidia": nvidia}

    @property
    def paths(self):
        return self.workspace or normal_workspace()

    @property
    def favorites_path(self):
        return Path(self.paths.csv).parent / FAVORITES_NAME

    def toggle_favorite(self, relative, label):
        label = favorite_label(label)
        path = self.favorites_path
        favorites = read_favorites(path)
        key = label.casefold()
        for group in FAVORITE_GROUPS:
            matching = next((tag for tag in favorites[group] if tag.casefold() == key), None)
            if matching is not None:
                favorites[group].remove(matching)
                break
        else:
            workspace = self.paths
            image = resolve_under(workspace.images, relative)
            if image.suffix.lower() not in IMAGE_EXTS or not image.is_file() or in_output(image, workspace.excluded):
                raise ValueError(relative)
            characters = image_characters(image, workspace.images, workspace.csv,
                                          encrypted=self.workspace is not None, cache=self.character_cache)
            group = "character" if any(tag.strip().casefold() == key for tag in characters.split(",")) else "event"
            favorites[group].append(label)
        write_json_file(path, favorites)
        return favorites

    def import_favorites(self, incoming):
        path = self.favorites_path
        merged = merge_favorites(read_favorites(path), incoming)
        write_json_file(path, merged)
        return merged

    def folders(self, directory=""):
        catalog = self.catalog
        if catalog is not None and catalog.has_folder(directory):
            return [_folder_summary(name, *catalog.totals(name)) for name in catalog.children(directory)]
        paths = self.paths
        names = folder_paths(paths.images, directory, paths.excluded)
        self._ensure_count()
        with self.lock:
            summaries = self.folder_cache or {}
        return [summaries.get(name) or _folder_summary(name) for name in names]

    def folder_images(self, directory=""):
        catalog = self.catalog
        if catalog is not None and catalog.has_folder(directory):
            files = catalog.direct_images(directory)
        elif self.workspace is not None and catalog is None:
            # Status for an unlocked vault comes from its background index.
            return {"files": []}
        else:
            paths = self.paths
            root = Path(paths.images).resolve()
            try:
                folder, relative = resolve_source_folder(root, directory, paths.excluded)
            except ValueError:
                if self.workspace is not None:
                    return {"files": []}
                raise
            images = list(direct_image_files(folder))
            if not images:
                return {"files": []}
            sidecars = folder_sidecars(folder)
            tagged = {relative_path(path, root) for path in load_csv_paths(paths.csv)}
            prefix = relative + "/" if relative else ""
            files = ((prefix + image.name, sidecar_path(image).name in sidecars or prefix + image.name in tagged)
                     for image in images)
        pending = self.pending_deletion_paths()
        return {"files": [{"path": path, "tagged": bool(tagged)} for path, tagged in files if path not in pending]}

    def _ensure_count(self, *, refresh=False):
        with self.lock:
            if self.schedule_scope == "images":
                return False
            if self.job_running and self.job_mode != "plan":
                return False
            if self.folder_scan or ((self.catalog is not None or self.folder_cache is not None) and not refresh):
                return True
            if self.review_worker is not None:
                return False
            self.gallery_removed.clear()
            cancel = threading.Event()
            scan_id = uuid4().hex
            self.scan_progress = {"id": scan_id, "stage": "discover", "done": 0, "total": None}
            worker = threading.Thread(target=self._count_folders, args=(cancel, scan_id), daemon=True)
            self.folder_scan = (cancel, worker)
            try:
                worker.start()
            except RuntimeError:
                self.folder_scan = self.scan_progress = None
                self._append_line(error_text(436))
                return False
            return True

    def stop_folder_count(self):
        with self.lock:
            if not self.folder_scan:
                return
            cancel, worker = self.folder_scan
            cancel.set()
        worker.join(timeout=2)

    def _invalidate_folders(self):
        self.folder_cache = None
        self.catalog = None
        self.scan_progress = None
        if self.folder_scan:
            self.folder_scan[0].set()

    def close_catalog(self):
        if self.catalog is not None:
            self.catalog.db.close()
            self.catalog = None

    def duplicate_results(self):
        with self.duplicate_lock:
            if self.duplicate_store is None:
                self.duplicate_store = DuplicateStore(self.paths)
            return self.duplicate_store

    def check_duplicate_image(self, relative, revision, live_revision=None):
        try:
            _, saved, live, _ = duplicate_file(self.paths, relative)
            if saved == revision and (live_revision is None or live == live_revision):
                return live
        except (OSError, ValueError):
            pass
        raise DuplicateError(284, path=relative)

    def duplicate_page(self, index):
        store = self.duplicate_results()
        while True:
            with store.lock:
                with self.lock:
                    files, pairs = self._review_exclusions()
                page = store.page(index, files, pairs)
            try:
                for pair in (page["pair"], page["next"]):
                    if pair is not None:
                        for item in pair["images"]:
                            item["live_revision"] = self.check_duplicate_image(item["path"], item["revision"])
            except DuplicateError as error:
                with store.lock:
                    store.drop_pairs(error.values["path"])
            else:
                return page

    def _review_exclusions(self):
        pending = [item for item in self.reviews if item["state"] in ("waiting", "running")]
        return ({path for item in pending for path in item["files"]},
                [item["pair"][:2] for item in pending if not item["files"]])

    def pending_deletion_paths(self):
        with self.lock:
            return self._review_exclusions()[0]

    def _source_image_revision(self, relative):
        workspace = self.paths
        root = Path(workspace.images).resolve()
        excluded = Path(workspace.excluded).resolve() if workspace.excluded else None
        path = source_image_path(root, relative, excluded)
        revision = image_revision(path)
        return revision, content_revision(path, revision) if workspace.data else revision

    def queue_image_deletion(self, relative, revision, language):
        relative = Path(relative).as_posix()
        try:
            live, saved = self._source_image_revision(relative)
        except FileNotFoundError as error:
            raise DuplicateError(187) from error
        except OSError as error:
            raise DuplicateError(321, path=relative, error=str(error)) from error
        if revision != live:
            raise DuplicateError(187)
        with self.review_ready:
            if self.job_running or self.review_paused:
                raise DuplicateError(188)
            if relative in self._review_exclusions()[0]:
                raise DuplicateError(320, path=relative)
            self._enqueue_review({"files": (relative,), "revision": revision, "saved": saved, "language": language})

    def queue_duplicate_review(self, pair, decision, language):
        pair = tuple(pair)
        store = self.duplicate_results()
        with store.lock, self.review_ready:
            if self.job_running or self.review_paused:
                raise DuplicateError(283)
            files, pairs = self._review_exclusions()
            if (files.intersection(pair[:2]) or pair[:2] in pairs or not store.contains(*pair[:4])):
                raise DuplicateError(295)
            targets = {"left": [pair[1]], "right": [pair[0]], "both": pair[:2], "different": []}[decision]
            self._enqueue_review({"pair": pair, "decision": decision, "language": language, "files": targets})

    def _enqueue_review(self, item):
        item["state"] = "waiting"
        self.reviews.append(item)
        try:
            self._start_review_worker()
        except RuntimeError as error:
            self.reviews.remove(item)
            raise DuplicateError(315, error=str(error)) from error
        self.review_version += 1

    def _start_review_worker(self):
        if self.review_worker is None and any(item["state"] == "waiting" for item in self.reviews):
            worker = threading.Thread(target=self._work_duplicate_reviews, daemon=True)
            worker.start()
            self.review_worker = worker

    def _work_duplicate_reviews(self):
        while True:
            with self.review_ready:
                self.review_ready.wait_for(lambda: self.review_paused or self.folder_scan is None)
                item = next((item for item in self.reviews if item["state"] == "waiting"), None)
                if self.review_paused or item is None:
                    self.review_worker = None
                    self.review_version += 1
                    self.review_ready.notify_all()
                    return
                item["state"] = "running"
                self.review_version += 1
            language = item["language"]
            try:
                self._check_review_mount()
                if "pair" in item:
                    pair = item["pair"]
                    if item.get("remounted"):
                        left, right, left_revision, right_revision = pair[:4]
                        pair = [*pair[:4], self.check_duplicate_image(left, left_revision),
                                self.check_duplicate_image(right, right_revision)]
                    message = self.review_duplicate(pair, item["decision"], language)
                else:
                    message = self._delete_queued_image(item)
                state = "warning" if message else "done"
            except _ReviewPaused:
                with self.review_ready:
                    item["state"] = "waiting"
                continue
            except DuplicateError as error:
                state = "failed"
                message = f"[{error.code}] " + text(error.code, language=language, **error.values)
            except Exception as error:
                state = "failed"
                message = "[316] " + text(316, language=language, error=str(error))
            with self.review_ready:
                if message:
                    self._append_line(message)
                if item["files"] and state != "failed":
                    self.review_removed += 1
                    if self.workspace is None:
                        self.folder_cache = None
                if state == "failed":
                    self.review_failed += 1
                if item["files"] and state in ("warning", "failed"):
                    item.update(state=state, message=message)
                else:
                    self.reviews.remove(item)
                self.review_version += 1

    def pause_duplicate_reviews(self):
        with self.review_ready:
            self.review_paused = True
            self.review_ready.notify_all()
            self.review_ready.wait_for(lambda: self.review_worker is None)
            return self.reviews

    def resume_duplicate_reviews(self, reviews=None, mounted=None):
        with self.review_ready:
            if reviews is not None:
                self.reviews = reviews
                self.review_mount = mounted
                for item in reviews:
                    item["remounted"] = True
            self.review_paused = False
            try:
                self._start_review_worker()
            except RuntimeError as error:
                self.review_paused = True
                raise VaultError(315, error=str(error)) from error

    def deletion_status(self):
        with self.lock:
            return self._deletion_status()

    def _deletion_status(self):
        items = [{"files": item["files"], "state": item["state"], "message": item.get("message", "")}
                 for item in self.reviews if item["files"]]
        return {"items": items, "busy": self.review_worker is not None, "version": self.review_version,
                "removed": self.review_removed, "failed": self.review_failed}

    def review_duplicate(self, pair, decision, language):
        store = self.duplicate_results()
        with store.lock:
            if not store.contains(*pair[:4]):
                raise DuplicateError(295)
        self._check_review_mount()
        left, right, left_revision, right_revision, left_live, right_live = pair
        self.check_duplicate_image(left, left_revision, left_live)
        self.check_duplicate_image(right, right_revision, right_live)
        if decision == "different":
            try:
                store.dismiss(pair[:4])
            except (OSError, sqlite3.Error) as error:
                raise DuplicateError(285, error=str(error)) from error
            return ""
        validate_keep = None
        if decision == "both":
            files = [(left, left_live), (right, right_live)]
        else:
            keep, keep_revision, keep_live, remove, revision = (
                (left, left_revision, left_live, right, right_live) if decision == "left"
                else (right, right_revision, right_live, left, left_live)
            )
            files = [(remove, revision)]

            def validate_keep():
                self.check_duplicate_image(keep, keep_revision, keep_live)

        paths = [relative for relative, _ in files]
        try:
            cleanup, thumbnail_errors = self._remove_images(files, validate_keep=validate_keep)
        except ImageChangedError as error:
            raise DuplicateError(284, path=str(error)) from error
        except (OSError, ValueError, sqlite3.Error, csv.Error) as error:
            if decision == "both":
                raise DuplicateError(303, left=left, right=right, error=str(error)) from error
            raise DuplicateError(286, path=paths[0], error=str(error)) from error
        return self._finish_image_removal(paths, cleanup, thumbnail_errors, language)

    def _delete_queued_image(self, item):
        relative, = item["files"]
        revision = item["revision"]
        try:
            if item.get("remounted"):
                revision, saved = self._source_image_revision(relative)
                if saved != item["saved"]:
                    raise ImageChangedError(relative)
            cleanup, thumbnail_errors = self._remove_images([(relative, revision)])
        except (ImageChangedError, FileNotFoundError) as error:
            raise DuplicateError(187) from error
        except (OSError, ValueError, sqlite3.Error, csv.Error) as error:
            raise DuplicateError(322, path=relative, error=str(error)) from error
        return self._finish_image_removal(item["files"], cleanup, thumbnail_errors, item["language"])

    def _finish_image_removal(self, paths, cleanup, thumbnail_errors, language):
        warnings = []
        store = self.duplicate_store
        try:
            if store is None and (Path(self.paths.csv).parent / DATABASE_NAME).exists():
                store = self.duplicate_results()
            if store is not None:
                store.remove(*paths)
        except (OSError, sqlite3.Error, DuplicateError) as error:
            if store is not None:
                with store.lock:
                    with suppress(sqlite3.Error):
                        store.drop_pairs(*paths)
            detail = text(error.code, language=language, **error.values) if isinstance(error, DuplicateError) else str(error)
            code = 304 if len(paths) == 2 else 287
            warnings.append(f"[{code}] " + text(code, language=language, path=paths[0], error=detail))
        if cleanup:
            code = 305 if len(paths) == 2 else 189
            warnings.append(f"[{code}] " + text(code, language=language))
        for relative, error in thumbnail_errors:
            warnings.append("[306] " + text(306, language=language, path=relative, error=error))
        return " ".join(warnings)

    def _check_review_mount(self):
        if self.review_mount is not None and not self.review_mount():
            raise DuplicateError(317)

    def remove_image(self, relative, revision, *, validate_keep=None):
        cleanup, thumbnail_errors = self._remove_images([(relative, revision)], validate_keep=validate_keep)
        return cleanup or bool(thumbnail_errors)

    def _remove_images(self, files, *, validate_keep=None):
        workspace = self.paths
        index = Path(workspace.csv)
        if os.path.lexists(index.parent / JOURNAL) or os.path.lexists(journal_path(index)):
            # Vault close holds the guard while waiting for this queue to pause.
            while not self.index_guard.acquire(timeout=0.1):
                if self.review_paused:
                    raise _ReviewPaused
            try:
                self._recover_library()
            finally:
                self.index_guard.release()
        catalog = self.catalog

        def before_commit():
            self._check_review_mount()
            if validate_keep is not None:
                validate_keep()
            if catalog is not None:
                catalog.mark_dirty()

        cleanup_pending = delete_source_images(workspace.images, files, index=workspace.csv,
                                               sorted_list=workspace.sorted_list, excluded=workspace.excluded,
                                               before_commit=before_commit, final_check=validate_keep)
        relatives = [Path(relative).as_posix() for relative, _ in files]
        cache = self.thumbnails or VaultThumbnails(Path(workspace.csv).parent)
        thumbnail_errors = []
        for relative in relatives:
            try:
                cache.remove(relative)
            except OSError as error:
                thumbnail_errors.append((relative, str(error)))
        root = Path(workspace.images).resolve()
        with self.lock:
            if self.folder_scan is not None:
                self.gallery_removed.update(relatives)
            if any(Path(self.preview_file) == root / relative for relative in relatives):
                self.preview_file = ""
        if catalog is not None:
            try:
                for relative in relatives:
                    catalog.remove(relative)
                self._save_catalog(catalog)
            except sqlite3.Error:
                self.close_catalog()
                with self.lock:
                    self._invalidate_folders()
                self.note(error_text(208))
        return cleanup_pending, thumbnail_errors

    def _save_catalog(self, catalog):
        try:
            catalog.save()
        except (OSError, sqlite3.Error, AttributeError) as error:
            self.note(error_text(208) + " " + str(error))

    def _refresh_index(self, catalog):
        with self.index_guard:
            if self.catalog is not catalog:
                return
            if self.index_changes:
                workspace = self.paths
                base = Path(workspace.images)
                tags, sorted_paths = read_metadata(workspace)
                for raw in self.index_changes:
                    name = relative_path(raw, base)
                    if name is None or is_workspace_metadata(name):
                        continue
                    image = base / name
                    if (image.suffix.lower() not in IMAGE_EXTS or not image.is_file()
                            or image.resolve() != image or in_output(image, workspace.excluded)):
                        catalog.remove(name)
                        with suppress(OSError):
                            self.thumbnails.remove(name)
                        continue
                    tagged, modified, character, details, terms, source = image_metadata(image, tags.get(name))
                    for parent in Path(name).parents:
                        if parent.parts:
                            catalog.add_folder(parent.as_posix())
                    catalog.set_image(name, tagged, name in sorted_paths, modified, character, details, terms, source)
            self._save_catalog(catalog)

    def _count_folders(self, cancel, scan_id):
        found = None
        catalog = None
        visit = index_image = None
        last_stage = None
        last_report = 0.0

        def report(stage, done, total=None):
            nonlocal last_stage, last_report
            if stage == "done":
                return
            now = time.monotonic()
            if stage == last_stage and now - last_report < 0.2:
                return
            with self.lock:
                if not cancel.is_set():
                    self.scan_progress = {"id": scan_id, "stage": stage, "done": done, "total": total}
                    last_stage, last_report = stage, now

        try:
            paths = self.paths
            if self.workspace is not None:
                catalog = VaultIndex(paths).initialize()
                base = Path(paths.images)
                tags, sorted_paths = read_metadata(paths)
                catalog.add_folder("")
                tag_folder, sidecars = None, {}

                def visit(directory):
                    catalog.add_folder(directory.relative_to(base).as_posix() if directory != base else "")

                def index_image(image):
                    nonlocal tag_folder, sidecars
                    if image.parent != tag_folder:
                        tag_folder = image.parent
                        sidecars = folder_sidecars(tag_folder)
                    name = image.relative_to(base).as_posix()
                    tagged, modified, character, details, terms, source = image_metadata(image, tags.get(name), sidecars=sidecars)
                    laid = name in sorted_paths
                    catalog.set_image(name, tagged, laid, modified, character, details, terms, source)
                    return tagged, laid

            previews = VaultThumbnails(Path(paths.csv).parent)
            cached = [] if catalog is None and previews.root.is_dir() else None
            found = source_folders(paths.images, csv=paths.csv, sorted_list=paths.sorted_list,
                                   exclude=paths.excluded, cancelled=cancel.is_set, progress=report,
                                   include_descendants=True, visit_folder=visit, index_image=index_image,
                                   collect_path=cached.append if cached is not None else None)
            if cached is not None and not cancel.is_set():
                try:
                    previews.prune(cached)
                except OSError:
                    self.note(error_text(209))
            if catalog is not None and not cancel.is_set():
                with self.index_guard:
                    if not cancel.is_set():
                        for name in self.gallery_removed:
                            catalog.remove(name)
                        try:
                            self.thumbnails.prune(catalog.paths())
                        except OSError:
                            self.note(error_text(209))
                        self._save_catalog(catalog)
                        self.close_catalog()
                        self.catalog = catalog
                        total, _, _ = catalog.totals("")
                        found = [{"path": "", "total": total}]
        except (OSError, ValueError, sqlite3.Error, csv.Error) as error:
            found = None
            self.note(error_text(27, error=error))
        finally:
            if catalog is not None and self.catalog is not catalog:
                catalog.db.close()
            with self.lock:
                if found is not None and not cancel.is_set():
                    summaries = {item["path"]: item for item in found}
                    self.folder_cache = summaries
                    total = summaries[""]["total"] if "" in summaries else 0
                    self.scan_progress = {"id": scan_id, "stage": "done", "done": total, "total": total}
                else:
                    self.scan_progress = None
                self.folder_scan = None
                self.gallery_removed.clear()
                self.review_ready.notify_all()

    def gallery(self, directories, tags=None):
        paths = self.paths
        if self.catalog is not None:
            folders = [""] if directories is None else directories
            files = self.catalog.gallery(folders) if tags is None else self.catalog.search(folders, tags)
        else:
            with self.lock:
                scanning = self.workspace is not None and self.folder_scan and not self.folder_scan[0].is_set()
            if scanning:
                return {"scanning": True}
            if tags is not None:
                files = images_with_tags(tags, path=paths.csv, root=paths.images, exclude=paths.excluded,
                                         folders=directories)
            else:
                files = recent_tagged(directories, limit=None, root=paths.images, exclude=paths.excluded, csv=paths.csv)
        pending = self.pending_deletion_paths()
        return {"files": [path for path in files if path not in pending]}

    def status(self):
        with self.lock:
            preview = self.preview_file
            payload = {
                "model": self.model_state,
                "job_running": self.job_running,
                "job_mode": self.job_mode,
                "job_id": self.job_id,
                "schedule_generation": self.schedule_generation,
                "phase": self.phase,
                **self._job_progress(),
                "preview_file": "",
                "scan_progress": self.scan_progress,
                "migration": self.migration,
                "log": self.lines[-80:],
                "deletions": self._deletion_status(),
            }
        if preview:
            try:
                relative = Path(preview).relative_to(self.paths.images).as_posix()
                if relative not in self.pending_deletion_paths():
                    payload["preview_file"] = relative
            except ValueError:
                payload["preview_file"] = ""
        return payload

    def start_migration(self, options, language):
        with self.lock:
            if self.job_running or self.review_worker is not None or self.folder_scan is not None:
                raise MigrationError(401)
            self.job_mode = self.phase = "migration"
            self.job_id = uuid4().hex
            self.job_running = True
            self.job_result = None
            self.cancel_requested = False
            self.step, self.detail, self.percent = text(389, language=language), "", None
            self.migration = {"id": self.job_id, "running": True}
            try:
                worker = threading.Thread(target=self._run_migration, args=(options, language), daemon=True)
                self.migration_worker = worker
                worker.start()
            except RuntimeError as error:
                self.job_running = False
                self.job_mode = self.migration = self.migration_worker = None
                raise MigrationError(239) from error
            return self.job_id

    def _run_migration(self, options, language):
        workspace = self.paths
        touched = False
        report = {"moved": 0, "skipped": [], "warning": "", "error": ""}

        def progress(done, total):
            message = text(390, done=done, total=total, language=language)
            with self.lock:
                self.step, self.percent = message, round(done * 100 / total)

        def before_move():
            nonlocal touched
            if self.catalog is not None:
                self.catalog.mark_dirty()
            touched = True

        result = 0
        try:
            self._recover_library()
            moved, skipped, cleanup_pending = migrate(workspace, *options, cancelled=lambda: self.cancel_requested,
                                                      progress=progress, before_move=before_move)
            report.update(moved=len(moved), skipped=skipped)
            if cleanup_pending:
                report["warning"] = error_text(403, language=language)
            duplicate_path = Path(workspace.data or Path(workspace.csv).parent) / DATABASE_NAME
            if moved and (self.duplicate_store is not None or duplicate_path.is_file()):
                root = Path(workspace.images).resolve()
                store = self.duplicate_results()
                with store.lock:
                    store.remove(*(image.relative_to(root).as_posix() for image in moved))
        except InterruptedError:
            report["error"] = error_text(81, language=language)
            result = -15
        except MigrationError as error:
            report["error"] = f"[{error.code}] " + text(error.code, language=language, **error.values)
            result = 1
        except (OSError, ValueError, csv.Error, sqlite3.Error, DuplicateError) as error:
            if report["moved"]:
                report["warning"] = error_text(404, error=str(error), language=language)
            else:
                report["error"] = "[402] " + text(402, error=str(error), language=language)
                result = 1
        finally:
            if touched:
                with self.index_guard, self.lock:
                    self.close_catalog()
                    self._invalidate_folders()
                    self.character_cache.clear()
                    self.preview_file = ""
            message = report["error"] or text(393, count=report["moved"], language=language)
            with self.lock:
                self.step = message
                self.percent = None if result else 100
                self.migration = {"id": self.job_id, "running": False, **report}
                self.job_result = result
                self.job_mode = None
                self.job_running = False
            self.note(message)
            if touched and not self.cancel_requested:
                self._ensure_count()

    def _job_progress(self):
        progress = {"step": self.step, "detail": self.detail, "percent": self.percent}
        if self.tag_scan:
            scan = self.tag_scan
            progress["tag_scan"] = {"stage": scan["stage"], "done": scan["done"], "total": scan["total"],
                                    "elapsed": int(time.monotonic() - scan["started"])}
        return progress

    def download(self):
        with self.lock:
            self.model_state = "downloading"
            self.model_revision = None
            self.phase = "download"
            self.percent = None
            self.step = text(22)
        model = os.environ.get("OUBI_MODEL", "").strip() or DEFAULT_MODEL
        revision = None
        try:
            if os.path.isdir(model):
                from tag_folder import validate_local_model
                validate_local_model(model)
                self.note(text(56), download=True)
            else:
                from tag_folder import download_model

                def progress(message, **kwargs):
                    self.note(message, download=True)
                revision = download_model(model, emit=progress)
            with self.lock:
                self.model_revision = revision
                self.model_state = "ready"
                if self.phase == "download":
                    self.step = text(23)
                    self.percent = 100
        except Exception as error:
            self.note(error_text(24, error=error), download=True)
            with self.lock:
                self.model_state = "error"

    def retry_download(self):
        with self.lock:
            if self.model_state == "downloading" or self.job_running or self.schedule_scope:
                return False
            self.model_state = "downloading"
        try:
            threading.Thread(target=self.download, daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.model_state = "error"
                self._append_line(error_text(239))
            return False
        return True

    def start(self, mode, folders, *, language=None, device="cpu", architecture="auto", gpu="auto", destination=None):
        workspace = self.paths
        if destination is not None and destination not in ("vault", "output"):
            return error_text(171, language=language)
        if destination == "vault" and not workspace.excluded:
            return error_text(171, language=language)
        output = OUTPUT if destination == "output" else workspace.output
        paths, error = absolute_folders(folders, workspace.images, language=language, exclude=workspace.excluded)
        reason = error or preflight(mode, language=language, workspace=workspace, output=output)
        if reason:
            self.note(text(79, reason=reason, language=language))
            return reason
        gpu_runtime = gpu_target = arch = uuid = None
        if mode in {"tag", "all"}:
            if device not in ("cpu", "amd", "nvidia"):
                return error_text(122, language=language)
            try:
                if device == "amd":
                    gpu_runtime = self.rocm
                    gpu_target = arch = self.rocm.resolve(architecture)
                elif device == "nvidia":
                    gpu_runtime = self.nvidia
                    gpu_target, uuid = self.nvidia.resolve(gpu)
            except GpuError as error:
                return error_text(error.message_id, language=language)
        with self.lock:
            if self.job_running:
                return error_text(33, language=language)
            if self.review_worker is not None:
                return error_text(314, language=language)
            try:
                python = gpu_runtime.acquire(gpu_target, uuid) if gpu_runtime else None
            except GpuError as error:
                return error_text(error.message_id, language=language)
            self.job_running = True
            self.job_result = None
            self.cancel_requested = False
            self.job_mode = mode
            self.job_id = uuid4().hex
            self.percent = None
            self.detail = ""
            self.tag_scan = None
            self.phase = mode if mode == "duplicates" else "sort" if mode in {"sort", "plan"} else "tag"
            self.step = text(25, language=language)
            if mode not in {"plan", "duplicates"}:
                if self.catalog is None:
                    self._invalidate_folders()
                elif self.folder_scan:
                    self.folder_scan[0].set()
        tagging = (tag_command(paths, device=device, architecture=arch, gpu=uuid, python=python, workspace=workspace)
                   if mode in {"tag", "all"} else None)
        options = {"output": output} if self.workspace else {}
        if gpu_runtime:
            options["gpu_usage"] = (gpu_runtime, gpu_target)
        try:
            threading.Thread(target=self._run, args=(mode, paths, language, tagging), kwargs=options, daemon=True).start()
        except RuntimeError:
            if gpu_runtime:
                gpu_runtime.release(gpu_target)
            with self.lock:
                self.job_running = False
                self.job_mode = None
            return error_text(239, language=language)
        return None

    def _run(self, mode, folders, language, tagging, *, output=None, gpu_usage=None):
        if mode == "duplicates":
            self._run_duplicates(folders, language)
            return
        workspace = self.paths
        code = 0
        catalog = None
        self.index_changes.clear()
        refresh_index = False
        try:
            self._recover_library()
            catalog = self.catalog if mode != "plan" else None
            commands = [tagging] if tagging else []
            if mode in {"sort", "plan", "all"}:
                commands.append(sort_command(plan=mode == "plan", folders=folders, workspace=workspace, output=output))
            env = dict(os.environ, OUBI_JOB_LANGUAGE=language or read_lang(), PYTHONNOUSERSITE="1", OUBI_WEB_TAG_PREVIEW="1")
            if tagging:
                env["OUBI_PROGRESS_ROOT"] = str(Path(workspace.images).resolve())
                if self.model_revision:
                    env["OUBI_MODEL_REVISION"] = self.model_revision
            if catalog is not None:
                catalog.mark_dirty()
                env["OUBI_INDEX_EVENTS"] = "1"
                refresh_index = True
            for command in commands:
                with self.lock:
                    if self.cancel_requested:
                        code = -15
                        break
                    self.proc = subprocess.Popen(
                        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        env=env, cwd=workspace.data, text=True, bufsize=1, start_new_session=True,
                    )
                    proc = self.proc
                with proc.stdout:
                    for line in proc.stdout:
                        self.note(line)
                code = proc.wait()
                if code == 128 + signal.SIGTERM and self.cancel_requested:
                    code = -signal.SIGTERM
                with self.lock:
                    self.proc = None
                if code != 0:
                    break
        except (ValueError, csv.Error):
            code = 1
            self.note(error_text(444, language=language))
        except OSError as error:
            code = 1
            self.note(error_text(26, path=workspace.data or workspace.images, error=error, language=language))
        except Exception:
            code = 1
            raise
        finally:
            if gpu_usage:
                runtime, target = gpu_usage
                runtime.release(target)
            if refresh_index:
                try:
                    if code and self._recover_library():
                        self.note(text(259, language=language))
                    elif code:
                        with self.index_guard:
                            self.close_catalog()
                    else:
                        self._refresh_index(catalog)
                except (OSError, sqlite3.Error, ValueError, csv.Error):
                    with self.index_guard:
                        if self.catalog is catalog:
                            self.close_catalog()
                    self.note(error_text(208, language=language))
            with self.lock:
                self.job_result = code
                self.job_running = False
                self.job_mode = None
                self.tag_scan = None
                self.proc = None
                if mode != "plan" and self.catalog is None:
                    self._invalidate_folders()
            if code == 0:
                self.note(text(80, language=language))
            elif code < 0:
                self.note(error_text(81, language=language))
            else:
                self.note(error_text(82, code=code, language=language))

    def _run_duplicates(self, folders, language):
        last_report = 0
        last_step = None
        code = 1

        def progress(step, done, total):
            nonlocal last_report, last_step
            now = time.monotonic()
            if step == last_step and now - last_report < 0.15 and done != total:
                return
            message = text(step, language=language, done=done, total=total)
            with self.lock:
                self.step = message
                self.percent = (round(done * 100 / total) if total else None) if step != 274 else None
            last_report, last_step = now, step

        def report_error(code, **values):
            self.note(f"[{code}] " + text(code, language=language, **values))

        try:
            count = scan_duplicates(self.duplicate_results(), self.paths, folders, lambda: self.cancel_requested,
                                    progress, report_error)
            code = -15 if count is None else 0
            message = error_text(81, language=language) if count is None else text(275, language=language, count=count)
            self.note(message)
            with self.lock:
                self.step = message
                self.percent = None if count is None else 100
        except DuplicateError as error:
            report_error(error.code, **error.values)
            with self.lock:
                self.step = f"[{error.code}] " + text(error.code, language=language, **error.values)
        except (sqlite3.Error, ImportError) as error:
            code = 292 if isinstance(error, sqlite3.Error) else 296
            report_error(code, error=str(error))
            with self.lock:
                self.step = f"[{code}] " + text(code, language=language, error=str(error))
        finally:
            with self.lock:
                self.job_result = code
                self.job_running = False
                self.job_mode = None

    def stop(self):
        with self.lock:
            self.cancel_requested = True
            proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return


def reserve_schedule(app, rule):
    with app.vault.lock:
        if rule["source"] == "vault":
            try:
                app.vault.retry_close()
                if app.vault.manual_session_active():
                    return False
            except (OSError, VaultError):
                return False
        opened = app.vault.app
        with app.lock:
            if (app.schedule_scope or app.job_running or app.review_worker is not None
                    or (opened and (opened.job_running or opened.review_worker is not None))
                    or (rule["source"] == "images" and app.folder_scan is not None)
                    or (rule["action"] != "duplicates" and app.model_state == "downloading")):
                return False
            app.schedule_scope = rule["source"]
            return True


def release_schedule(app, rule):
    with app.vault.lock, app.lock:
        if rule["source"] == "images" and rule["action"] != "duplicates":
            app.folder_cache = None
            app.character_cache.clear()
        if rule["source"] == "images":
            app.schedule_generation += 1
        app.schedule_scope = None


def run_scheduled_operations(app, background, rule, stopping, report_progress):
    workspace = background.paths
    try:
        _, folder = resolve_source_folder(workspace.images, rule["folder"], workspace.excluded)
    except (OSError, ValueError):
        return 338
    modes = ("duplicates", "tag") if rule["action"] == "both" else (rule["action"],)
    failures = []
    for mode in modes:
        if stopping.is_set():
            return 336
        if mode == "tag" and app.model_state != "ready":
            failures.append(339)
            continue
        if mode == "duplicates":
            try:
                owner = app if rule["source"] == "images" else background
                background.duplicate_store = owner.duplicate_results()
            except (DuplicateError, OSError, sqlite3.Error):
                failures.append(482)
                continue
        try:
            failure = background.start(mode, [folder], device="cpu")
        except (OSError, ValueError, DuplicateError, sqlite3.Error):
            failures.append(341 if mode == "duplicates" else 340)
            continue
        if not failure:
            while background.job_running:
                with background.lock:
                    progress = background._job_progress()
                if rule["source"] == "vault":
                    progress["stage"] = 264 if mode == "duplicates" else 1
                report_progress(progress)
                if stopping.wait(0.2):
                    background.stop()
                    time.sleep(0.05)
            if stopping.is_set():
                return 336
        if failure or background.job_result != 0:
            failures.append(341 if mode == "duplicates" else 340)
    if len(failures) == 2 and 482 in failures:
        return 483
    return 346 if len(failures) == 2 else failures[0] if failures else 337


def close_scheduled_vault(app, private_vault):
    try:
        private_vault.close()
    except (VaultError, OSError):
        # Retain this private mount until a retry, the next reservation or shutdown can close it.
        with app.vault.lock:
            app.vault.pending_close = private_vault
            try:
                app.vault.retry_close()
            except (VaultError, OSError):
                return False
    return True


def execute_schedule(app, rule, password, stopping, report_progress):
    if stopping.is_set():
        return 336
    encrypted = rule["source"] == "vault"
    if encrypted and app.vault.path is None:
        return 345
    private_vault = Vault(app.vault.path, app.vault.mount) if encrypted else None
    if private_vault is not None:
        report_progress({"stage": 190})
        try:
            private_vault.unlock(password)
        except VaultError as error:
            if private_vault.process is not None and not close_scheduled_vault(app, private_vault):
                return 344
            return 164 if error.message_id == 164 else 343
        except OSError:
            return 343 if close_scheduled_vault(app, private_vault) else 344
    background = None
    try:
        if stopping.is_set():
            result = 336
        else:
            report_progress({"stage": 25})
            workspace = Workspace.encrypted(private_vault.mount) if private_vault else None
            background = App(workspace, devices=(app.rocm, app.nvidia))
            background.model_revision = getattr(app, "model_revision", None)
            result = run_scheduled_operations(app, background, rule, stopping, report_progress)
    except (OSError, ValueError, VaultError, DuplicateError, sqlite3.Error):
        result = 335
    finally:
        if private_vault is not None:
            report_progress({"stage": 369})
            try:
                if background is not None:
                    background.close_catalog()
                    if background.duplicate_store is not None:
                        background.duplicate_store.db.close()
            finally:
                if not close_scheduled_vault(app, private_vault):
                    result = 344
    return result


class Handler(BaseHTTPRequestHandler):
    schedules = None
    app = None

    def log_message(self, fmt, *args):
        return

    def _send(self, status, payload, content_type="application/json; charset=utf-8", *, cookie=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _language(self):
        return read_lang(header=self.headers.get("Accept-Language", ""))

    def _error_response(self, status, message_id, **values):
        return status, {"error": error_text(message_id, language=self._language(), **values)}

    def _error(self, status, message_id, **values):
        self._send(*self._error_response(status, message_id, **values))

    def _vault_owner(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        entry = cookie.get(COOKIE_NAME)
        return bool(entry and self.app.vault.owns(entry.value))

    def _cookie(self, token):
        cookie = SimpleCookie()
        cookie[COOKIE_NAME] = token
        entry = cookie[COOKIE_NAME]
        entry["httponly"] = True
        entry["samesite"] = "Strict"
        entry["path"] = "/"
        if self.headers.get("X-Forwarded-Proto") == "https":
            entry["secure"] = True
        if not token:
            entry["max-age"] = 0
        return entry.OutputString()

    def _scoped_app(self, scope):
        if not scope:
            return self.app
        vault = self.app.vault
        if scope == vault.scope and self._vault_owner():
            return vault.app
        return None

    def _migration_action(self, payload):
        scope = payload.get("scope", "")
        if self.headers.get_content_type() != "application/json" or not isinstance(scope, str):
            self._error(400, 89)
            return
        with self.app.vault.lock:
            app = self._scoped_app(scope)
            if app is None:
                response = self._error_response(409, 172)
            elif self.app.schedule_scope:
                response = self._error_response(409, 342)
            else:
                try:
                    options = migration_options(app.paths, payload)
                    response = (202, {"id": app.start_migration(options, self._language())})
                except MigrationError as error:
                    response = self._error_response(409 if error.code in (239, 401) else 400,
                                                error.code, **error.values)
        self._send(*response)

    def _review_duplicate(self, payload):
        scope = payload.get("scope", "")
        pair = payload.get("pair")
        decision = payload.get("decision")
        if (self.headers.get_content_type() != "application/json" or not isinstance(scope, str)
                or not isinstance(pair, list) or len(pair) != 6
                or not all(isinstance(value, str) and value for value in pair)
                or decision not in ("left", "both", "different", "right")):
            return self._error_response(400, 282)
        with self.app.vault.lock:
            app = self._scoped_app(scope)
            if app is None:
                return self._error_response(409, 172)
            if app is self.app and app.schedule_scope == "images":
                return self._error_response(409, 342)
            try:
                app.queue_duplicate_review(pair, decision, self._language())
            except DuplicateError as error:
                status = 409 if error.code in {284, 295} else 500
                return self._error_response(status, error.code, **error.values)
            except sqlite3.Error as error:
                return self._error_response(500, 297, error=str(error))
            return 202, {"ok": True}

    def _delete_image(self, payload):
        scope = payload.get("scope")
        path = payload.get("path")
        revision = payload.get("revision")
        if (self.headers.get_content_type() != "application/json"
                or not isinstance(scope, str) or not isinstance(path, str) or not isinstance(revision, str)
                or not revision or len(revision) > 160):
            self._error(400, 89)
            return
        with self.app.vault.lock:
            app = self._scoped_app(scope)
            if app is None:
                response = self._error_response(409, 172)
            elif app is self.app and app.schedule_scope == "images":
                response = self._error_response(409, 342)
            else:
                try:
                    app.queue_image_deletion(path, revision, self._language())
                    response = (202, {"ok": True})
                except DuplicateError as error:
                    status = 409 if error.code in (187, 188, 320) else 500
                    response = self._error_response(status, error.code, **error.values)
                except ValueError:
                    response = self._error_response(404, 87)
        self._send(*response)

    def _vault_action(self, path, payload):
        if self.headers.get_content_type() != "application/json":
            self._error(400, 89)
            return
        vault = self.app.vault
        cookie = None
        with vault.lock:
            try:
                if getattr(self.app, "schedule_scope", None) == "vault":
                    raise VaultError(342)
                if path == "/api/vault/unlock" and payload.get("end_previous") is True:
                    vault.end_previous(payload.get("session"), payload.get("password"))
                elif path == "/api/vault/unlock":
                    vault.unlock(payload.get("password"))
                    try:
                        workspace = Workspace.encrypted(vault.mount)
                        vault.app = App(workspace, devices=(self.app.rocm, self.app.nvidia), index_guard=vault.lock)
                        catalog = vault.app.catalog
                        refresh = catalog is not None and catalog.needs_format_scan()
                        if refresh:
                            vault.app.note(text(263))
                        vault.app._ensure_count(refresh=refresh)
                        vault.resume_duplicate_reviews()
                    except (OSError, ValueError, VaultError) as error:
                        vault.close()
                        if isinstance(error, VaultError):
                            raise
                        raise VaultError(249, str(error), path=vault.mount / ".oubi") from error
                else:
                    if not self._vault_owner():
                        raise VaultError(172)
                    if vault.app.status()["job_running"]:
                        raise VaultError(173)
                    vault.close()
            except VaultError as error:
                message = error_text(error.message_id, language=self._language(), **error.values)
                if error.detail:
                    message += "\n" + error.detail
                response = {"error": message, "code": error.message_id}
                if error.message_id == 167:
                    response["session"] = vault.session
                status = 409
            except (OSError, ValueError) as error:
                message = error_text(169 if path == "/api/vault/unlock" else 170, language=self._language())
                status, response = 409, {"error": message + "\n" + str(error)}
            else:
                folder = vault.app.paths.start_folder if vault.app is not None else ""
                status, response = 200, {"scope": vault.scope, "folder": folder}
                cookie = self._cookie(vault.token)
        self._send(status, response, cookie=cookie)

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        path = parsed.path
        if path == "/api/schedules" and self.schedules is not None:
            try:
                rules = self.schedules.public(vault_owner=self._vault_owner())
            except ScheduleError as error:
                self._error(500, error.code)
                return
            ready = tpm_available()
            data = {"rules": rules, "vault": self.app.vault.path is not None, "tpm": ready}
            if self.schedules.invalid:
                data["invalid"] = self.schedules.invalid
            if not ready and tpm_service_configured():
                data["tpm_error"] = 365
            self._send(200, data)
            return
        if path in APP_ASSETS:
            try:
                asset = (HERE / path.lstrip("/")).read_bytes()
                if DEV and path.endswith(".webmanifest"):
                    manifest = json.loads(asset)
                    manifest.update(name="Oubi dev", short_name="Oubi dev", id="/oubi-dev")
                    asset = json.dumps(manifest).encode()
            except OSError:
                self._error(404, 88)
            else:
                self._send(200, asset, APP_ASSETS[path])
            return
        vault = self.app.vault
        scope = query.get("scope", [""])[0]
        if path == "/api/status":
            gpu = self.app.gpu_status(self._language())
            normal = self.app.status()
            scope, opened_app = vault.scope, vault.app
            state = normal
            authorized = bool(opened_app and self._vault_owner())
            if authorized:
                vault_state = opened_app.status()
                # Scoped filesystem requests can hold the vault lock while the NAS responds.
                authorized = opened_app is vault.app and scope == vault.scope
                if authorized:
                    state = vault_state
                    if state["phase"] == "download":
                        for field in ("step", "detail", "percent"):
                            state[field] = normal[field] if normal["phase"] == "download" else None
            self._send(200, {**state, **gpu, "model": normal["model"],
                             "model_revision": self.app.model_revision,
                             "vault_enabled": vault.path is not None,
                             "vault_scope": scope if authorized else "",
                             "vault_folder": opened_app.paths.start_folder if authorized else ""})
            return
        if path == "/":
            with vault.lock:
                opened = self._vault_owner()
                workspace = vault.app if opened else self.app
                folder = workspace.paths.start_folder
                page = page_bytes(
                    [] if folder else workspace.folders(), read_theme(), read_genres(), read_layout(),
                    self._language(), load_catalogs(), read_language_choice(),
                    vault_enabled=vault.path is not None, vault_scope=vault.scope if opened else "", vault_folder=folder,
                )
            self._send(200, page, "text/html; charset=utf-8")
            return
        if path == "/api/thumbnail":
            self._send(*self._thumbnail_response(query.get("path", [""])[0], scope,
                                                 duplicates=query.get("duplicates") == ["1"],
                                                 expected_revision=query.get("revision", [None])[0]))
            return
        with vault.lock if scope else nullcontext():
            app = self._scoped_app(scope)
            if app is None:
                response = self._error_response(409, 172)
            else:
                response = self._file_response(path, query, app)
        if path == "/api/file" and response[0] == 200 and response[2] == "image/jxl" and query.get("display") == ["1"]:
            accepted = self.headers.get("Accept", "").split(",")
            if not any(media.strip() == "image/jxl" for media in accepted):
                display = render_jpeg_xl_for_browser(response[1])
                if scope and self._scoped_app(scope) is not app:
                    response = self._error_response(409, 172)
                else:
                    response = (200, display, "image/png") if display else self._error_response(422, 410)
        self._send(*response)

    def _thumbnail_response(self, relative, scope, *, duplicates=False, expected_revision=None):
        if not scope and not duplicates:
            return self._error_response(404, 87)
        vault = self.app.vault
        try:
            with vault.lock:
                app = self._scoped_app(scope)
                if app is None:
                    return self._error_response(409, 172)
                workspace = app.paths
                root = Path(workspace.images).resolve()
                file = resolve_under(root, relative)
                if file.suffix.lower() not in IMAGE_EXTS or in_output(file, workspace.excluded):
                    raise ValueError(relative)
                name = file.relative_to(root).as_posix()
                revision = image_revision(file)
                if expected_revision is not None and expected_revision != revision:
                    return self._error_response(409, 284, path=name)
                thumbnails = app.thumbnails or VaultThumbnails(Path(workspace.csv).parent)
                cached = None
                with suppress(OSError):
                    cached = thumbnails.read(name, revision)
                if cached is not None:
                    return 200, cached, "image/webp"
                original = file.read_bytes()

            preview = render_thumbnail(original, jpeg_xl=file.suffix.lower() == JPEG_XL_SUFFIX)
            with vault.lock:
                if self._scoped_app(scope) is not app:
                    return self._error_response(409, 172)
                if image_revision(file) != revision:
                    return self._error_response(409, 284, path=name)
                if preview is not None:
                    with suppress(OSError):
                        thumbnails.write(name, revision, preview)
                    try:
                        if image_revision(file) != revision:
                            raise ValueError(relative)
                    except (OSError, ValueError):
                        with suppress(OSError):
                            thumbnails.remove(name)
                        raise
                    return 200, preview, "image/webp"
            return 200, original, content_type(file)
        except (FileNotFoundError, NotADirectoryError, ValueError):
            return self._error_response(404, 87)
        except OSError as error:
            return self._error_response(500, 411, error=error.strerror or str(error))

    def _file_response(self, path, query, app):
        workspace = app.paths
        rel = query.get("path", [""])[0]
        directories = query.get("folder", [])
        from_output = query.get("root", ["output" if path == "/api/browse" else "images"])[0] == "output"
        root = workspace.output if from_output else workspace.images
        excluded = None if from_output else workspace.excluded

        if path == "/api/duplicates":
            index = query.get("index", ["0"])[0]
            if not index.isascii() or not index.isdigit() or len(index) > 9:
                return self._error_response(400, 281)
            try:
                return 200, app.duplicate_page(int(index))
            except DuplicateError as error:
                return self._error_response(500, error.code, **error.values)
            except sqlite3.Error as error:
                return self._error_response(500, 298, error=str(error))

        try:
            if path == "/api/migration/folders":
                folder = migration_folder(workspace, query.get("folder", [""])[0])
                base = Path(workspace.images).resolve()
                excluded = Path(workspace.excluded) if workspace.excluded else None
                children = [child.relative_to(base).as_posix() for child in folder.iterdir()
                            if not child.name.startswith(".") and child.name != "tags" and child != excluded
                            and not QUARTER_FOLDER.fullmatch(child.name)
                            and not child.is_symlink() and child.is_dir()]
                return 200, {"children": sorted(children, key=str.casefold)}
            if path == "/api/folders":
                return 200, app.folders(directories[0] if directories else "")
            if path == "/api/folder-images":
                return 200, app.folder_images(directories[0] if directories else "")
            if path == "/api/favorites":
                return 200, read_favorites(app.favorites_path)
            if path == "/api/recent":
                return 200, app.gallery(directories)
            if path == "/api/tagged":
                return 200, app.gallery(query.get("folder"), query.get("tag", []))
            if path == "/api/vocabulary":
                tags = (app.catalog.vocabulary(directories) if app.catalog is not None else
                        tags_in_folders(directories, path=workspace.csv, root=workspace.images, exclude=workspace.excluded))
                return 200, {"tags": tags}
            if path == "/api/browse":
                if in_output(resolve_under(root, rel), excluded):
                    raise ValueError(rel)
                data = browse_dir(root, rel)
                if excluded:
                    data["items"] = [item for item in data["items"] if not in_output(Path(root) / item["path"], excluded)]
                return 200, data
            if path == "/api/revision":
                image = source_image_path(Path(workspace.images).resolve(), rel,
                                          Path(workspace.excluded) if workspace.excluded else None)
                return 200, {"revision": image_revision(image)}
            if path == "/api/tags":
                file = resolve_under(workspace.images, rel)
                if in_output(file, workspace.excluded):
                    raise ValueError(rel)
                data = None
                if app.catalog is not None and not app.status()["job_running"]:
                    data = app.catalog.details(rel)
                if data is None:
                    data = read_info(rel, root=workspace.images, csv=workspace.csv,
                                     encrypted=bool(workspace.excluded), cache=app.character_cache)
                if file.suffix.lower() in IMAGE_EXTS and file.is_file():
                    data["revision"] = image_revision(file)
                return 200, data
            if path == "/api/file":
                file = resolve_under(root, rel)
                if not file.is_file() or file.suffix.lower() not in IMAGE_EXTS or in_output(file, excluded):
                    raise ValueError(rel)
                if "revision" in query and image_revision(file) != query["revision"][0]:
                    return self._error_response(409, 284, path=rel)
                contents = file.read_bytes()
                if "revision" in query and image_revision(file) != query["revision"][0]:
                    return self._error_response(409, 284, path=rel)
                return 200, contents, content_type(file)
        except (FileNotFoundError, NotADirectoryError, ValueError):
            return self._error_response(404, 87 if path in {"/api/tags", "/api/file"} else 86)
        except OSError as error:
            code = 411 if path == "/api/file" else 412 if path == "/api/tags" else 413
            return self._error_response(500, code, error=error.strerror or str(error))
        return self._error_response(404, 88)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            limit = 8 * 1024 * 1024 if parsed.path == "/api/favorites/import" else 200000
            if not 0 <= length <= limit:
                raise ValueError("Invalid body length")
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
        except ValueError:
            self._error(400, 89)
            return
        if parsed.path == "/api/schedules" and self.schedules is not None:
            self._schedule_action(payload)
            return
        if parsed.path == "/api/migration":
            self._migration_action(payload)
            return
        if parsed.path == "/api/theme":
            if not write_theme(payload.get("theme")):
                self._error(400, 90)
                return
            self._send(200, {"theme": read_theme()})
            return
        if parsed.path == "/api/language":
            if not write_lang(payload.get("language")):
                self._error(400, 91)
                return
            self._send(200, {"choice": read_language_choice(), "language": self._language()})
            return
        if parsed.path in {"/api/layout", "/api/layout/import"}:
            replace = parsed.path.endswith("/import")
            if replace and self.headers.get_content_type() != "application/json":
                self._error(400, 89)
                return
            try:
                saved = write_layout(payload, replace=replace)
            except OSError:
                saved = False
            if not saved:
                self._error(400, 92)
                return
            self._send(200, read_layout())
            return
        if parsed.path == "/api/genres":
            try:
                saved = write_genres(payload.get("genres"))
            except (OSError, ValueError):
                self._error(500, 431)
                return
            if not saved:
                self._error(400, 93)
                return
            self._send(200, {"genres": read_genres()})
            return
        if parsed.path in {"/api/favorites", "/api/favorites/import"}:
            importing = parsed.path.endswith("/import")
            scope, relative, label = (payload.get(key) for key in ("scope", "path", "tag"))
            if self.headers.get_content_type() != "application/json" or not all(
                    isinstance(value, str) for value in ((scope,) if importing else (scope, relative, label))):
                self._error(400, 89)
                return
            with self.app.vault.lock:
                app = self._scoped_app(scope)
                if app is None:
                    response = self._error_response(409, 172)
                else:
                    try:
                        favorites = (app.import_favorites(payload.get("favorites")) if importing
                                     else app.toggle_favorite(relative, label))
                        response = (200, favorites)
                    except (OSError, ValueError):
                        response = self._error_response(409, 232 if importing else 217)
            self._send(*response)
            return
        if parsed.path in {"/api/vault/unlock", "/api/vault/lock"}:
            self._vault_action(parsed.path, payload)
            return
        if parsed.path == "/api/image/delete":
            self._delete_image(payload)
            return
        if parsed.path == "/api/duplicates/review":
            self._send(*self._review_duplicate(payload))
            return
        if parsed.path == "/api/folders/recount":
            scope = payload.get("scope", "")
            if self.headers.get_content_type() != "application/json" or not isinstance(scope, str):
                self._error(400, 89)
                return
            with self.app.vault.lock if scope else nullcontext():
                app = self._scoped_app(scope)
                if app is None:
                    response = self._error_response(409, 172)
                elif app._ensure_count(refresh=True):
                    response = (202, {"ok": True})
                else:
                    response = self._error_response(409, 33)
            self._send(*response)
            return
        if parsed.path == "/api/stop":
            scope = parse_qs(parsed.query).get("scope", [""])[0]
            with self.app.vault.lock if scope else nullcontext():
                app = self._scoped_app(scope)
                if app is None:
                    response = self._error_response(409, 172)
                else:
                    app.stop()
                    response = (200, {"ok": True})
            self._send(*response)
            return
        if parsed.path == "/api/download":
            if not self.app.retry_download():
                self._error(409, 99)
                return
            self._send(200, {"ok": True})
            return
        if parsed.path in {"/api/rocm", "/api/nvidia", "/api/terminal"}:
            if self.headers.get_content_type() != "application/json":
                self._error(400, 89)
                return
            language = self._language()
            try:
                if parsed.path == "/api/terminal":
                    self.app.answer_gpu_prompt(payload.get("id"), payload.get("answer"), language)
                else:
                    vendor, field = ("amd", "architecture") if parsed.path == "/api/rocm" else ("nvidia", "gpu")
                    self.app.request_gpu_action(vendor, payload.get(field, "auto"), language,
                                                action=payload.get("action", "install"), version=payload.get("version"))
            except GpuError as error:
                if parsed.path != "/api/terminal":
                    self.app.gpu_note(error.message_id, language)
                self._error(409, error.message_id)
                return
            self._send(202, {"ok": True})
            return
        if parsed.path != "/api/job":
            self._error(404, 88)
            return
        scope = payload.get("scope", "")
        if not isinstance(scope, str):
            self._error(400, 89)
            return
        self._send(*self._job_response(scope, payload))

    def _job_response(self, scope, payload):
        with self.app.vault.lock:
            app = self._scoped_app(scope)
            if app is None:
                return self._error_response(409, 172)
            mode = payload.get("mode")
            if self.app.schedule_scope:
                return self._error_response(409, 342)
            normal = self.app.status()
            vault_app = self.app.vault.app
            busy = normal["job_running"] or bool(vault_app and vault_app.status()["job_running"])
            language = self._language()
            reason = reject_reason(normal["model"], busy, mode, language=language)
            if reason is None:
                if app is not self.app:
                    app.model_revision = self.app.model_revision
                reason = app.start(
                    mode, payload.get("folders") or [], language=language,
                    device=payload.get("device", "cpu"), architecture=payload.get("architecture", "auto"),
                    gpu=payload.get("gpu", "auto"), destination=payload.get("destination"),
                )
            if reason:
                return 409, {"error": reason}
            return 200, {"ok": True, "job_id": app.status()["job_id"]}

    def _schedule_action(self, payload):
        if self.headers.get_content_type() != "application/json":
            self._error(400, 89)
            return
        operation = payload.get("operation")
        id_ = payload.get("id")
        try:
            if operation != "add" and (not isinstance(id_, str) or re.fullmatch(r"[0-9a-f]{32}", id_) is None):
                raise ScheduleError(332)
            if operation in ("add", "edit"):
                source = payload.get("source")
                if source == "vault" and self.app.vault.path is None:
                    raise ScheduleError(345)
                fields = (payload.get("cron"), source, payload.get("folder"), payload.get("action"), payload.get("password"))
            if operation == "add":
                id_ = self.schedules.add(*fields)
            elif operation == "edit":
                self.schedules.edit(id_, *fields)
            elif operation == "reset":
                self.schedules.reset(id_)
            elif operation == "password":
                self.schedules.replace_password(id_, payload.get("password"))
            elif operation == "run":
                self.schedules.run_now(id_)
            elif operation == "stop":
                self.schedules.stop_now(id_)
            else:
                raise ScheduleError(331)
        except ScheduleError as error:
            status = 500 if error.code in (327, 329, 330, 480, 481) else 409 if error.code in (326, 334, 345, 365, 372, 373) else 400
            self._error(status, error.code)
            return
        self._send({"add": 201, "run": 202}.get(operation, 200), {"id": id_})


def main():
    app = App()

    def cleanup_gpu_packages():
        for runtime in (app.rocm, app.nvidia):
            try:
                runtime.cleanup()
            except GpuError as error:
                app.note(error_text(error.message_id))

    try:
        app._recover_library()
    except OSError as error:
        app.note(error_text(460, error=error))
    except (ValueError, csv.Error):
        app.note(error_text(444))
    Handler.app = app
    port = int(os.environ.get("OUBI_LISTEN", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    schedules = Schedules(Path(app.paths.csv).parent / "schedules.json", write_json_file,
                          lambda rule: reserve_schedule(app, rule),
                          lambda rule, password, stopping, progress: execute_schedule(app, rule, password, stopping, progress),
                          lambda rule: release_schedule(app, rule), lambda code: print(f"[{code}] {text(code)}", flush=True))
    Handler.schedules = schedules
    threading.Thread(target=app.download, daemon=True).start()
    app._ensure_count()
    print(text(28, port=port), flush=True)
    names = folder_names()
    if not names:
        print(text(29), flush=True)
    elif names == [""]:
        print(text(30), flush=True)
    else:
        print(text(31, count=len(names)), flush=True)
    def shutdown(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    try:
        schedules.start()
        try:
            threading.Thread(target=cleanup_gpu_packages).start()
        except RuntimeError:
            app.note(error_text(502))
        server.serve_forever()
    finally:
        server.server_close()
        schedules.close()
        app.pause_duplicate_reviews()
        opened = app.vault.app
        for workspace in (app, opened):
            if workspace is not None and (worker := workspace.migration_worker) is not None and worker.is_alive():
                workspace.stop()
                worker.join()
        for workspace in (app, opened):
            if workspace is not None:
                workspace.stop()
                while workspace.status()["job_running"]:
                    time.sleep(0.05)
        if app.duplicate_store is not None:
            app.duplicate_store.db.close()
        with app.vault.lock:
            try:
                app.vault.close()
            except VaultError as error:
                message = error_text(error.message_id, **error.values)
                print(message + ("\n" + error.detail if error.detail else ""), flush=True)


if __name__ == "__main__":
    main()
