import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oubi_files import (JOURNAL, ImageChangedError, delete_source_image, delete_source_images,
                        image_revision, recover_files, recover_operations, sidecar_path)
from oubi_web import Workspace


class PreviewDeletionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.images = self.root / "images"
        self.images.mkdir()
        self.index = self.root / "tags.csv"
        self.sorted_list = self.root / "sorted.txt"
        self.image = self.images / "photo.jpg"
        self.image.write_bytes(b"image")
        self.tags = sidecar_path(self.image)
        self.tags.parent.mkdir()
        self.tags.write_text("moon", encoding="utf-8")

    def delete(self, relative="photo.jpg", revision=None):
        return delete_source_image(self.images, relative, revision or image_revision(self.image),
                                   index=self.index, sorted_list=self.sorted_list)

    def write_indexes(self, sibling):
        with self.index.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerows([["file", "general"], [str(self.image), "moon"], ["./photo.jpg", "older"],
                              [str(sibling), "rain, night"]])
        self.sorted_list.write_text(f"{self.image}\nphoto.jpg\n{sibling}\n", encoding="utf-8")

    def test_removes_only_exact_image_and_its_records(self):
        other = self.images / "photo.png"
        other.write_bytes(b"other")
        sidecar_path(other).write_text("rain", encoding="utf-8")
        self.write_indexes(other)
        with self.index.open("a", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow([" photo.jpg", "leading space"])
        with self.sorted_list.open("a", encoding="utf-8") as handle:
            handle.write(" photo.jpg\n")

        self.assertFalse(self.delete())
        self.assertFalse(self.image.exists())
        self.assertFalse(self.tags.exists())
        self.assertEqual(other.read_bytes(), b"other")
        self.assertEqual(sidecar_path(other).read_text(), "rain")
        with self.index.open(newline="", encoding="utf-8") as handle:
            self.assertEqual(list(csv.reader(handle)), [
                ["file", "general"], [str(other), "rain, night"], [" photo.jpg", "leading space"],
            ])
        self.assertEqual(self.sorted_list.read_text(), f"{other}\n photo.jpg\n")
        self.assertEqual(list(self.root.rglob(".oubi-*")), [])

    def test_rejects_modified_image_and_accepts_missing_sidecar(self):
        original = image_revision(self.image)
        self.image.write_bytes(b"replacement")
        with self.assertRaises(ImageChangedError):
            self.delete(revision=original)
        self.assertEqual(self.image.read_bytes(), b"replacement")
        self.assertTrue(self.tags.exists())
        self.tags.unlink()
        self.assertFalse(self.delete())
        with self.assertRaises(ImageChangedError):
            self.delete(revision=original)

    def test_rechecks_during_and_after_final_validation(self):
        def replace_source():
            other = self.images / "temp"
            other.write_bytes(b"new")
            other.replace(self.image)

        with self.assertRaises(ImageChangedError):
            delete_source_image(self.images, self.image.name, image_revision(self.image),
                                index=self.index, sorted_list=self.sorted_list, before_commit=replace_source)
        self.assertEqual(self.image.read_bytes(), b"new")
        self.assertEqual(self.tags.read_text(), "moon")
        rename = Path.rename

        def replace_while_staging(path, destination):
            if path == self.image:
                path.write_bytes(b"another")
            return rename(path, destination)

        with patch.object(Path, "rename", replace_while_staging), self.assertRaises(ImageChangedError):
            self.delete()
        self.assertEqual(self.image.read_bytes(), b"another")
        self.assertEqual(self.tags.read_text(), "moon")
        self.assertFalse((self.root / JOURNAL).exists())

    def test_rollback_conflict_preserves_both_files_and_names(self):
        rename = Path.rename

        def fail_sidecar(path, destination):
            if path == self.tags:
                self.image.write_bytes(b"new")
                raise PermissionError("test")
            return rename(path, destination)

        with patch.object(Path, "rename", fail_sidecar), self.assertRaises(OSError) as caught:
            self.delete()
        backup, = self.images.glob(".oubi-delete-*")
        self.assertEqual(backup.read_bytes(), b"image")
        self.assertEqual(self.image.read_bytes(), b"new")
        for path in (backup, self.image):
            self.assertIn(str(path), str(caught.exception))
        with self.assertRaises(OSError):
            recover_files(self.images, self.index, self.sorted_list)
        self.image.rename(self.images / "new.jpg")
        with patch("os.link", side_effect=OSError("no hard links")):
            self.assertTrue(recover_files(self.images, self.index, self.sorted_list))
        self.assertEqual(self.image.read_bytes(), b"image")
        self.assertFalse(recover_files(self.images, self.index, self.sorted_list))

    def test_interrupted_deletion_restores_images_tags_and_csv_on_restart(self):
        self.write_indexes(self.images / "other.jpg")
        original = self.index.read_bytes()
        rename = Path.rename

        def crash(path, destination):
            if path == self.sorted_list:
                raise SystemExit
            return rename(path, destination)

        with patch.object(Path, "rename", crash), self.assertRaises(SystemExit):
            self.delete()
        self.assertFalse(self.image.exists())
        self.assertTrue(recover_files(self.images, self.index, self.sorted_list))
        self.assertEqual(self.image.read_bytes(), b"image")
        self.assertEqual(self.tags.read_text(), "moon")
        self.assertEqual(self.index.read_bytes(), original)
        self.assertEqual(list(self.root.rglob(".oubi-*")), [])

    def test_interrupted_cleanup_does_not_restore_committed_deletions(self):
        self.write_indexes(self.images / "other.jpg")
        with patch("oubi_files._cleanup", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.delete()
        self.assertTrue(recover_files(self.images, self.index, self.sorted_list))
        self.assertFalse(self.image.exists())
        self.assertFalse(self.tags.exists())
        self.assertNotIn("photo.jpg", self.index.read_text())
        self.assertEqual(list(self.root.rglob(".oubi-*")), [])

    def test_interrupted_vault_deletion_recovers_at_new_mount(self):
        workspace = Workspace.encrypted(self.images)
        index = Path(workspace.csv)
        index.write_text("file,general\nphoto.jpg,moon\n")
        rename = Path.rename

        def crash(path, destination):
            if path == self.tags:
                raise SystemExit
            return rename(path, destination)

        with patch("oubi_files.VAULT_MOUNT", self.images), patch.object(Path, "rename", crash), self.assertRaises(SystemExit):
            delete_source_image(self.images, self.image.name, image_revision(self.image),
                                index=workspace.csv, sorted_list=workspace.sorted_list)
        other = self.root / "other-mount"
        self.images.rename(other)
        self.images.mkdir()
        self.image.write_bytes(b"other vault")
        self.assertTrue(recover_operations(Workspace.encrypted(other)))
        self.assertEqual((other / self.image.name).read_bytes(), b"image")
        self.assertEqual(self.image.read_bytes(), b"other vault")

    def test_move_archives_complete_csv_records_even_without_txt(self):
        self.tags.unlink()
        self.index.write_text("file,general,extra\nphoto.jpg,moon,manual\n", encoding="utf-8-sig")
        archive = self.index.parent / "moved-tags" / "batch"
        delete_source_images(self.images, [(self.image.name, image_revision(self.image))],
                             index=self.index, sorted_list=self.sorted_list, archive=archive)
        self.assertFalse(self.image.exists())
        self.assertEqual(self.index.read_text(), "file,general,extra\n")
        self.assertEqual((archive / "tags.csv").read_text(), "file,general,extra\nphoto.jpg,moon,manual\n")

    def test_invalid_csv_stops_before_removal(self):
        for value in ("other,general\nphoto.jpg,moon\n", "file,general\nphoto.jpg\n", "file,file\na,b\n"):
            self.index.write_text(value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.delete()
            self.assertEqual(self.image.read_bytes(), b"image")
            self.assertEqual(self.tags.read_text(), "moon")
            self.assertEqual(self.index.read_text(), value)

    def test_rejects_traversal_and_symbolic_links(self):
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"keep")
        (self.images / "alias.jpg").symlink_to(outside)
        for path in ("../outside.jpg", str(outside), "alias.jpg", "tags/photo.jpg.txt"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.delete(path, image_revision(outside))
        self.assertEqual(outside.read_bytes(), b"keep")
        self.assertTrue(self.image.exists())

    def test_restores_image_sidecar_and_index_if_an_index_replace_fails(self):
        other = self.images / "other.jpg"
        self.write_indexes(other)
        old_index = self.index.read_bytes()
        real_replace = Path.replace

        def replace(path, destination):
            if Path(destination) == self.sorted_list and path.name == "updated":
                raise PermissionError("fixture failure")
            return real_replace(path, destination)

        with patch.object(Path, "replace", replace):
            with self.assertRaises(PermissionError):
                self.delete()
        self.assertEqual(self.image.read_bytes(), b"image")
        self.assertEqual(self.tags.read_text(), "moon")
        self.assertEqual(self.index.read_bytes(), old_index)
        self.assertIn("photo.jpg", self.sorted_list.read_text())
        self.assertEqual(list(self.root.rglob(".oubi-*")), [])
