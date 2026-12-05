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

    def test_native_waiver_filters_the_gate_and_keeps_the_full_report(self):
        reporting = script("report-vulnerabilities.py")
        with tempfile.TemporaryDirectory() as path:
            reports = Path(path)
            gate = reports / "gate"
            gate.mkdir()
            (reports / "source").write_text("a" * 40 + "\n")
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
        cutoff_at = script("deps-cutoff.py")["cutoff_at"]
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-04T16:59:59+00:00")).day, 27)
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-04T17:00:00+00:00")).day, 4)
        self.assertEqual(cutoff_at(datetime.fromisoformat("2026-12-05T05:10:00+00:00")).day, 4)

    def test_delayed_prerelease_uses_the_retained_checkpoint(self):
        select = script("deps-cutoff.py")["select"]
        moment = datetime.fromisoformat("2026-12-04T17:01:00+00:00")
        remote = lambda ref: "after" if ref.endswith("2026-12-04") else "before"
        with patch.dict(select.__globals__, {"now": lambda: moment, "remote_commit": remote,
                                              "checkpoint": lambda cutoff, **_: "after"}):
            self.assertEqual(select(moment)[0], "after")
        with patch.dict(select.__globals__, {"now": lambda: moment, "remote_commit": remote,
                                              "checkpoint": lambda cutoff, **_: "before"}):
            self.assertEqual(select(moment)[0], "")

    def test_weekly_replay_requires_an_existing_friday_checkpoint(self):
        select = script("deps-cutoff.py")["select"]
        friday = datetime.fromisoformat("2026-12-04T17:00:00+00:00")
        now = lambda: datetime.fromisoformat("2026-12-05T05:10:00+00:00")
        refs = {"refs/tags/ci/deps-cutoff/2026-11-27": "before",
                "refs/tags/ci/deps-cutoff/2026-12-04": "after"}
        with patch.dict(select.__globals__, {"now": now, "remote_commit": lambda ref: refs.get(ref, "")}):
            self.assertEqual(select(friday, recorded=True), ("after", friday))
            with self.assertRaisesRegex(ValueError, "OUBI-CI-003"):
                select(now(), recorded=True)
            refs.pop("refs/tags/ci/deps-cutoff/2026-12-04")
            with self.assertRaisesRegex(RuntimeError, "OUBI-CI-002"):
                select(friday, recorded=True)

    def test_pypi_fix_requires_a_wheel_for_the_container_platform(self):
        compatible = script("triage-security.py")["wheel_platform"]
        self.assertTrue(compatible("demo-1.0-py3-none-any.whl"))
        self.assertTrue(compatible("demo-1.0-cp311-abi3-manylinux_2_36_x86_64.whl"))
        self.assertFalse(compatible("demo-1.0-cp312-cp312-manylinux_2_40_x86_64.whl"))
        self.assertFalse(compatible("demo-1.0-cp312-cp312-macosx_12_0_arm64.whl"))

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
