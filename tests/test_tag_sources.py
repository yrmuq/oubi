import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from oubi_files import sidecar_path
from oubi_web import App, Workspace, images_with_tags, read_info


class TagSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = Workspace.encrypted(self.root)
        self.image = self.root / "example.jpg"
        self.image.touch()
        self.sidecar = sidecar_path(self.image)
        self.sidecar.parent.mkdir()
        self.sidecar.write_text("manual")
        self.table = Path(self.workspace.csv)
        self.table.write_text("file,general\nexample.jpg,current\n", encoding="utf-8-sig")

    def scan(self):
        app = App(self.workspace)
        self.addCleanup(app.close_catalog)
        app._count_folders(threading.Event(), "scan")
        return app.catalog

    def check_details(self, catalog, text, source):
        for info in (read_info(self.image.name, root=self.root, csv=self.table), catalog.details(self.image.name)):
            self.assertEqual(info["text"], text)
            self.assertEqual(info["source"], source)

    @patch.dict(os.environ, {"OUBI_NO_TXT": "1"})
    def test_table_only_keeps_manual_text_but_prefers_fresh_recognition(self):
        catalog = self.scan()
        self.check_details(catalog, "current", "csv")
        self.assertEqual(catalog.vocabulary([""]), ["current"])
        self.assertEqual(images_with_tags(["manual"], self.table, self.root), [])
        self.assertEqual(self.sidecar.read_text(), "manual")
        with patch.dict(os.environ, {"OUBI_NO_TXT": "0"}):
            self.assertIsNone(App(self.workspace).catalog)
            self.check_details(self.scan(), "manual", "txt")

    @patch.dict(os.environ, {"OUBI_NO_TXT": "1"})
    def test_sidecar_is_still_visible_if_table_lacks_an_entry(self):
        self.table.unlink()
        self.check_details(self.scan(), "manual", "txt")

    @patch.dict(os.environ, {"OUBI_NO_TXT": "0"})
    def test_empty_sidecar_does_not_hide_table(self):
        self.sidecar.write_text("")
        self.check_details(self.scan(), "current", "csv")
