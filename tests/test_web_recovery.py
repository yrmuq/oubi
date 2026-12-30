import os
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

import oubi_web as web
from oubi_duplicates import DuplicateError, DuplicateStore, scan_duplicates
from oubi_thumbnails import VaultThumbnails


class WebRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        self.workspace = web.Workspace(str(self.images), str(self.root), str(self.root / "tags.csv"),
                                       str(self.root / "sorted.txt"), str(self.root / "genders.csv"))

    def test_normal_count_includes_root_and_prunes_only_orphans(self):
        (self.images / "child").mkdir()
        for name in ("root.png", "child/inside.png"):
            (self.images / name).touch()
        previews = VaultThumbnails(self.root)
        for name in ("root.png", "missing.png"):
            previews.write(name, "r", b"preview")
        app = web.App()
        with patch("oubi_web.normal_workspace", return_value=self.workspace):
            app._count_folders(threading.Event(), "1")
        self.assertEqual(app.folder_cache[""]["total"], 2)
        self.assertEqual(app.folder_cache["child"]["total"], 1)
        self.assertEqual(app.scan_progress["total"], 2)
        self.assertIsNone(previews.read("missing.png", "r"))
        self.assertEqual(previews.read("root.png", "r"), b"preview")

    def test_unreadable_selection_does_not_replace_duplicate_queue(self):
        store = DuplicateStore(self.workspace)
        self.addCleanup(store.db.close)

        def search(folder):
            return scan_duplicates(store, self.workspace, [folder], lambda: False, Mock(), Mock())

        for name in ("a.png", "b.png"):
            Image.new("RGB", (20, 20)).save(self.images / name)
        self.assertEqual(search(self.images), 1)
        before = store.page(0)
        broken = self.images / "broken"
        broken.mkdir()
        (broken / "failed.png").write_bytes(b"invalid")
        for folder in (broken, self.images):
            with self.assertRaises(DuplicateError) as caught:
                search(folder)
            self.assertEqual(caught.exception.code, 435)
            self.assertEqual(store.page(0), before)

    def test_damaged_preferences_fall_back_without_overwriting(self):
        path = self.root / "language"
        path.write_bytes(b"\xff")
        with patch("oubi_web.LANG_PATH", path):
            self.assertEqual(web.read_lang(header="ru"), "ru")
            self.assertTrue(web.App().step)
        self.assertEqual(web.read_theme(path), "auto")
        self.assertEqual(web.read_layout(path), {})
        self.assertEqual(path.read_bytes(), b"\xff")

    @patch.dict(os.environ, {"OUBI_MODEL": "", "OUBI_BATCH_SIZE": ""})
    def test_blank_settings_and_model_pin_survive_job_launch(self):
        self.assertIsNone(web.preflight("tag", workspace=self.workspace))
        command = web.tag_command([self.images], workspace=self.workspace)
        self.assertEqual(command[command.index("--batch-size") + 1], "1")
        self.assertEqual(command[command.index("--model") + 1], web.DEFAULT_MODEL)
        app = web.App()
        with patch("tag_folder.download_model", return_value="a" * 40):
            app.download()
        self.assertEqual(app.model_state, "ready")
        check = "import os; assert os.environ['OUBI_MODEL_REVISION'] == 'a' * 40"
        with patch("oubi_web.normal_workspace", return_value=self.workspace):
            app._run("tag", [self.images], "en", [sys.executable, "-c", check])
        self.assertEqual(app.job_result, 0)
        with patch.dict(os.environ, {"OUBI_MODEL": str(self.images)}):
            app.download()
        self.assertEqual(app.model_state, "error")

    def test_recovered_vault_must_rebuild_a_saved_catalog(self):
        workspace = web.Workspace.encrypted(self.images)
        app = web.App(workspace)
        app._count_folders(threading.Event(), "1")
        self.assertIsNotNone(app.catalog)
        app.close_catalog()
        with patch("oubi_web.recover_tags", return_value=True):
            self.assertIsNone(web.App(workspace).catalog)
        self.assertIsNone(web.App(workspace).catalog)

    def test_channel_names_and_version(self):
        for dev, name in [(True, "oubi dev"), (False, "oubi")]:
            with patch("oubi_web.DEV", dev):
                page = web.page_bytes([]).decode()
                self.assertIn(f"<title>{name}</title>", page)
                self.assertIn(f'title="{web.VERSION}"', page)
