import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sort_images
from oubi_files import JOURNAL, sidecar_path
from sort_images import (
    genre_folder,
    group_series,
    majority_tag,
    series_folder_name,
    series_targets,
    sort_history,
    stick_character,
)


class CopyIntegrityTests(unittest.TestCase):
    def test_move_compares_each_copy_to_its_staged_original(self):
        for change_tags, export in ((False, False), (True, False), (True, True)):
            with self.subTest(tags=change_tags, export=export), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                album = root / "album"
                album.mkdir()
                image = album / "one.jpg"
                image.write_bytes(b"first")
                tags = sidecar_path(image)
                tags.parent.mkdir()
                tags.write_bytes(b"named")
                table = root / "tags.csv"
                table.write_text("file,general\none.jpg,named\n")
                args = ["sort", "--source-root", str(album), "--csv", str(table),
                        "--out", str(root / "output"), "--move"]
                if export:
                    args.append("--copy-txt")
                copy = sort_images.copy_new
                replaced = []

                def replace_after_copy(source, target):
                    copy(source, target)
                    if source == (tags if change_tags else image):
                        other = target.with_suffix(".temporary")
                        other.write_bytes(b"other")
                        other.replace(target)
                        replaced.append(target)

                with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()), \
                        patch.object(sort_images, "copy_new", side_effect=replace_after_copy), \
                        self.assertRaisesRegex(OSError, r"\[426\]"):
                    sort_images.main()
                self.assertEqual(image.read_bytes(), b"first")
                self.assertEqual(tags.read_bytes(), b"named")
                self.assertEqual(table.read_text(), "file,general\none.jpg,named\n")
                self.assertEqual(replaced[0].read_bytes(), b"other")
                self.assertFalse((root / JOURNAL).exists())

    def test_failed_copy_does_not_unlink_a_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = root / "source.jpg", root / "target.jpg"
            source.write_bytes(b"original")

            def fail(*_):
                other = root / "temp"
                other.write_bytes(b"another")
                other.replace(target)
                raise OSError("copy failed")

            with patch("sort_images.shutil.copyfileobj", side_effect=fail), self.assertRaises(OSError):
                sort_images.copy_new(source, target)
            self.assertEqual(target.read_bytes(), b"another")
            self.assertEqual(source.read_bytes(), b"original")


def page(char, girls="1girl", copy="evangelion"):
    return {
        "file": "",
        "_chars": [char] if char else [],
        "_gen": {girls} if girls else set(),
        "_copy": [copy] if copy else [],
        "_rating": ["rating:g"],
        "character": char,
    }


class SeriesTests(unittest.TestCase):
    def test_sort_history_opens_once_and_flushes_full_and_partial_batches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            history = root / "sorted.txt"
            images = [root / f"{number}.jpg" for number in range(26)]
            with patch("sort_images.open", wraps=open, create=True) as open_history:
                with self.assertRaises(KeyboardInterrupt), sort_history(history) as record:
                    self.assertFalse(history.exists())
                    for image in images:
                        record(image)
                    self.assertEqual(history.read_text().splitlines(), [str(image) for image in images[:25]])
                    raise KeyboardInterrupt()
                open_history.assert_called_once_with(history, "a", encoding="utf-8")
            self.assertEqual(history.read_text().splitlines(), [str(image) for image in images])

    def test_pages_group_through_three_digits(self):
        stem = "/images/pack/138092568-1e90743ef45f5c9b5e3f02759210c71c_p{}_master1200.jpg"
        paths = [stem.format(n) for n in (1, 2, 3, 4, 5)]
        paths.append(stem.format(100))
        paths.append("/images/pack/other.jpg")
        groups = group_series(paths)
        self.assertEqual(len(groups), 1)
        self.assertEqual(set(groups[0]["files"].values()), {1, 2, 3, 4, 5, 100})
        self.assertNotIn("#", series_folder_name(groups[0]["key"]))

    def test_page_numbers_keep_separate_titles_and_share_the_strictest_rating(self):
        rows = []
        for title in ("a1", "a2", "a3", "a4"):
            for number in ("098", "099", "100"):
                row = page("asuka" if number != "100" else "rei")
                row["file"] = f"{title}_{number}.png"
                if number == "100":
                    row["_rating"] = ["rating:e"]
                rows.append(row)
        targets, _ = series_targets(rows, {}, {"rating:e"}, lambda *_: "title")
        for row in rows:
            title, number = Path(row["file"]).stem.split("_")
            self.assertEqual(targets[row["file"]], ("title", "nsfw", "asuka", "", title, f"{int(number)}.png"))
        self.assertEqual(rows[2]["character"], "rei")
        self.assertEqual(group_series(["book_2025.png", "book_2026.png"]), [])
        self.assertEqual(group_series(["book1_p1.png", "book2_p1.png"]), [])

    def test_majority_character_or_group(self):
        rows = [page("asuka"), page("asuka"), page("asuka"), page("rei"), page("")]
        self.assertEqual(majority_tag(rows, {}), "asuka")
        even = [page("asuka"), page("asuka"), page("rei"), page("rei")]
        self.assertIsNone(majority_tag(even, {}))
        row = page("rei")
        self.assertTrue(stick_character(row, "asuka"))
        self.assertEqual(row["_chars"], ["asuka", "rei"])
        self.assertFalse(stick_character(row, "asuka"))

    def test_series_goes_inside_the_character_folder_by_page_number(self):
        rows = []
        for number, char in ((1, "asuka"), (2, "asuka"), (3, "asuka"), (4, "rei"), (5, "")):
            row = page(char)
            row["file"] = f"/images/pack/post_p{number}_master1200.jpg"
            rows.append(row)
        targets, stuck = series_targets(rows, {}, {"rating:q", "rating:e"}, lambda char, row: "evangelion")
        self.assertEqual(targets[rows[0]["file"]], ("evangelion", "sfw", "asuka", "", "post_p_master1200", "1.jpg"))
        self.assertEqual(targets[rows[4]["file"]][-1], "5.jpg")
        self.assertIn(rows[4]["file"], {path for path, _tag in stuck})
        split = [page("asuka"), page("asuka"), page("rei"), page("rei")]
        for number, row in enumerate(split, 1):
            row["file"] = f"/images/pack/post_p{number}.jpg"
        targets, stuck = series_targets(split, {}, {"rating:q", "rating:e"}, lambda char, row: "evangelion")
        self.assertEqual(targets[split[0]["file"]][2], "group")
        self.assertEqual(stuck, [])

    def test_original_uses_the_first_matching_genre(self):
        tags = {"portrait", "comic"}
        self.assertEqual(genre_folder("original", tags, ["comic", "portrait"]), "comic")
        self.assertEqual(genre_folder("original", {"1girl"}, ["comic"]), "other")
        self.assertEqual(genre_folder("evangelion", tags, ["comic"]), "")
        self.assertEqual(genre_folder("original", tags, []), "")


if __name__ == "__main__":
    unittest.main()
