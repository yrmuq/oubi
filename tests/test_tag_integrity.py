import csv
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import oubi_files as files
import oubi_web as web
import sort_images
import tag_folder as tagger


class TagIntegrityTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.csv = self.root / "tags.csv"
        self.image = self.add_image("1.png")
        self.model = Mock(return_value={"results": {"general": {"test": 1.0}}})
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

    def add_image(self, name):
        image = self.source / name
        image.parent.mkdir(exist_ok=True)
        Image.new("RGB", (4, 4)).save(image)
        return image

    def run_tag(self, *args):
        command = ["tag", str(self.source), "--csv", str(self.csv), *args]
        with patch.object(sys, "argv", command), patch.object(tagger, "load_tagger", return_value=self.model), \
                redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            return tagger.main()

    def read_rows(self):
        with self.csv.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def fail_csv_write(self):
        def write(path):
            if path == self.csv:
                raise OSError("full")
            return files.atomic_text(path)
        self.csv.write_text("file,general\n")
        with patch.object(tagger, "atomic_text", side_effect=write), self.assertRaises(OSError):
            self.run_tag()
        self.assertTrue(tagger.journal_path(self.csv).exists())
        self.assertTrue(files.sidecar_path(self.image).is_file())
        self.assertEqual(self.read_rows(), [])

    def test_interruption_restores_only_the_pending_row(self):
        self.fail_csv_write()
        old = self.add_image("manual.png")
        files.sidecar_path(old).write_text("manual")
        self.assertEqual(self.run_tag(), 0)
        self.model.assert_called_once()
        self.assertEqual([row["file"] for row in self.read_rows()], [str(self.image)])
        self.assertEqual(files.sidecar_path(old).read_text(), "manual")
        self.assertFalse(tagger.journal_path(self.csv).exists())

    def test_recovery_before_other_jobs_keeps_manual_edits(self):
        self.fail_csv_write()
        files.sidecar_path(self.image).write_text("edited")
        workspace = SimpleNamespace(csv=self.csv, images=self.source, excluded=None)
        with redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            self.assertTrue(tagger.recover_tags(workspace))
        self.assertFalse(tagger.recover_tags(workspace))
        self.assertEqual(files.sidecar_path(self.image).read_text(), "edited")
        self.assertEqual(self.read_rows(), [])

    def test_remount_uses_saved_vault_prefix_and_matches_image_content(self):
        old_prefix = self.root / "previous-mount"
        with patch.object(files, "VAULT_MOUNT", self.source), patch.object(tagger, "VAULT_MOUNT", self.source), \
                patch.object(files, "VAULT_METADATA_ROOT", old_prefix):
            self.fail_csv_write()
            replacement = self.image.with_suffix(".tmp")
            replacement.write_bytes(self.image.read_bytes())
            replacement.replace(self.image)
            self.assertEqual(self.run_tag("--no-txt"), 0)
            self.assertEqual(self.read_rows()[0]["file"], str(old_prefix / "1.png"))
            self.model.assert_called_once()

    def test_move_archives_csv_even_without_sidecars(self):
        self.assertEqual(self.run_tag("--no-txt"), 0)
        expected = self.read_rows()
        command = ["sort", "--csv", str(self.csv), "--source-root", str(self.source),
                   "--out", str(self.root / "out"), "--move", "--copy-txt"]
        with patch.object(sys, "argv", command), redirect_stdout(self.stdout):
            sort_images.main()
        self.assertEqual(self.read_rows(), [])
        archived, = (self.root / "moved-tags").glob("*/tags.csv")
        with archived.open(encoding="utf-8") as stream:
            self.assertEqual(list(csv.DictReader(stream)), expected)
        self.assertFalse(any((self.root / "out").rglob("*.csv")))

    def test_edited_image_cannot_receive_old_tags(self):
        def replace(_image):
            Image.new("RGB", (5, 5)).save(self.image)
            return self.model.return_value
        self.model.side_effect = replace
        self.assertEqual(self.run_tag(), 1)
        self.assertFalse(files.sidecar_path(self.image).exists())
        self.assertEqual(self.read_rows(), [])
        self.model.side_effect = None
        self.assertEqual(self.run_tag(), 0)
        self.assertEqual(len(self.read_rows()), 1)

    def test_directory_error_does_not_skip_other_images_or_claim_success(self):
        bad = self.add_image("unavailable/2.png")
        scan = os.scandir

        def partial(path):
            if Path(path) == bad.parent:
                raise PermissionError("offline")
            return scan(path)
        with patch.object(os, "scandir", side_effect=partial):
            self.assertEqual(self.run_tag(), 1)
        self.assertIn("[442]", self.stderr.getvalue())
        self.assertEqual([row["file"] for row in self.read_rows()], [str(self.image)])

    def test_relative_paths_do_not_trigger_duplicate_csv_records(self):
        self.csv.write_text("file,general\n1.png,old\n", encoding="utf-8-sig")
        self.assertEqual(self.run_tag("--no-txt"), 0)
        self.model.assert_not_called()
        self.assertEqual(self.run_tag("--no-txt", "--force"), 0)
        self.assertEqual([row["general"] for row in self.read_rows()], ["test"])
        self.assertEqual(self.read_rows()[0]["file"], "1.png")
        self.assertFalse(files.sidecar_path(self.image).exists())

    def test_preview_tags_are_on_disk_before_notification(self):
        self.add_image("2.png")
        self.add_image("3.png")
        seen = []

        def observe(line, **kwargs):
            if line.startswith(web.TAG_PREVIEW_EVENT):
                path = json.loads(line.removeprefix(web.TAG_PREVIEW_EVENT))
                self.assertIn(path, [row["file"] for row in self.read_rows()])
                seen.append(path)

        with patch.dict(os.environ, {"OUBI_WEB_TAG_PREVIEW": "1"}), patch("tag_folder.print", side_effect=observe):
            self.assertEqual(self.run_tag("--no-txt"), 0)
        self.assertEqual(seen[-1], str(self.source / "3.png"))

    def test_failed_sort_preserves_source_csv_and_handwritten_text(self):
        second, third = self.add_image("2.png"), self.add_image("3.png")
        self.csv.write_text(f"file,character\n{self.image},a\n{second},a\n{third},b\n", encoding="utf-8-sig")
        before = self.csv.read_bytes()
        sidecar = files.sidecar_path(third)
        sidecar.parent.mkdir()
        sidecar.write_text("edited")
        command = ["sort", "--csv", str(self.csv), "--source-root", str(self.source), "--out", str(self.root / "out")]
        with patch.object(sys, "argv", command), patch.object(sort_images, "copy_new", side_effect=OSError), \
                redirect_stdout(self.stdout), self.assertRaises(OSError):
            sort_images.main()
        self.assertEqual(sidecar.read_text(), "edited")
        self.assertEqual(self.csv.read_bytes(), before)


class ModelIntegrityTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.dict(os.environ, {"HF_HOME": str(self.root)}))
        self.files = [("config.json", 10), ("model.safetensors", 20)]
        self.revision = "a" * 40
        self.snapshot = self.enterContext(patch.object(tagger, "list_model_files",
                                                       return_value=(self.revision, self.files)))
        self.lookup = self.enterContext(patch.object(tagger, "cached_file",
                                                    side_effect=lambda *args: str(self.root / args[1])))
        self.hub = Mock()
        self.enterContext(patch.dict(sys.modules, {"huggingface_hub": self.hub}))

    def fetch(self, **kwargs):
        return tagger.download_model("example/model", emit=Mock(), **kwargs)

    def test_broken_download_falls_back_to_complete_revision_and_job_does_not_refresh(self):
        for name, size in self.files:
            (self.root / name).write_bytes(b"x" * size)
        self.assertEqual(self.fetch(), self.revision)
        self.snapshot.return_value = ("b" * 40, self.files + [("new", 10)])
        self.hub.hf_hub_download.side_effect = ConnectionError
        self.assertEqual(self.fetch(), self.revision)
        self.snapshot.reset_mock()
        self.assertEqual(self.fetch(pinned=self.revision), self.revision)
        self.snapshot.assert_not_called()
        (self.root / "model.safetensors").write_bytes(b"short")
        with self.assertRaises(ValueError):
            self.fetch(pinned=self.revision)
        with self.assertRaises(ConnectionError):
            self.fetch()

    def test_short_cache_file_is_repaired_or_rejected_online(self):
        config = self.root / "config.json"
        config.write_bytes(b"x")
        self.hub.hf_hub_download.return_value = str(config)
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertTrue(self.hub.hf_hub_download.call_args.kwargs["force_download"])

    def test_local_model_requires_config_and_weights_including_shards(self):
        with self.assertRaises(ValueError):
            tagger.validate_local_model(self.root)
        (self.root / "config.json").write_text('{"model_type":"test"}')
        (self.root / "one.safetensors").write_text("x")
        (self.root / "model.safetensors.index.json").write_text('{"weight_map":{"a":"two.safetensors"}}')
        with self.assertRaises(ValueError):
            tagger.validate_local_model(self.root)
        (self.root / "two.safetensors").write_text("y")
        tagger.validate_local_model(self.root)
