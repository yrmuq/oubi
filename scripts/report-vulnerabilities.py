"""Validate the three Trivy reports and publish findings of every severity."""
import json
import os
import re
import sys
from pathlib import Path

TARGETS = ("repository", "oubi", "tpm")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
SHA = re.compile(r"[0-9a-f]{40}")


def findings(directory, results_directory=None):
    source = (directory / "source").read_text().strip()
    if not SHA.fullmatch(source):
        raise ValueError("Invalid scanner source")
    platform = (directory / "platform").read_text().strip()
    if platform not in {"linux/amd64", "linux/arm64"}:
        raise ValueError("Invalid scanner platform")
    items = {}
    for variant in TARGETS:
        report = json.loads(((results_directory or directory) / f"{variant}.json").read_text())
        if report["SchemaVersion"] != 2 or not report["ArtifactName"]:
            raise ValueError(f"{variant}: missing Trivy report metadata")
        results = report.get("Results", [])
        if not isinstance(results, list) or (variant != "repository" and not results):
            raise ValueError(f"{variant}: incomplete Trivy scan")
        for result in results:
            for finding in result.get("Vulnerabilities") or ():
                item = {
                    "variant": variant,
                    "platform": platform if variant != "repository" else "source",
                    "target": result["Target"],
                    "type": result["Type"],
                    "advisory": finding["VulnerabilityID"],
                    "name": finding["PkgName"],
                    "purl": (finding.get("PkgIdentifier") or {}).get("PURL", ""),
                    "installed": finding["InstalledVersion"],
                    "fixed": finding.get("FixedVersion") or "",
                    "status": finding.get("Status") or "",
                    "severity": finding["Severity"],
                }
                if item["severity"] not in SEVERITIES or not all(isinstance(value, str) for value in item.values()):
                    raise ValueError("Invalid vulnerability fields")
                key = tuple(item.values())
                items[key] = item
    return {"source": source, "findings": sorted(items.values(), key=lambda row: (
        SEVERITIES.index(row["severity"]), row["variant"], row["advisory"], row["name"], row["target"]))}


def fixable(item):
    return bool(item["fixed"] and item["status"] in {"", "fixed"})


def blocking(item):
    return item["severity"] in {"HIGH", "CRITICAL"} and fixable(item)


def eligible_findings(directory, report):
    gate = directory / "gate"
    if not gate.exists():
        waivers = directory / "waivers.json"
        if waivers.is_file() and json.loads(waivers.read_text()):
            raise ValueError("The Trivy gate report is missing for active waivers")
        return report["findings"]
    eligible = findings(directory, gate)["findings"]
    all_findings = {tuple(row.values()) for row in report["findings"]}
    if any(tuple(row.values()) not in all_findings for row in eligible):
        raise ValueError("The Trivy gate report must be a subset of the full report")
    return eligible


def summary_cell(value):
    return " ".join(value.split()).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;")


def main(directory, gate):
    report = findings(directory)
    (directory / "findings.json").write_text(json.dumps(report, indent=2) + "\n")
    items = report["findings"]
    eligible = eligible_findings(directory, report)
    blocks = sum(map(blocking, eligible))
    counts = ", ".join(f"{level}: {sum(row['severity'] == level for row in items)}" for level in SEVERITIES)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print(f"## Trivy at `{report['source']}`\n\n{counts}. Blocking findings: {blocks}.\n", file=summary)
        waivers = directory / "waivers.json"
        if waivers.is_file() and (active := json.loads(waivers.read_text())):
            print(f"### Active temporary waivers\n\n"
                  f"Blocking findings waived: {sum(map(blocking, items)) - blocks}.\n", file=summary)
            for entry in active:
                details = (entry["id"], entry["statement"], entry["expired_at"])
                print("- " + " · ".join(map(summary_cell, details)), file=summary)
            print(file=summary)
        print("| Severity | Advisory | Package | Target | Installed | Fixed |", file=summary)
        print("| --- | --- | --- | --- | --- | --- |", file=summary)
        for row in items:
            cells = (row["severity"], row["advisory"], row["name"],
                     f"{row['variant']} {row['platform']} / {row['target']}",
                     row["installed"], row["fixed"] or "No fix listed")
            print("| " + " | ".join(map(summary_cell, cells)) + " |", file=summary)
    return int(gate and blocks > 0)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2] == "true"))
