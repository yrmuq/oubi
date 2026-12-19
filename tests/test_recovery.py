import csv
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import oubi_web as web
import sort_images
import tag_folder
from oubi_duplicates import DuplicateError, duplicate_file
from oubi_files import atomic_text, image_revision, sidecar_path


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "output"
        self.src = self.root / "input"
        self.src.mkdir()
        self.csv = self.root / "tags.csv"
        self.log = self.root / "sorted.txt"

    def sort(self, *flags):
        argv = ["sort", "--source-root", str(self.src), "--out", str(self.out),
                "--csv", str(self.csv), "--sorted-list", str(self.log), *flags]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()):
            sort_images.main()

    def tag(self, *flags):
        argv = ["tag", str(self.src), "--csv", str(self.csv), *flags]
        def infer(image):
            return {"results": {"general": {"test": 1.0}}}
        with patch.object(sys, "argv", argv), patch.object(tag_folder, "load_tagger", return_value=infer), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return tag_folder.main()

    def test_move_disambiguates_series_and_protects_existing_pages(self):
        with self.csv.open("w") as stream:
            write = csv.writer(stream).writerow
            write(["file", "rating"])
            for folder in ("A", "B"):
                (self.src / folder).mkdir()
                for page in ("1", "2"):
                    path = self.src / folder / f"story{page}.jpg"
                    path.write_text(folder + page)
                    write([path, "rating:e" if page == "2" else "rating:g"])
        old = self.out / "unknown/nsfw/group/story/1.jpg"
        old.parent.mkdir(parents=True)
        old.write_text("original")
        self.sort("--move")
        self.assertEqual(old.read_text(), "original")
        self.assertEqual(sorted(p.read_text() for p in self.out.rglob("*.jpg")), ["A1", "A2", "B1", "B2", "original"])
        self.assertFalse(list(self.src.rglob("*.jpg")))
        self.assertFalse(list(self.out.rglob("sfw")))
        self.assertEqual(self.csv.read_text().splitlines(), ["file,rating"])

    def test_move_copy_failure_keeps_original_and_metadata(self):
        path = self.src / "one.jpg"
        path.write_text("original")
        txt = sidecar_path(path)
        txt.parent.mkdir()
        txt.write_text("test")
        self.csv.write_text(f"file,general\n{path},test\n")
        original = sort_images.copy_new
        def fail_txt(source, target):
            if source == txt:
                raise OSError("full")
            original(source, target)
        with patch.object(sort_images, "copy_new", side_effect=fail_txt), self.assertRaises(OSError):
            self.sort("--move")
        self.assertEqual(path.read_text(), "original")
        self.assertEqual(txt.read_text(), "test")
        self.assertIn(str(path), self.csv.read_text())
        self.assertFalse(self.log.exists())

    def test_tag_resume_with_only_sidecars_does_not_load_model(self):
        workspace = web.Workspace.encrypted(self.src)
        album = self.src / "2025-Q3"
        album.mkdir()
        image = album / "old.jpg"
        image.touch()
        txt = sidecar_path(image)
        txt.parent.mkdir()
        txt.write_text("manual")
        with patch.dict(os.environ, {"OUBI_FORCE": "0", "OUBI_NO_TXT": "0"}):
            command = web.tag_command([str(album)], workspace=workspace)
        with patch.object(sys, "argv", command[1:]), patch.object(tag_folder, "load_tagger") as load, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(tag_folder.main(), 0)
            load.assert_not_called()
        self.assertEqual(txt.read_text(), "manual")

    def test_tag_mixed_folder_skips_old_txt_despite_different_csv_path(self):
        old = self.src / "photo.jpg"
        old.touch()
        txt = sidecar_path(old)
        txt.parent.mkdir()
        txt.write_text("manual")
        self.csv.write_text("file,general\nphoto.jpg,original\n")
        new = self.src / "photo.png"
        Image.new("RGB", (4, 4)).save(new)
        self.assertEqual(self.tag(), 0)
        self.assertEqual(txt.read_text(), "manual")
        self.assertEqual(sidecar_path(new).read_text(), "test")
        with self.csv.open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([(r["file"], r["general"]) for r in rows],
                         [("photo.jpg", "original"), (str(new), "test")])

    def test_tag_force_and_csv_only_resume(self):
        path = self.src / "main.png"
        Image.new("RGB", (4, 4)).save(path)
        self.assertEqual(self.tag(), 0)
        sidecar_path(path).write_text("manual")
        self.assertEqual(self.tag("--force"), 0)
        self.assertEqual(sidecar_path(path).read_text(), "test")
        self.assertEqual(len(self.csv.read_text().splitlines()), 2)
        self.csv.unlink()
        sidecar_path(path).write_text("manual")
        self.assertEqual(self.tag(), 0)
        self.assertEqual(sidecar_path(path).read_text(), "manual")
        self.assertEqual(web.images_with_tag("manual", self.csv, self.src), ["main.png"])
        sidecar_path(path).unlink()
        self.assertEqual(self.tag("--no-txt"), 0)
        self.assertFalse(sidecar_path(path).exists())
        self.assertIn(str(path), self.csv.read_text())
        with patch.object(tag_folder, "tag_images", side_effect=AssertionError("already tagged")):
            self.assertEqual(self.tag("--no-txt"), 0)
        self.assertEqual(web.read_info(path.name, root=self.src, csv=self.csv)["text"], "test")

    def test_bad_image_returns_failure(self):
        (self.src / "bad.jpg").write_bytes(b"bad")
        self.assertEqual(self.tag(), 1)

    def test_vault_replacement_same_size_and_timestamp(self):
        workspace = web.Workspace.encrypted(self.src)
        app = web.App(workspace)
        path = self.src / "item.jpg"
        path.write_bytes(b"first")
        info = path.stat()
        live, saved = app._source_image_revision(path.name)
        _, duplicate, _, _ = duplicate_file(workspace, path.name)
        path.write_bytes(b"other")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertNotEqual(duplicate_file(workspace, path.name)[1], duplicate)
        with self.assertRaises(DuplicateError):
            app._delete_queued_image(dict(files=[path.name], revision=live, saved=saved,
                                          remounted=True, language="en"))
        self.assertEqual(path.read_bytes(), b"other")

    def test_preview_rejects_stale_revision(self):
        app = web.App(web.Workspace.encrypted(self.src))
        handler = web.Handler.__new__(web.Handler)
        handler._language = lambda: "en"
        path = self.src / "name.jpg"
        path.write_bytes(b"old")
        query = {"path": [path.name]}
        _, data = handler._file_response("/api/revision", query, app)
        self.assertEqual(data["revision"], image_revision(path))
        path.write_bytes(b"replacement")
        query["revision"] = [data["revision"]]
        self.assertEqual(handler._file_response("/api/file", query, app)[0], 409)

    def test_atomic_index_preserves_original_on_failure(self):
        self.csv.write_text("original")
        with self.assertRaises(OSError), atomic_text(self.csv) as stream:
            stream.write("partial")
            raise OSError("disk full")
        self.assertEqual(self.csv.read_text(), "original")

    def test_spaces_hidden_folders_and_mixed_tags(self):
        self.csv.write_text("file,general\n")
        for name in (" X", "X", ".hidden"):
            (self.src / name).mkdir()
            (self.src / name / "one.jpg").touch()
        self.assertEqual(web.absolute_folders([" X"], self.src)[0], [str(self.src / " X")])
        self.assertEqual(tag_folder.find_pending_images([self.src], None, False)[0], 2)
        txt = sidecar_path(self.src / " X/one.jpg")
        txt.parent.mkdir()
        for value in ("first", "second"):
            txt.write_text(value)
            self.assertEqual(web.tags_in_folders([""], self.csv, self.src), [value])

    def test_template_does_not_replace_data(self):
        page = web.page_bytes([{"name": "__OUBI_GENRES__"}], genres=["portrait"])
        self.assertIn(b'"name": "__OUBI_GENRES__"', page)
        self.assertIn(b'let genres = ["portrait"];', page)
