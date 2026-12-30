import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tag_folder import (
    DownloadMeter,
    ORDER,
    TagIndex,
    apply_gfx_override,
    byte_progress,
    chunked,
    download_model,
    find_pending_images,
    format_bytes,
    list_model_files,
    load_tagger,
    model_status_line,
    progress_line,
    rate_limited,
    tag_images,
    unwrap_results,
)


class TagBatchTests(unittest.TestCase):
    def test_manifest_write_failure_uses_only_a_verified_pinnable_revision(self):
        model = "example/model"
        previous, current = "a" * 40, "b" * 40
        files = [("config.json", 10), ("model.safetensors", 20)]
        with TemporaryDirectory() as home, patch.dict(os.environ, {"HF_HOME": home}), \
                patch("tag_folder.list_model_files", return_value=(previous, files)) as lookup, \
                patch("tag_folder.cached_file", side_effect=lambda _, name, rev: str(Path(home) / rev / name)):
            for revision in (previous, current):
                folder = Path(home) / revision
                folder.mkdir()
                for name, size in files:
                    (folder / name).write_bytes(b"x" * size)
            self.assertEqual(download_model(model, emit=Mock()), previous)
            with patch("tag_folder.atomic_text", side_effect=PermissionError("read-only")):
                self.assertEqual(download_model(model, emit=Mock()), previous)
                lookup.return_value = (current, files)
                self.assertEqual(download_model(model, emit=Mock()), previous)
                self.assertEqual(download_model(model, pinned=previous), previous)
                (Path(home) / previous / "model.safetensors").write_bytes(b"short")
                with self.assertRaises(PermissionError):
                    download_model(model, emit=Mock())

    def test_recover_remaining_tags_after_external_removal(self):
        from oubi_files import image_revision, sidecar_path
        with TemporaryDirectory() as directory:
            root = Path(directory)
            index = TagIndex(root / "tags.csv", root, None)
            gone, present = root / "gone.jpg", root / "present.jpg"
            tags = {name: "test" if name == "general" else "" for name in ORDER}
            updates = {}
            for path in (gone, present):
                path.touch()
                updates[path] = (image_revision(path), None, tags)
            with patch.object(index, "save", side_effect=OSError("full")), self.assertRaises(OSError):
                index.commit(updates, no_txt=False, force=False)
            gone.unlink()
            restored = TagIndex(index.path, root, None)
            restored.recover(quiet=True)
            self.assertFalse(restored.journal.exists())
            self.assertEqual(list(TagIndex(index.path, root, None).rows), [str(present)])
            self.assertEqual(sidecar_path(gone).read_text(), "test")

    def test_model_files_and_pipeline_use_the_same_discovered_revision(self):
        revision = "a" * 40
        model = "local-test/example-model"
        files = [SimpleNamespace(rfilename=name, size=50) for name in ("config.json", "model.safetensors")]
        hub = SimpleNamespace(HfApi=Mock(return_value=SimpleNamespace(model_info=Mock(
            return_value=SimpleNamespace(sha=revision, siblings=files)))),
            try_to_load_from_cache=Mock(return_value=None), hf_hub_download=Mock())
        pipeline = Mock()
        modules = {"huggingface_hub": hub, "transformers": SimpleNamespace(pipeline=pipeline),
                   "torch": SimpleNamespace(float32=object())}
        with TemporaryDirectory() as home, patch.dict(os.environ, {"HF_HOME": home, "OUBI_MODEL_REVISION": ""}), \
                patch.dict(sys.modules, modules), patch("tag_folder.say", return_value=""):
            part = Path(home) / "part"
            part.write_bytes(b"x" * 50)
            hub.hf_hub_download.return_value = str(part)
            load_tagger(model, device="cpu")
        hub.try_to_load_from_cache.assert_any_call(model, "config.json", revision=revision)
        self.assertEqual(hub.hf_hub_download.call_args.kwargs["revision"], revision)
        self.assertEqual(pipeline.call_args.kwargs["revision"], revision)

    def test_identify_excludes_workspace_cache_from_root_and_explicit_folders(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / ".oubi" / "thumbnails"
            album = root / "thumbnails"
            cache.mkdir(parents=True)
            album.mkdir()
            (cache / "preview.webp").touch()
            original = album / "original.webp"
            original.touch()
            for force in (False, True):
                with self.subTest(force=force):
                    self.assertEqual(find_pending_images([root, cache], None, force), (1, [(1, original)]))

    def test_identify_reports_unique_images_and_checks_all_existing_tags(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            nested = folder / "album"
            nested.mkdir()
            (nested / "1.jpg").touch()
            (nested / "2.jpg").touch()
            (nested / "tags").mkdir()
            (nested / "tags" / "1.jpg.txt").touch()
            reports = []
            with patch("tag_folder.time.monotonic", side_effect=range(10)):
                total, pending = find_pending_images(
                    [folder, nested], None, False, lambda *entry: reports.append(entry),
                )
            self.assertEqual(total, 2)
            self.assertEqual(pending, [(2, nested / "2.jpg")])
            self.assertEqual(reports, [
                ("discover", 0, None), ("discover", 1, None), ("discover", 2, None),
                ("checking", 0, 2), ("checking", 1, 2), ("checking", 2, 2),
            ])

    def test_invalid_revision_and_batch_size_have_stable_error_codes(self):
        hub = Mock()
        hub.HfApi.return_value.model_info.return_value.sha = "not-a-revision"
        with patch.dict(sys.modules, {"huggingface_hub": hub}):
            with self.assertRaisesRegex(ValueError, r"^\[434\]"):
                list_model_files("example/model")
        with self.assertRaisesRegex(ValueError, r"^\[61\]"):
            list(chunked([], 0))

    def test_chunked_splits_the_tail(self):
        self.assertEqual(list(chunked([1, 2, 3, 4, 5], 2)), [[1, 2], [3, 4], [5]])

    def test_unwrap_single_dict(self):
        self.assertEqual(unwrap_results({"results": {"general": {"solo": 0.9}}}), [{"general": {"solo": 0.9}}])

    def test_unwrap_batch_list(self):
        rows = [{"general": {"solo": 0.2}}, {"general": {"solo": 0.8}}]
        self.assertEqual(unwrap_results({"results": rows}), rows)

    def test_batch_failure_retries_each_image(self):
        class Tagger:
            def preprocess(self, images):
                if len(images) > 1:
                    raise RuntimeError("batch failed")
                return images

            def forward(self, images):
                return images

            def postprocess(self, images):
                return {"results": {"general": {"solo": 0.5}}}

            def __call__(self, image):
                return {"results": {"general": {"solo": 0.5}}}

        with patch("sys.stderr") as stderr:
            results = tag_images(Tagger(), ["a", "b"])
        self.assertTrue(stderr.write.call_args_list[0].args[0].startswith("[40] "))
        self.assertEqual(results, [{"general": {"solo": 0.5}}, {"general": {"solo": 0.5}}])

    def test_blank_gfx_override_is_removed(self):
        os.environ["HSA_OVERRIDE_GFX_VERSION"] = "   "
        self.addCleanup(os.environ.pop, "HSA_OVERRIDE_GFX_VERSION", None)
        self.assertEqual(apply_gfx_override(), "")
        self.assertNotIn("HSA_OVERRIDE_GFX_VERSION", os.environ)

    def test_gfx_override_is_kept(self):
        os.environ["HSA_OVERRIDE_GFX_VERSION"] = " 11.0.0 "
        self.addCleanup(os.environ.pop, "HSA_OVERRIDE_GFX_VERSION", None)
        self.assertEqual(apply_gfx_override(), "11.0.0")
        self.assertEqual(os.environ["HSA_OVERRIDE_GFX_VERSION"], "11.0.0")


class DownloadProgressTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        import oubi_web
        self._old_lang = oubi_web.LANG_PATH
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lang_path = Path(self._tmp.name) / "language"
        self.lang_path.write_text("ru", encoding="utf-8")
        oubi_web.LANG_PATH = self.lang_path
        self.addCleanup(setattr, oubi_web, "LANG_PATH", self._old_lang)

    def test_format_bytes(self):
        self.assertEqual(format_bytes(0), "0 Б")
        self.assertEqual(format_bytes(1536), "1.5 КБ")
        self.assertEqual(format_bytes(2 * 1024 ** 3), "2.0 ГБ")

    def test_progress_line_with_and_without_speed(self):
        self.assertEqual(progress_line(256, 1024, None), "Скачивание: 25% (256 Б из 1.0 КБ), скорость ещё считается")
        self.assertEqual(progress_line(2048, 1024, 1024), "Скачивание: 100% (1.0 КБ из 1.0 КБ), сейчас 1.0 КБ/с")
        self.assertEqual(progress_line(2048, 1024, None), "Скачивание: 100% (1.0 КБ из 1.0 КБ), уже в кэше")
        self.lang_path.write_text("en", encoding="utf-8")
        self.assertEqual(progress_line(256, 1024, None), "Download: 25% (256 B of 1.0 KB), speed still counting")
        self.lang_path.write_text("ru", encoding="utf-8")

    def test_model_status_line(self):
        self.assertEqual(model_status_line(0, 0), "Модель: размер на Hugging Face неизвестен.")
        self.assertIn("50%", model_status_line(512, 1024))

    def test_meter_reports_current_speed_on_a_later_chunk(self):
        now = [0.0]
        lines = []
        meter = DownloadMeter(
            total=1000,
            clock=lambda: now[0],
            emit=lambda line, flush=False: lines.append(line),
            interval=2,
        )
        now[0] = 0.1
        meter.observe("weights", 100, 1000)
        now[0] = 0.4
        meter.observe("weights", 150, 1000)
        now[0] = 3.0
        meter.observe("weights", 550, 1000)
        self.assertEqual(len(lines), 2)
        self.assertIn("скорость ещё считается", lines[0])
        self.assertIn("55%", lines[1])
        self.assertIn("сейчас", lines[1])

    def test_byte_progress_counts_resume_and_new_bytes_once(self):
        meter = DownloadMeter(total=100, clock=lambda: 10.0, emit=lambda line, flush=False: None, interval=100)
        progress = byte_progress(meter, "weights", 100)(total=100, initial=40)
        progress.update(10)
        progress.update(50)
        self.assertEqual(meter.done(), 100)

    def test_two_bars_for_one_file_do_not_pass_its_size(self):
        meter = DownloadMeter(total=1800, cached=0, clock=lambda: 10.0, emit=lambda line, flush=False: None, interval=100)
        first = byte_progress(meter, "model.safetensors", 1800)(total=1800, initial=1800)
        second = byte_progress(meter, "model.safetensors", 1800)(total=1800, initial=0)
        second.update(1800)
        first.update(800)
        self.assertEqual(meter.done(), 1800)

    def test_rate_limited(self):
        self.assertTrue(rate_limited(RuntimeError("HTTPS 429 Too Many Requests")))
        self.assertFalse(rate_limited(RuntimeError("disk full")))


if __name__ == "__main__":
    unittest.main()
