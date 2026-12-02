import runpy
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    return runpy.run_path(str(ROOT / "scripts" / name))


class SecurityPolicyTests(unittest.TestCase):
    def test_only_fixable_high_and_critical_block_release(self):
        blocking = script("report-vulnerabilities.py")["blocking"]
        row = {"severity": "HIGH", "fixed": "1.2", "status": "fixed"}
        self.assertTrue(blocking(row))
        self.assertFalse(blocking(row | {"severity": "MEDIUM"}))
        self.assertFalse(blocking(row | {"fixed": "", "status": "affected"}))
        self.assertFalse(blocking(row | {"status": "will_not_fix"}))

    def test_rescan_ignores_findings_outside_requested_package_and_platform(self):
        remaining = script("check-security-fixes.py")["remaining"]
        requested = {"variant": "oubi", "type": "debian", "advisory": "CVE-2026-1",
                     "name": "zlib1g", "platform": "linux/amd64"}
        self.assertEqual(remaining([requested], [requested | {"variant": "tpm"}]), [])
        self.assertTrue(remaining([requested], [requested | {"installed": "1.2"}]))

    def test_failed_or_missing_image_report_cannot_pass(self):
        findings = script("report-vulnerabilities.py")["findings"]
        with tempfile.TemporaryDirectory() as path:
            reports = Path(path)
            (reports / "source").write_text("a" * 40 + "\n")
            for target in ("repository", "oubi", "tpm"):
                (reports / f"{target}.json").write_text('{"SchemaVersion":2,"ArtifactName":"candidate"}')
            with self.assertRaisesRegex(ValueError, "oubi: incomplete"):
                findings(reports)

    def test_friday_cutoff_applies_before_and_after_a_late_runner(self):
        cutoff_at = script("deps-cutoff.py")["cutoff_at"]
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-04T16:59:59+00:00")).day, 27)
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-04T17:00:00+00:00")).day, 4)
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-05T05:10:00+00:00")).day, 4)

    def test_delayed_prerelease_uses_the_retained_checkpoint(self):
        select = script("deps-cutoff.py")["select"]
        moment = datetime.fromisoformat("2026-12-04T17:01:00+00:00")
        remote = lambda ref: "after" if ref.endswith("2026-12-04") else "before"
        with patch.dict(select.__globals__, {"now": lambda: moment, "remote_commit": remote,
                                              "checkpoint": lambda cutoff: "after"}):
            self.assertEqual(select(moment)[0], "after")
        with patch.dict(select.__globals__, {"now": lambda: moment, "remote_commit": remote,
                                              "checkpoint": lambda cutoff: "before"}):
            self.assertEqual(select(moment)[0], "")

    def test_pypi_fix_requires_a_wheel_for_the_container_platform(self):
        compatible = script("triage-security.py")["wheel_platform"]
        self.assertTrue(compatible("demo-1.0-py3-none-any.whl"))
        self.assertTrue(compatible("demo-1.0-cp311-abi3-manylinux_2_36_x86_64.whl"))
        self.assertFalse(compatible("demo-1.0-cp312-cp312-manylinux_2_40_x86_64.whl"))
        self.assertFalse(compatible("demo-1.0-cp312-cp312-macosx_12_0_arm64.whl"))
