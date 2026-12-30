import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oubi_gpu import GpuError, GpuRuntime
from oubi_nvidia import NvidiaRuntime
from oubi_rocm import RocmRuntime
from oubi_web import App

FIRST = "GPU-11111111-1111-1111-1111-111111111111"
SECOND = "GPU-22222222-2222-2222-2222-222222222222"
ARCH = "gfx1102"


class GpuHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.amd = RocmRuntime(root / "rocm")
        self.cuda = NvidiaRuntime(root / "nvidia")
        self.enterContext(patch.object(GpuRuntime, "check_platform"))
        self.enterContext(patch.object(self.amd, "resolve", return_value=ARCH))
        self.enterContext(patch.object(self.cuda, "gpus", return_value=[
            {"uuid": FIRST, "name": "First", "build": "cu130"},
            {"uuid": SECOND, "name": "Second", "build": "cu126"},
        ]))

    def downloaded(self, runtime, target):
        folder = runtime.environment(target)
        (folder / "bin").mkdir(parents=True, exist_ok=True)
        (folder / "bin/python").touch()
        (folder / "packages-ready").touch()
        return folder

    def bundle(self, runtime, target, gpu=None, *, revision=None):
        version = runtime.package_version if revision is None else f"{revision:016x}"
        with patch.object(runtime, "package_version", version):
            folder = self.downloaded(runtime, target)
            marker = runtime._marker(target, gpu)
            marker.write_text("Test GPU")
            if revision is not None:
                stamp = 1700000000 + revision * 86400
                os.utime(marker, (stamp, stamp))
            return folder

    def test_cleanup_keeps_current_and_last_verified_per_architecture(self):
        amd = self.amd
        current = self.bundle(amd, ARCH)
        previous = self.bundle(amd, ARCH, revision=2)
        stale = self.bundle(amd, ARCH, revision=1)
        other = self.bundle(amd, "gfx1100", revision=1)
        unrelated = self.bundle(amd, ARCH, revision=3).rename(amd.root / "backup")
        with patch.object(amd, "package_version", "a" * 16):
            link = amd.environment(ARCH)
            link.symlink_to(unrelated, target_is_directory=True)
        amd.cleanup()
        self.assertFalse(stale.exists())
        self.assertTrue(link.is_symlink())
        for folder in (current, previous, other, unrelated):
            self.assertTrue((folder / "gpu-name").is_file(), folder)
        self.assertEqual(len(amd.versions(ARCH)), 2)

    def test_old_versions_require_selection_and_survive_failed_upgrade(self):
        amd = self.amd
        tag = sys.implementation.cache_tag
        old = self.bundle(amd, ARCH, revision=1).rename(
            amd.root / f"rocm7.0.0-torch2.8.0-{tag}-{ARCH}-vision0.23.0-{tag}"
        )
        previous = self.bundle(amd, ARCH, revision=2)
        versions = amd.versions(ARCH)
        self.assertEqual(len(versions), 2)
        self.assertFalse(any(item["active"] for item in versions))
        with self.assertRaises(GpuError):
            amd.acquire(ARCH)
        self.downloaded(amd, ARCH)
        with patch.object(amd, "_probe", side_effect=GpuError(117)):
            amd._install(ARCH)
        self.assertEqual(amd.installation_status()["state"], "error")
        self.assertFalse(amd.environment(ARCH).exists())
        self.assertTrue(old.is_dir() and previous.is_dir())
        current = self.downloaded(amd, ARCH)
        with patch.object(amd, "_probe", return_value="Test GPU"):
            amd._install(ARCH)
        self.assertFalse(old.exists())
        self.assertTrue(previous.is_dir() and current.is_dir())
        self.assertEqual(amd.python_for(ARCH), str(current / "bin/python"))

    def test_install_keeps_the_selected_fallback_even_if_a_newer_version_exists(self):
        amd = self.amd
        chosen = self.bundle(amd, ARCH, revision=1)
        other = self.bundle(amd, ARCH, revision=2)
        version = amd.versions(ARCH)[-1]["id"]
        with patch.object(amd, "_probe", return_value="Test GPU"):
            amd._install(ARCH, None, version)
            self.assertEqual(amd.python_for(ARCH), str(chosen / "bin/python"))
            current = self.downloaded(amd, ARCH)
            amd._install(ARCH)
        self.assertTrue(chosen.is_dir())
        self.assertFalse(other.exists())
        self.assertEqual(amd.python_for(ARCH), str(current / "bin/python"))

    def test_incompatible_version_cannot_displace_a_working_fallback(self):
        amd = self.amd
        previous = self.bundle(amd, ARCH, revision=1)
        obsolete = self.bundle(amd, ARCH, revision=2).rename(amd.root / f"rocm7.0.0-torch2.8.0-cpython-310-{ARCH}")
        self.bundle(amd, ARCH)
        amd.cleanup()
        self.assertTrue(previous.is_dir())
        self.assertFalse(obsolete.exists())
        self.assertEqual(len(amd.versions(ARCH)), 2)

    def test_cleanup_respects_activity_in_another_process_and_removes_unclaimed_downloads(self):
        amd = self.amd
        stale = self.bundle(amd, ARCH, revision=1)
        self.bundle(amd, ARCH, revision=2)
        self.bundle(amd, ARCH)
        unused = self.downloaded(amd, "gfx1100")
        (unused / "pyvenv.cfg").touch()
        other = RocmRuntime(amd.root)
        amd.acquire(ARCH)
        try:
            with self.assertRaisesRegex(GpuError, "502"):
                other.cleanup()
            self.assertTrue(stale.is_dir())
        finally:
            amd.release(ARCH)
        other.cleanup()
        self.assertFalse(stale.exists() or unused.exists())

    def test_failed_probe_for_another_card_preserves_shared_cuda(self):
        cuda = self.cuda
        shared = self.bundle(cuda, "cu130", FIRST)
        with patch.object(cuda, "_probe", side_effect=GpuError(131)):
            cuda._install("cu130", SECOND)
        self.assertEqual(cuda.python_for("cu130", FIRST), str(shared / "bin/python"))
        self.assertFalse(cuda.versions("cu130", SECOND))

    def test_cuda_retention_and_uninstall_respect_shared_versions_across_builds(self):
        cuda = self.cuda
        shared = self.bundle(cuda, "cu126", FIRST, revision=1)
        self.bundle(cuda, "cu126", SECOND, revision=1)
        previous = self.bundle(cuda, "cu126", FIRST, revision=2)
        current = self.bundle(cuda, "cu130", FIRST)
        cuda.cleanup()
        self.assertFalse((shared / f"gpu-name-{FIRST}").exists())
        self.assertEqual(len(cuda.versions("cu130", FIRST)), 2)
        cuda._uninstall("cu130", FIRST, lambda *_: None)
        self.assertFalse(current.exists() or previous.exists())
        self.assertTrue((shared / f"gpu-name-{SECOND}").is_file())
        self.assertEqual(len(cuda.versions("cu126", SECOND)), 1)

    def test_cuda_selection_is_scoped_to_the_card_and_driver_build(self):
        cuda = self.cuda
        previous = self.bundle(cuda, "cu130", FIRST, revision=1)
        current = self.bundle(cuda, "cu130", FIRST)
        self.bundle(cuda, "cu130", SECOND)
        version = next(item["id"] for item in cuda.versions("cu130", FIRST) if not item["current"])
        with self.assertRaisesRegex(GpuError, "500"):
            cuda.launch_select("cu130", SECOND, version, notify=None)
        with patch.object(cuda, "_probe", return_value="Test GPU"):
            cuda._install("cu130", FIRST, version)
        self.assertEqual(cuda.python_for("cu130", FIRST), str(previous / "bin/python"))
        self.assertEqual(cuda.python_for("cu130", SECOND), str(current / "bin/python"))
        with self.assertRaisesRegex(GpuError, "132"):
            cuda.python_for("cu126", FIRST)
        old_driver = self.bundle(cuda, "cu126", FIRST)
        self.assertEqual(cuda.python_for("cu126", FIRST), str(old_driver / "bin/python"))

    def test_selection_rechecks_gpu_and_persists_only_after_success(self):
        amd = self.amd
        app = App(devices=(amd, self.cuda))
        current = self.bundle(amd, ARCH)
        previous = self.bundle(amd, ARCH, revision=1)
        version = next(item["id"] for item in amd.versions(ARCH) if not item["current"])

        def select():
            with patch("oubi_gpu.threading.Thread") as thread:
                app.request_gpu_action("amd", ARCH, "en", action="select", version=version)
                self.assertIsNone(app.gpu_prompt)
                worker = thread.call_args.kwargs
                worker["target"](*worker["args"])

        with self.assertRaisesRegex(GpuError, "500"):
            app.request_gpu_action("amd", ARCH, "en", action="select", version="../backup")
        amd.acquire(ARCH)
        try:
            with self.assertRaisesRegex(GpuError, "233"):
                select()
        finally:
            amd.release(ARCH)
        with patch.object(amd, "_probe", side_effect=GpuError(117)):
            select()
        self.assertEqual(amd.python_for(ARCH), str(current / "bin/python"))
        with patch.object(amd, "_probe", return_value="Test GPU") as probe:
            select()
            probe.assert_called_once_with(previous, ARCH, None)
        extra = self.bundle(amd, ARCH, revision=2)
        restored = RocmRuntime(amd.root)
        restored.cleanup()
        self.assertTrue(current.is_dir())
        self.assertFalse(extra.exists())
        python = restored.acquire(ARCH)
        try:
            self.assertEqual(python, str(previous / "bin/python"))
        finally:
            restored.release(ARCH)
