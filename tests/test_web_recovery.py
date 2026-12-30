import os
import sys
import threading
import unittest
from datetime import datetime, timedelta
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

    @patch.dict(os.environ, {"OUBI_BATCH_SIZE": "1", "OUBI_NO_TXT": "0", "OUBI_FORCE": "0"})
    def test_scheduled_tagging_survives_restart_and_runs_once_per_slot(self):
        app = web.App()
        app.model_state, app.model_revision = "ready", "a" * 40
        image = self.images / "photo.png"
        Image.new("RGB", (20, 20)).save(image)
        old = self.images / "manual.png"
        Image.new("RGB", (20, 20)).save(old)
        web.sidecar_path(old).parent.mkdir()
        web.sidecar_path(old).write_text("manual")
        command = web.tag_command

        def fixture(*args, **kwargs):
            python, script, *options = command(*args, **kwargs)
            # Run the real CLI in its child process, substituting only the model.
            tag = """
import os, sys, tag_folder
def load(model, device, architecture):
    assert device == "cpu" and os.environ["OUBI_MODEL_REVISION"] == "a" * 40
    return lambda image: {"results": {"general": {"fresh": 1.0}}}
tag_folder.load_tagger = load
raise SystemExit(tag_folder.main())
"""
            return [python, "-c", tag, *options]

        def scheduler():
            return web.Schedules(self.root / "schedules.json", web.write_json_file,
                                 lambda rule: web.reserve_schedule(app, rule),
                                 lambda *args: web.execute_schedule(app, *args),
                                 lambda rule: web.release_schedule(app, rule), self.fail)

        now = datetime.now().astimezone() + timedelta(minutes=1)
        with patch("oubi_web.normal_workspace", return_value=self.workspace), patch("oubi_web.tag_command", fixture):
            app.job_running = True
            queue = scheduler()
            queue.add("* * * * *", "images", "", "tag", "")
            queue.queue_due(now)
            queue.close()
            self.assertTrue(queue.public()[0]["pending"])
            app.job_running = False
            resumed = scheduler()
            try:
                resumed.queue_due(now)
                if worker := resumed.worker:
                    worker.join(timeout=15)
                self.assertEqual(resumed.public()[0]["result"], 337)
                resumed.queue_due(now)
                self.assertIsNone(resumed.worker)
            finally:
                resumed.close()
        self.assertEqual(app.schedule_generation, 1)
        self.assertEqual(web.sidecar_path(image).read_text(), "fresh")
        self.assertEqual(web.sidecar_path(old).read_text(), "manual")
        self.assertIn("fresh", Path(self.workspace.csv).read_text())

    def test_vault_closes_while_queued_removal_waits_for_recovery(self):
        workspace = web.Workspace.encrypted(self.images)
        vault = web.Vault(self.root, self.images)
        app = web.App(workspace, index_guard=vault.lock)
        image = self.images / "photo.jpg"
        image.touch()
        (Path(workspace.data) / web.JOURNAL).touch()
        entered = threading.Event()
        remove = app._remove_images

        def waiting(*args):
            entered.set()
            return remove(*args)

        with vault.lock, patch.object(app, "_remove_images", side_effect=waiting):
            app.queue_image_deletion(image.name, web.image_revision(image), "en")
            self.assertTrue(entered.wait(2))
            with app.review_ready:
                app.review_paused = True
                app.review_ready.notify_all()
                self.assertTrue(app.review_ready.wait_for(lambda: app.review_worker is None, timeout=2))
            self.assertEqual(app.pause_duplicate_reviews()[0]["state"], "waiting")
        self.assertTrue(image.exists())

    def test_failed_queue_resume_relocks_vault_and_preserves_pending_work(self):
        vault = web.Vault(self.root, self.images)
        vault.review_identity = b"vault"
        vault.review_backlogs[b"vault"] = [{"state": "waiting"}]
        handler = web.Handler.__new__(web.Handler)
        handler.app = web.App()
        handler.app.vault = vault
        handler.headers = Mock()
        handler.headers.get_content_type.return_value = "application/json"
        handler._language = Mock(return_value="en")
        handler._send = Mock()
        with (patch.object(vault, "unlock"), patch.object(web.App, "_ensure_count"),
              patch("threading.Thread.start", side_effect=RuntimeError("busy"))):
            handler._vault_action("/api/vault/unlock", {})
        self.assertEqual(handler._send.call_args.args[1]["code"], 315)
        self.assertIsNone(vault.app)
        self.assertEqual(vault.review_backlogs[b"vault"][0]["state"], "waiting")
