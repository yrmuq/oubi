"""Rebuildable SQLite catalog for one unlocked Cryptomator workspace."""
import csv
import json
import os
import sqlite3
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from oubi_files import WORKSPACE_METADATA_DIR, direct_image_files, indexed_image_path, sidecar_path, sync_directory

CHANGE_EVENT = "OUBI_INDEX_CHANGES "
INDEX_NAME = "index.sqlite3"
DIRTY_NAME = "index.dirty"
VERSION = 4
TAG_COLUMNS = ("rating", "character", "copyright", "style", "general", "meta")


def report_changes(paths):
    if os.environ.get("OUBI_INDEX_EVENTS") == "1":
        print(CHANGE_EVENT + json.dumps([str(path) for path in paths]), flush=True)


def relative_path(value, root):
    if not value:
        return None
    try:
        return Path(os.path.normpath(indexed_image_path(value, root))).relative_to(root).as_posix()
    except ValueError:
        return None


def tags_from(text):
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def csv_only():
    return os.environ.get("OUBI_NO_TXT", "").strip().lower() in {"1", "true", "yes"}


def read_metadata(workspace):
    root = Path(workspace.images)
    rows = {}
    file = Path(workspace.csv)
    if file.is_file():
        csv.field_size_limit(10**9)
        with file.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames and reader.fieldnames.count("file") != 1:
                raise ValueError(file)
            for row in reader:
                if not row.get("file") or None in row or None in row.values():
                    raise ValueError(file)
                path = relative_path(row.get("file"), root)
                if path is not None:
                    rows[path] = row
    file = Path(workspace.sorted_list)
    sorted_paths = set()
    if file.is_file():
        with file.open(encoding="utf-8", errors="replace") as handle:
            sorted_paths.update(relative_path(line.rstrip("\r\n"), root) for line in handle)
    return rows, sorted_paths


def folder_sidecars(folder):
    directory = folder / "tags"
    if directory.is_symlink():
        return {}
    try:
        with os.scandir(directory) as entries:
            return {entry.name: entry for entry in entries
                    if entry.name.endswith(".txt") and entry.is_file(follow_symlinks=False)}
    except (FileNotFoundError, NotADirectoryError):
        return {}


def image_metadata(image, row, *, sidecars=None):
    sidecar = sidecar_path(image)
    try:
        if row is not None and csv_only():
            info = None
        elif sidecars is None and not sidecar.parent.is_symlink():
            info = sidecar.lstat()
        else:
            entry = sidecars.get(sidecar.name) if sidecars else None
            info = entry.stat(follow_symlinks=False) if entry is not None else None
    except FileNotFoundError:
        info = None
    sidecar_text = None
    if info is not None and stat.S_ISREG(info.st_mode):
        try:
            sidecar_text = sidecar.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            pass
    if sidecar_text is not None:
        modified = info.st_mtime
    else:
        modified = image.stat().st_mtime if row is not None else 0
    row_tags = [tag for column in TAG_COLUMNS for tag in tags_from((row or {}).get(column))]
    character = tags_from((row or {}).get("character"))[:1]
    use_txt = bool((sidecar_text or "").strip()) or row is None and sidecar_text is not None
    details = sidecar_text if use_txt else ", ".join(row_tags)
    terms = {tag.casefold(): tag for tag in row_tags + tags_from(sidecar_text)}
    source = "txt" if use_txt else "csv" if row is not None else ""
    return (bool(source), modified, "".join(character), details[:4000], terms, source)


def folder_clause(directories, column):
    if "" in directories:
        return "1", []
    if len(directories) > 100:
        return (f"EXISTS (SELECT 1 FROM json_each(?) WHERE {column} >= value || '/' AND {column} < value || '0')",
                [json.dumps(directories)])
    conditions, values = [], []
    for name in directories:
        conditions.append(f"({column} >= ? AND {column} < ?)")
        values.extend((name + "/", name + "0"))
    return " OR ".join(conditions) or "0", values


