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
            (reports / "platform").write_text("linux/amd64\n")
            for target in ("repository", "oubi", "tpm"):
                (reports / f"{target}.json").write_text('{"SchemaVersion":2,"ArtifactName":"candidate"}')
            with self.assertRaisesRegex(ValueError, "oubi: incomplete"):
                findings(reports)

    def test_native_waiver_filters_the_gate_and_keeps_the_full_report(self):
        reporting = script("report-vulnerabilities.py")
        with tempfile.TemporaryDirectory() as path:
            reports = Path(path)
            gate = reports / "gate"
            gate.mkdir()
            (reports / "source").write_text("a" * 40 + "\n")
            (reports / "platform").write_text("linux/amd64\n")
            for target in ("repository", "oubi", "tpm"):
                base = '{"SchemaVersion":2,"ArtifactName":"candidate","Results":[{"Target":"packages","Type":"debian"%s}]}'
                finding = (',"Vulnerabilities":[{"VulnerabilityID":"CVE-2026-1",'
                           '"PkgName":"demo","InstalledVersion":"1","FixedVersion":"2","Severity":"HIGH"}]')
                (reports / f"{target}.json").write_text(base % (finding if target == "oubi" else ""))
                (gate / f"{target}.json").write_text(base % "")
            report = reporting["findings"](reports)
            self.assertEqual(len(report["findings"]), 1)
            self.assertEqual(reporting["eligible_findings"](reports, report), [])
            (gate / "tpm.json").write_text(base % finding)
            with self.assertRaisesRegex(ValueError, "must be a subset"):
                reporting["eligible_findings"](reports, report)

    def test_friday_cutoff_applies_before_and_after_a_late_runner(self):
        cutoff_at = script("release-cutoff.py")["cutoff_at"]
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-04T16:59:59+00:00")).day, 27)
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-04T17:00:00+00:00")).day, 4)
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-05T05:10:00+00:00")).day, 4)

    def test_delayed_weekly_release_uses_main_tip_before_cutoff(self):
        source_at = script("release-cutoff.py")["source_at"]
        cutoff = datetime.fromisoformat("2026-12-04T17:00:00+00:00")
        activity = [
            {"before": "at-cutoff", "after": "later", "timestamp": "2026-12-04T17:00:01Z"},
            {"before": "previous", "after": "at-cutoff", "timestamp": "2026-12-04T16:59:59Z"},
        ]
        self.assertEqual(source_at("later", cutoff, activity), "at-cutoff")
        with self.assertRaisesRegex(RuntimeError, "OUBI-CI-002"):
            source_at("later", cutoff, activity[1:])

    def test_pypi_fix_requires_a_wheel_for_the_container_platform(self):
        compatible = script("triage-security.py")["wheel_platform"]
        self.assertTrue(compatible("demo-1.0-py3-none-any.whl"))
        self.assertTrue(compatible("demo-1.0-cp311-abi3-manylinux_2_36_x86_64.whl"))
        self.assertFalse(compatible("demo-1.0-cp314-cp314-manylinux_2_41_x86_64.whl"))
        self.assertFalse(compatible("demo-1.0-cp314-cp314-macosx_12_0_arm64.whl"))

    def test_java_pin_covers_all_verified_fixes_for_the_same_package(self):
        verify = script("triage-security.py")["verify"]
        name = "ch.qos.logback:logback-core"
        finding = {"type": "jar", "name": name, "installed": "1.5.18", "status": "fixed",
                   "variant": "oubi", "platform": "linux/amd64"}
        findings = [finding | {"advisory": "CVE-2026-10532", "fixed": "1.5.34"},
                    finding | {"advisory": "CVE-2026-9828", "fixed": "1.5.33"}]
        with patch.dict(verify.__globals__, {"download": lambda url: b"published jar"}):
            for rows in (findings, findings[::-1]):
                verified, java, *_ = verify({"findings": rows})
                self.assertEqual(verified, rows)
                self.assertEqual(java[name]["version"], "1.5.34")

    def test_go_toolchain_fix_covers_both_architectures_and_all_advisories(self):
        verify = script("triage-security.py")["verify"]
        row = {"type": "gobinary", "name": "stdlib", "installed": "v1.26.8", "status": "fixed",
               "variant": "tpm", "platform": "linux/arm64"}
        rows = [row | {"fixed": "1.26.9, 1.27.2"}, row | {"fixed": "1.26.10, 1.27.3"},
                row | {"fixed": "1.26.11"}]

        def download(url):
            return b"published toolchain" if "go1.26.11" not in url or "linux-amd64" in url else None

        with patch.dict(verify.__globals__, {"download": download}):
            verified, _, _, _, toolchain = verify({"findings": rows})
        self.assertEqual(verified, rows[:2])
        self.assertEqual(toolchain, "go1.26.10")
