import json
import os
import sys
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oubi_files import sidecar_path
from oubi_web import (
    App,
    Handler,
    TAG_SCAN_EVENT,
    absolute_folders,
    first_character,
    flag_on,
    folder_names,
    mark,
    merge_favorites,
    parse_progress,
    preflight,
    reject_reason,
    resolve_under,
    sort_command,
    summarize_images,
    tag_command,
    read_theme,
    write_theme,
    read_genres,
    write_genres,
    read_layout,
    write_layout,
    images_with_tag,
    images_with_tags,
    recent_tagged,
    tags_in_folders,
    detect_lang,
    read_lang,
    read_language_choice,
    page_bytes,
    write_lang,
    load_catalogs,
    text,
    placeholder_fields,
)
from sort_images import under_roots


class WebTests(unittest.TestCase):
    def test_identify_scan_progress_keeps_phase_time_and_stays_out_of_history(self):
        app = App()
        with patch("oubi_web.time.monotonic", side_effect=[2, 7, 8, 10]):
            app.note(TAG_SCAN_EVENT + '["discover", 0, null]', echo=False)
            app.note(TAG_SCAN_EVENT + '["discover", 120, null]', echo=False)
            self.assertEqual(app.status()["tag_scan"],
                             {"stage": "discover", "done": 120, "total": None, "elapsed": 5})
            app.note(TAG_SCAN_EVENT + '["checking", 18, 120]', echo=False)
            self.assertEqual(app.status()["tag_scan"],
                             {"stage": "checking", "done": 18, "total": 120, "elapsed": 2})
        app.note(TAG_SCAN_EVENT + '[null, 0, null]', echo=False)
        self.assertNotIn("tag_scan", app.status())
        self.assertEqual(app.status()["log"], [])

    def test_parse_download_tag_and_sort(self):
        self.assertEqual(parse_progress("Скачивание: 25% (1.0 КБ из 4.0 КБ), сейчас 1.0 КБ/с")["percent"], 25)
        self.assertEqual(parse_progress("Разметка: 10% (2 из 20), 0.20 карт./с, осталось ~1.0 ч")["kind"], "tag")
        self.assertEqual(parse_progress("Раскладка: 25 из 100")["percent"], 25)
        self.assertEqual(parse_progress("Download: 25% (1.0 KB of 4.0 KB), now 1.0 KB/s")["percent"], 25)
        self.assertEqual(parse_progress("Tagging: 10% (2 of 20), 0.20 img/s, about 1.0 h left")["kind"], "tag")
        self.assertEqual(parse_progress("Sorting: 25 of 100")["percent"], 25)
        self.assertEqual(parse_progress("Now: tagging a.jpg (1 of 2).")["step"], "Now: tagging a.jpg (1 of 2).")
        self.assertEqual(parse_progress("Сейчас: размечаю a.jpg.")["step"], "Сейчас: размечаю a.jpg.")

    def test_file_missing_and_read_failure_have_distinct_codes(self):
        handler = Handler.__new__(Handler)
        with TemporaryDirectory() as directory:
            workspace = SimpleNamespace(images=directory, output=directory, excluded=None)
            app = SimpleNamespace(paths=workspace)
            query = {"path": ["image.jpg"]}
            with patch.object(handler, "_language", return_value="ru"):
                status, payload = handler._file_response("/api/file", query, app)
                self.assertEqual(status, 404)
                self.assertTrue(payload["error"].startswith("[87] "))
                (Path(directory) / "image.jpg").touch()
                with patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")):
                    status, payload = handler._file_response("/api/file", query, app)
                self.assertEqual(status, 500)
                self.assertEqual(payload["error"], "[411] Не удалось прочитать файл изображения: Permission denied")

    def test_tag_waits_for_the_model_and_a_free_job(self):
        self.assertIsNone(reject_reason("ready", False, "tag"))
        self.assertIsNotNone(reject_reason("downloading", False, "tag"))
        self.assertIsNone(reject_reason("downloading", False, "sort"))
        self.assertIsNotNone(reject_reason("ready", True, "plan"))

    def test_commands_follow_the_switches(self):
        previous = os.environ.copy()
        os.environ["OUBI_BATCH_SIZE"] = "1"
        os.environ["OUBI_NO_TXT"] = "0"
        os.environ["OUBI_FORCE"] = "1"
        os.environ["OUBI_MOVE"] = "0"
        os.environ["OUBI_NSFW_FROM"] = "e"
        os.environ["OUBI_COPY_TXT"] = "0"
        try:
            self.assertIn("/images/one", tag_command(["/images/one"]))
            self.assertIn("--force", tag_command(["/images/one"]))
            self.assertNotIn("--no-txt", tag_command(["/images/one"]))
            planned = sort_command(plan=True, folders=["/images/one"])
            self.assertIn("--dry-run", planned)
            self.assertIn("--only", planned)
            self.assertNotIn("--sorted-list", planned)
            self.assertIn("--sorted-list", sort_command(plan=False, folders=["/images/one"]))
            self.assertIn("e", planned)
            self.assertNotIn("--move", planned)
            self.assertTrue(flag_on("yes"))
            self.assertFalse(flag_on("0"))
        finally:
            os.environ.clear()
            os.environ.update(previous)

    def test_preflight_requires_the_mounts(self):
        with TemporaryDirectory() as tmp:
            missing = SimpleNamespace(images=Path(tmp) / "images", output=Path(tmp) / "output", excluded=None)
            self.assertIn("/images", preflight("tag", workspace=missing))
            self.assertIn("/output", preflight("sort", workspace=missing))

    def test_folder_marks_and_roots(self):
        self.assertEqual(mark(0, 4), "none")
        self.assertEqual(mark(1, 4), "part")
        self.assertEqual(mark(4, 4), "done")
        self.assertEqual(first_character("hatsune_miku, other"), "hatsune_miku")
        self.assertEqual(first_character(""), "")
        self.assertTrue(under_roots("/images/a/x.jpg", ["/images/a"]))
        self.assertFalse(under_roots("/images/ab/x.jpg", ["/images/a"]))
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = base / "pack"
            folder.mkdir()
            image = folder / "a.jpg"
            image.write_bytes(b"jpg")
            sidecar_path(image).parent.mkdir()
            sidecar_path(image).write_text("1girl", encoding="utf-8")
            self.assertEqual(resolve_under(base, "pack"), folder.resolve())
            with self.assertRaises(ValueError):
                resolve_under(base, "../outside")
            info = summarize_images("pack", [image], set(), set())
            self.assertEqual(info["scan"], "done")
            self.assertEqual(info["sort"], "none")
            bare = folder / "b.jpg"
            bare.write_bytes(b"jpg")
            info = summarize_images("pack", [bare], {"pack/b.jpg"}, set(), base)
            self.assertEqual(info["scan"], "done")
            info = summarize_images("pack", [image], set(), {str(image.resolve())})
            self.assertEqual(info["sort"], "done")
            paths, error = absolute_folders(["pack"], base)
            self.assertIsNone(error)
            self.assertEqual(paths, [str(folder.resolve())])
            self.assertEqual(absolute_folders([], base, language="ru")[1], "[85] Нужно выбрать папки.")
            (base / "b.jpg").write_bytes(b"jpg")
            self.assertEqual(folder_names(base / "empty" if False else base), ["pack"])
            only = base / "loose"
            only.mkdir()
            (only / "c.jpg").write_bytes(b"jpg")
            self.assertEqual(folder_names(only), [""])

    def test_folder_method_stays_callable(self):
        self.assertTrue(callable(App().folders))

    def test_theme_is_kept_on_disk(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "theme"
            self.assertEqual(read_theme(path), "auto")
            self.assertTrue(write_theme("dark", path))
            self.assertEqual(read_theme(path), "dark")
            self.assertFalse(write_theme("blue", path))
            self.assertEqual(read_theme(path), "dark")

    def test_page_genres_override_compose(self):
        import tempfile
        previous = os.environ.get("OUBI_GENRE_1")
        os.environ["OUBI_GENRE_1"] = "portrait"
        os.environ["OUBI_GENRE_2"] = ""
        os.environ["OUBI_GENRE_3"] = ""
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "genres.txt"
                self.assertEqual(read_genres(path)[0], "portrait")
                self.assertTrue(write_genres(["comic", "scenery", ""], path))
                self.assertEqual(read_genres(path), ["comic", "scenery"])
                self.assertTrue(write_genres(["x"] * 20, path))
                self.assertEqual(len(read_genres(path)), 20)
                self.assertFalse(write_genres(["y"] * 21, path))
                self.assertEqual(len(read_genres(path)), 20)
                self.assertTrue(write_genres([""], path))
                self.assertEqual(read_genres(path), [])
                os.environ["OUBI_GENRE_20"] = "last"
                empty = Path(tmp) / "missing.txt"
                self.assertEqual(read_genres(empty)[-1], "last")
                os.environ.pop("OUBI_GENRE_20", None)
        finally:
            if previous is None:
                os.environ.pop("OUBI_GENRE_1", None)
            else:
                os.environ["OUBI_GENRE_1"] = previous

    def test_genre_controls_use_the_server_limit(self):
        with patch("oubi_web.MAX_GENRES", 24):
            page = page_bytes([], genres=["example"] * 25)
        self.assertIn(b"const maxGenres = 24;", page)
        self.assertEqual(page.count(b'"example"'), 24)


class LayoutTests(unittest.TestCase):
    def test_layout_moves_only_the_legacy_default_and_keeps_saved_sizes(self):
        import tempfile
        old = {"left": ["buttons", "folders", "progress", "log"], "mid": ["preview", "genres"],
               "right": ["info", "filter"]}
        new = {**old, "mid": ["preview", "filter"], "right": ["info", "genres"]}
        custom = {**old, "left": ["folders", "buttons", "progress", "log"]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layout.json"
            sizes = {"left": 300, "mid": 400, "right": 500, "heights": {"genres": 160}}
            path.write_text(json.dumps({**sizes, "blocks": old}), encoding="utf-8")
            self.assertEqual(read_layout(path), {**sizes, "blocks": new})
            path.write_text(json.dumps({**sizes, "blocks": custom}), encoding="utf-8")
            self.assertEqual(read_layout(path), {**sizes, "blocks": custom})
            self.assertTrue(write_layout({**sizes, "blocks": old}, path, replace=True))
            self.assertEqual(read_layout(path), {**sizes, "blocks": old})

    def test_layout_is_kept_on_disk(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layout.json"
            self.assertEqual(read_layout(path), {})
            self.assertTrue(write_layout({"left": 320, "mid": 400.5, "nope": 1}, path))
            self.assertEqual(read_layout(path), {"left": 320, "mid": 400})
            self.assertFalse(write_layout({"left": 10}, path))
            self.assertEqual(read_layout(path)["left"], 320)
            order = {
                "left": ["log"],
                "mid": ["buttons", "folders", "progress"],
                "right": ["preview", "genres", "info", "filter"],
            }
            self.assertTrue(write_layout({"blocks": order}, path))
            self.assertEqual(read_layout(path)["blocks"], order)
            self.assertFalse(write_layout({"blocks": {"left": ["log"]}}, path))
            self.assertEqual(read_layout(path)["blocks"]["left"], ["log"])
            old = {
                "left": ["log"],
                "mid": ["buttons", "folders", "progress"],
                "right": ["preview", "genres", "info"],
            }
            self.assertTrue(write_layout({"blocks": old}, path))
            self.assertEqual(read_layout(path)["blocks"]["right"][-1], "filter")
            self.assertTrue(write_layout({"heights": {"folders": 240, "nope": 10}}, path))
            self.assertEqual(read_layout(path)["heights"], {"folders": 240})

    def test_imported_layout_replaces_old_sizes_and_validates_the_whole_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layout.json"
            self.assertTrue(write_layout({"heights": {"folders": 240}, "preview": 700}, path))
            layout = {
                "left": 240, "mid": 460, "right": 300,
                "blocks": {"left": ["log"], "mid": ["buttons", "folders", "progress"],
                           "right": ["preview", "genres", "info", "filter"]},
                "heights": {},
            }
            self.assertFalse(write_layout({**layout, "heights": {"folders": -1}}, path, replace=True))
            self.assertEqual(read_layout(path)["heights"], {"folders": 240})
            self.assertTrue(write_layout(layout, path, replace=True))
            self.assertEqual(read_layout(path), {key: value for key, value in layout.items() if key != "heights"})

    def test_imported_favorites_merge_without_duplicates_across_groups(self):
        current = {"character": ["Existing"], "event": ["Festive"]}
        incoming = {"character": [" festive ", "New"], "event": ["EXISTING", "new", "Summer"]}
        self.assertEqual(merge_favorites(current, incoming),
                         {"character": ["Existing", "New"], "event": ["Festive", "Summer"]})
        with self.assertRaises(ValueError):
            merge_favorites(current, {"character": ["ok"], "event": [50]})

    def test_images_with_tag(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "images"
            root.mkdir()
            picture = root / "a.jpg"
            picture.write_bytes(b"x")
            other = root / "other" / "b.jpg"
            other.parent.mkdir()
            other.write_bytes(b"x")
            csv_path = Path(tmp) / "tags.csv"
            csv_path.write_text(
                "file,rating,character,copyright,style,general,meta\n"
                f"{picture},rating:s,,original,,comic,1girl\n"
                f"{other},rating:s,,original,,portrait,1girl\n",
                encoding="utf-8",
            )
            self.assertEqual(images_with_tag("comic", csv_path, root), ["a.jpg"])
            self.assertEqual(images_with_tag("missing", csv_path, root), [])
            self.assertEqual(images_with_tags(["comic", "1girl"], csv_path, root), ["a.jpg"])
            self.assertEqual(images_with_tags(["comic", "portrait"], csv_path, root), [])
            self.assertEqual(images_with_tags(["comic"], csv_path, root, folders=["other"]), [])
            self.assertEqual(images_with_tags(["1girl"], csv_path, root, folders=["other"]), ["other/b.jpg"])
            self.assertEqual(recent_tagged(["other"], root=root, csv=csv_path), ["other/b.jpg"])

    def test_vocabulary_comes_from_selected_folders(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "images"
            (root / "set").mkdir(parents=True)
            (root / "other").mkdir()
            (root / "set" / "a.jpg").write_bytes(b"x")
            (root / "set" / "b.jpg").write_bytes(b"x")
            (root / "other" / "c.jpg").write_bytes(b"x")
            csv_path = Path(tmp) / "tags.csv"
            csv_path.write_text(
                "file,rating,character,copyright,style,general,meta\n"
                f"{root / 'set' / 'a.jpg'},rating:s,,original,,comic,1girl\n"
                f"{root / 'set' / 'b.jpg'},rating:s,,title,,portrait,\n"
                f"{root / 'other' / 'c.jpg'},rating:q,,title,,goblin,\n",
                encoding="utf-8",
            )
            self.assertEqual(tags_in_folders(["set"], csv_path, root), ["1girl", "comic", "original", "portrait", "rating:s", "title"])
            self.assertEqual(tags_in_folders([""], csv_path, root), ["1girl", "comic", "goblin", "original", "portrait", "rating:q", "rating:s", "title"])

    def test_language_detects_browser_and_keeps_a_choice(self):
        import tempfile
        self.assertEqual(detect_lang("ru-RU,ru;q=0.9,en;q=0.8"), "ru")
        self.assertEqual(detect_lang("fr-FR,fr;q=0.9", {}), "en")
        self.assertEqual(detect_lang("ru;q=0,en;q=0.8,ru-RU;q=0.4", {}), "en")
        self.assertEqual(detect_lang("", {"LANG": "ru_RU.UTF-8"}), "ru")
        packs = load_catalogs()
        self.assertEqual(packs["ru"]["1"], "Опознать")
        self.assertEqual(packs["en"]["11"], "filename")
        self.assertEqual(packs["ru"]["11"], "Имя файла")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "language"
            self.assertEqual(read_lang(path, "fr"), "en")
            self.assertTrue(write_lang("ru", path))
            self.assertEqual(read_lang(path, "en-US"), "ru")
            self.assertFalse(write_lang("de", path))
            self.assertTrue(write_lang("auto", path))
            self.assertEqual(read_language_choice(path), "auto")
            self.assertEqual(read_lang(path, "en-US"), "en")
            self.assertEqual(read_lang(path, "ru-RU"), "ru")
        rendered = page_bytes([], lang="en", language_choice="auto")
        self.assertIn(b'<html lang="en">', rendered)
        self.assertIn(b'let languageChoice = "auto";', rendered)
        self.assertIn("1", packs["en"])
        self.assertTrue(text(1))

    def test_catalog_falls_back_for_invalid_fields_or_format_specs(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            english = root / "English.ini"
            original = "{name} {0:03d} {value:{width}}"
            rows = "\n".join(f"{number} = {original} = {original}" for number in range(1, 7))
            english.write_text(f"; code = en\n{rows}", encoding="utf-8-sig")
            russian = root / "Russian.ini"
            valid = "{0:03d} {value:{width}} {name}"
            candidates = [valid, "{name} {1:03d} {value:{width}}", "{name} {0:d} {value:{width}}", "{name} {0:03d} {value:{size}}", "", "{name"]
            rows = "\n".join(f"{number} = {original} = {value}" for number, value in enumerate(candidates, 1))
            russian.write_text(f"; code = ru\n{rows}", encoding="utf-8-sig")
            actual = load_catalogs(root)["ru"]
            self.assertEqual(actual["1"], valid)
            for number in range(2, 7):
                self.assertEqual(actual[str(number)], original)
        self.assertNotEqual(placeholder_fields("{:d} {:s}"), placeholder_fields("{:s} {:d}"))
        self.assertEqual(placeholder_fields("{{name}}"), placeholder_fields("literal"))


if __name__ == "__main__":
    unittest.main()