class VaultIndex:
    def __init__(self, workspace):
        self.directory = Path(workspace.data)
        self.excluded = relative_path(workspace.excluded, Path(workspace.images))
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.term_ids = {}
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA trusted_schema = OFF")
        self.db.execute("PRAGMA temp_store = MEMORY")

    def initialize(self):
        self.db.executescript(f"""
            PRAGMA user_version = {VERSION};
            CREATE TABLE config (excluded TEXT, csv_only INTEGER);
            CREATE TABLE folders (path TEXT PRIMARY KEY, parent TEXT);
            CREATE INDEX folder_parent ON folders(parent);
            CREATE TABLE images (
                id INTEGER PRIMARY KEY, path TEXT UNIQUE, tagged INTEGER, sorted INTEGER,
                modified REAL, character TEXT, details TEXT, source TEXT
            );
            CREATE TABLE terms (id INTEGER PRIMARY KEY, key TEXT UNIQUE, label TEXT);
            CREATE TABLE tags (
                image INTEGER REFERENCES images(id) ON DELETE CASCADE,
                term INTEGER REFERENCES terms(id), PRIMARY KEY(image, term)
            ) WITHOUT ROWID;
            CREATE INDEX tag_search ON tags(term, image);
        """)
        self.db.execute("INSERT INTO config VALUES (?, ?)", (self.excluded, csv_only()))
        return self

    def restore(self):
        """Load the saved index, or return why it needs to be rebuilt."""
        snapshot = self.directory / INDEX_NAME
        if (self.directory / DIRTY_NAME).exists():
            return "interrupted"
        try:
            if not stat.S_ISREG(snapshot.lstat().st_mode):
                return "invalid"
            saved = snapshot.read_bytes()
        except FileNotFoundError:
            return "missing"
        self.db.deserialize(saved)
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (1, 2, 3, VERSION):
            return "invalid"
        if self.db.execute("SELECT excluded FROM config").fetchone() != (self.excluded,):
            return "destination"
        if self.db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            return "invalid"
        if version == VERSION:
            if self.db.execute("SELECT csv_only FROM config").fetchone() != (csv_only(),):
                return "invalid"
        elif csv_only():
            return "invalid"
        elif "source" not in {row[1] for row in self.db.execute("PRAGMA table_info(images)")}:
            # Keep older snapshots usable while a recount builds the new one.
            self.db.execute("ALTER TABLE images ADD COLUMN source TEXT DEFAULT ''")
        # Older tagging jobs could add preview cache files to a saved catalog.
        private_paths = (f"*/{WORKSPACE_METADATA_DIR}/*",)
        self.db.execute("DELETE FROM images WHERE '/' || path || '/' GLOB ?", private_paths)
        self.db.execute("DELETE FROM folders WHERE '/' || path || '/' GLOB ?", private_paths)
        return None

    def needs_format_scan(self):
        return self.db.execute("PRAGMA user_version").fetchone()[0] < VERSION

    def add_missing_root_images(self, workspace):
        if self.db.execute("PRAGMA user_version").fetchone() != (1,):
            return
        self.db.execute("PRAGMA user_version = 2")
        if self.db.execute("SELECT 1 FROM folders WHERE parent = '' LIMIT 1").fetchone() is None:
            return
        # Earlier scans started at the top-level subfolders when any were present.
        known = {name for name, _ in self.direct_images("")}
        root = Path(workspace.images)
        missing = [image for image in direct_image_files(root) if image.name not in known]
        if missing:
            rows, sorted_paths = read_metadata(workspace)
            sidecars = folder_sidecars(root)
            for image in missing:
                name = image.name
                tagged, modified, character, details, terms, source = image_metadata(image, rows.get(name), sidecars=sidecars)
                self.set_image(name, tagged, name in sorted_paths, modified, character, details, terms, source)
            self.save()

    def mark_dirty(self):
        marker = self.directory / DIRTY_NAME
        try:
            with marker.open("xb") as handle:
                os.fsync(handle.fileno())
            sync_directory(self.directory)
        except FileExistsError:
            if marker.is_symlink() or not marker.is_file():
                raise

    def save(self):
        self.db.commit()
        snapshot = self.db.serialize()
        with NamedTemporaryFile(dir=self.directory, prefix=".index-", delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(snapshot)
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                temporary.replace(self.directory / INDEX_NAME)
                sync_directory(self.directory)
                (self.directory / DIRTY_NAME).unlink(missing_ok=True)
            finally:
                temporary.unlink(missing_ok=True)

    def add_folder(self, name):
        parent = name.rpartition("/")[0] if name else None
        self.db.execute("INSERT OR IGNORE INTO folders VALUES (?, ?)", (name, parent))

    def set_image(self, name, tagged, sorted_, modified, character, details, terms, source=""):
        self.db.execute("DELETE FROM images WHERE path = ?", (name,))
        image = self.db.execute("INSERT INTO images(path, tagged, sorted, modified, character, details, source) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (name, tagged, sorted_, modified, character, details, source)).lastrowid
        for key, label in terms.items():
            if key not in self.term_ids:
                self.db.execute("INSERT OR IGNORE INTO terms(key, label) VALUES (?, ?)", (key, label))
                self.term_ids[key] = self.db.execute("SELECT id FROM terms WHERE key = ?", (key,)).fetchone()[0]
        self.db.executemany("INSERT INTO tags VALUES (?, ?)", ((image, self.term_ids[key]) for key in terms))

    def remove(self, name):
        self.db.execute("DELETE FROM images WHERE path = ?", (name,))

    def paths(self):
        return (row[0] for row in self.db.execute("SELECT path FROM images"))

    def has_folder(self, name):
        return self.db.execute("SELECT 1 FROM folders WHERE path = ?", (name,)).fetchone() is not None

    def children(self, name):
        children = [row[0] for row in self.db.execute("SELECT path FROM folders WHERE parent = ?", (name,))]
        return sorted(children, key=str.casefold) or [name]

    def totals(self, name):
        condition, params = folder_clause([name], "path")
        row = self.db.execute(f"SELECT COUNT(*), SUM(tagged), SUM(sorted) FROM images WHERE {condition}", params).fetchone()
        return tuple(value or 0 for value in row)

    def direct_images(self, directory):
        if not directory:
            return self.db.execute("SELECT path, tagged FROM images WHERE instr(path, '/') = 0")
        prefix = directory + "/"
        return self.db.execute("SELECT path, tagged FROM images WHERE path >= ? AND path < ? "
                               "AND instr(substr(path, ?), '/') = 0",
                               (prefix, directory + "0", len(prefix) + 1))

    def gallery(self, folders):
        condition, params = folder_clause(folders, "images.path")
        return [row[0] for row in self.db.execute(
            f"SELECT path FROM images WHERE tagged AND ({condition}) ORDER BY modified, path", params)]

    def search(self, folders, tags):
        keys = sorted({tag.strip().casefold() for tag in tags if tag.strip()})
        if not keys:
            return []
        condition, params = folder_clause(folders, "images.path")
        placeholders = ", ".join("?" for _ in keys)
        return [row[0] for row in self.db.execute(
            "SELECT images.path FROM terms JOIN tags ON tags.term = terms.id JOIN images ON images.id = tags.image "
            f"WHERE terms.key IN ({placeholders}) AND ({condition}) "
            "GROUP BY images.id HAVING COUNT(*) = ? ORDER BY images.path", [*keys, *params, len(keys)])]

    def vocabulary(self, folders):
        condition, params = folder_clause(folders, "images.path")
        return [row[0] for row in self.db.execute(
            "SELECT terms.label FROM terms JOIN tags ON tags.term = terms.id JOIN images ON images.id = tags.image "
            f"WHERE {condition} GROUP BY terms.id ORDER BY terms.key", params)]

    def details(self, name):
        row = self.db.execute("SELECT character, details, source FROM images WHERE path = ?", (name,)).fetchone()
        if row is not None:
            return {"character": row[0], "text": row[1], "source": row[2]}
        return None
