"""Verify Trivy's fix candidates against the active package sources."""
import hashlib
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import urlopen

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+:-]*")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+~:_-]*")
GO_MODULE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
MAVEN = "https://repo.maven.apache.org/maven2"
spec = spec_from_file_location("report_vulnerabilities", Path(__file__).with_name("report-vulnerabilities.py"))
REPORT = module_from_spec(spec)
spec.loader.exec_module(REPORT)

waiver_spec = spec_from_file_location("trivy_waivers", Path(__file__).with_name("trivy-waivers.py"))
WAIVERS = module_from_spec(waiver_spec)
waiver_spec.loader.exec_module(WAIVERS)


@lru_cache(maxsize=None)
def download(url):
    try:
        with urlopen(url, timeout=15) as response:
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            return None
        raise


def versions(row):
    return [version for part in row["fixed"].split(",") if VERSION.fullmatch(version := part.strip())]


def image(dockerfile, stage):
    for line in Path(dockerfile).read_text().splitlines():
        words = line.split()
        if len(words) == 4 and words[0] == "FROM" and words[2:] == ["AS", stage]:
            if re.fullmatch(r"[a-z0-9.\-/]+:[a-zA-Z0-9._-]+@sha256:[a-f0-9]{64}", words[1]):
                return words[1]
    raise ValueError(f"No pinned image for {dockerfile} stage {stage}")


def package_platform(row):
    return (row["variant"], row["platform"], row["type"], row["advisory"], row["name"])


def os_fixes(rows):
    selected = [row for row in rows if row["type"] == "ubuntu" and NAME.fullmatch(row["name"]) and versions(row)]
    if not selected:
        return []
    script = r"""
if [ -n "$OUBI_ARM" ]; then
    dpkg --add-architecture arm64
    sed -i '/^Types:/a Architectures: amd64' /etc/apt/sources.list.d/ubuntu.sources
    . /etc/os-release
    printf 'deb [arch=arm64] http://ports.ubuntu.com/ubuntu-ports/ %s main universe\n'         "$VERSION_CODENAME" "$VERSION_CODENAME-updates" "$VERSION_CODENAME-security" >/etc/apt/sources.list.d/arm64.list
fi
apt-get -o Acquire::Retries=3 update >&2
while [ "$#" -ge 3 ]; do
    package=$1 fixed=$2 index=$3
    shift 3
    for candidate in $(apt-cache madison "$package" | cut -d '|' -f 2); do
        if dpkg --compare-versions "$candidate" ge "$fixed"; then
            printf '%s %s\n' "$index" "$candidate"
            break
        fi
    done
done
"""
    args = [value for index, row in enumerate(selected) for version in versions(row)
            for value in (row["name"] + ":" + row["platform"].removeprefix("linux/"), version, str(index))]
    result = subprocess.check_output(
        ["docker", "run", "--rm", "-e", f"OUBI_ARM={int(any(r['platform'] == 'linux/arm64' for r in selected)) or ''}",
         image("Dockerfile", "python-base"), "sh", "-ec", script, "oubi-triage", *args], text=True, timeout=240,
    )
    return [(selected[int(index)], version) for index, version in (line.split() for line in result.splitlines())]


def python_version():
    value = subprocess.check_output(["sh", "scripts/python-base.sh", "version"], text=True).strip()
    return tuple(value.split("."))


def wheel_platform(filename, platform="linux/amd64"):
    if not filename.endswith(".whl"):
        return False
    _, python_tags, abi, platform_tags = filename[:-4].rsplit("-", 3)
    major, minor = python_version()
    tags = {f"cp{major}{minor}", f"py{major}", f"py{major}{minor}"}
    compatible = tags.intersection(python_tags.split("."))
    if not compatible and abi == "abi3":
        compatible = any(re.fullmatch(rf"cp{major}[0-9]+", tag) and int(tag[3:]) <= int(minor)
                         for tag in python_tags.split("."))
    if not compatible:
        return False
    machine = {"linux/amd64": "x86_64", "linux/arm64": "aarch64"}[platform]
    for tag in platform_tags.split("."):
        if tag in {"any", f"linux_{machine}", f"manylinux2014_{machine}"}:
            return True
        baseline = re.fullmatch(rf"manylinux_(\d+)_(\d+)_{machine}", tag)
        if baseline and tuple(map(int, baseline.groups())) <= (2, 40):
            return True
    return False


def python_fix(row):
    platforms = ("linux/amd64", "linux/arm64") if row["platform"] == "source" else (row["platform"],)
    for version in versions(row):
        raw = download(f"https://pypi.org/pypi/{quote(row['name'], safe='')}/{quote(version, safe='')}/json")
        if raw and all(any(file["packagetype"] == "bdist_wheel" and wheel_platform(file["filename"], target)
                           and not file.get("yanked") for file in json.loads(raw)["urls"]) for target in platforms):
            return version
    return ""


def java_fix(row):
    group, separator, name = row["name"].partition(":")
    if not separator or not NAME.fullmatch(group) or not NAME.fullmatch(name):
        return None
    for version in versions(row):
        if not re.fullmatch(r"\d+(?:\.\d+)+(?:-jre|-android)?", version):
            continue
        if row["installed"].endswith("-jre"):
            version = version.removesuffix("-android")
            if not version.endswith("-jre"):
                version += "-jre"
        url = f"{MAVEN}/{group.replace('.', '/')}/{name}/{version}/{name}-{version}.jar"
        raw = download(url)
        if raw:
            return {"group": group, "name": name, "version": version,
                    "sha256": hashlib.sha256(raw).hexdigest()}
    return None


def java_version(pin):
    return tuple(map(int, pin["version"].split("-", 1)[0].split(".")))


def go_fix(row):
    name = row["name"]
    if not GO_MODULE.fullmatch(name) or "/" not in name or ".." in name:
        return ""
    encoded = "".join(f"!{char.lower()}" if char.isupper() else char for char in name)
    for version in versions(row):
        tag = "v" + version.lstrip("v")
        raw = download(f"https://proxy.golang.org/{encoded}/@v/{quote(tag, safe='')}.info")
        if raw and json.loads(raw).get("Version") == tag:
            return tag
    return ""


def numeric_version(version):
    match = re.match(r"(?:go|v)?(?:\d+:)?(\d+(?:\.\d+)*)", version)
    return tuple(map(int, match[1].split("."))) if match else ()


def correct_series(row, version, kind):
    current, fixed = numeric_version(row["installed"]), numeric_version(version)
    return bool(current and fixed and (fixed[0] != current[0]) == (kind == "major"))


def verify(report, kind="minor"):
    rows = [row for row in report["findings"] if REPORT.fixable(row) and
            (NAME.fullmatch(row["name"]) or GO_MODULE.fullmatch(row["name"]))]
    verified = [row for row, version in os_fixes(rows) if correct_series(row, version, kind)]
    toolchains = {}
    for row in rows:
        if row["type"] != "gobinary" or row["name"] != "stdlib":
            continue
        for fixed in versions(row):
            release = re.fullmatch(r"(?:go|v)?(\d+\.\d+)\.\d+", fixed)
            if release and correct_series(row, fixed, kind):
                package = f"golang-{release[1]}-go"
                probe = row | {"type": "ubuntu", "name": package, "fixed": fixed.removeprefix("go").removeprefix("v")}
                toolchains[package_platform(probe)] = (probe, row)
    for candidate, _ in os_fixes([probe for probe, _ in toolchains.values()]):
        verified.append(toolchains[package_platform(candidate)][1])
    java, modules, wheels = {}, {}, {}
    for row in rows:
        ecosystem, name = row["type"], row["name"]
        if ecosystem in {"pip", "python-pkg", "pipenv", "poetry", "uv"} and (version := python_fix(row)):
            if correct_series(row, version, kind):
                wheels[name] = max((wheels.get(name, version), version), key=numeric_version)
                verified.append(row)
        elif ecosystem in {"jar", "pom"} and (fixed := java_fix(row)):
            if correct_series(row, fixed["version"], kind):
                java[name] = max((java.get(name, fixed), fixed), key=java_version)
                verified.append(row)
        elif ecosystem in {"gomod", "gobinary"} and (version := go_fix(row)):
            if correct_series(row, version, kind):
                modules[name] = max((modules.get(name, version), version), key=numeric_version)
                verified.append(row)
    return verified, java, modules, wheels


def main(raw, source, plan_file, kind):
    directories = sorted(Path(raw).glob(f"trivy-report-{source}-*"))
    expected = {"amd64", "arm64"} if Path("dependencies/cpu-arm64.lock.txt").is_file() else {"amd64"}
    if {directory.name.rsplit("-", 1)[1] for directory in directories} != expected:
        raise ValueError("OUBI-CI-010: Missing a Trivy report for the selected main commit")
    eligible = {}
    policies = []
    for directory in directories:
        report = REPORT.findings(directory)
        if report["source"] != source or report != json.loads((directory / "findings.json").read_text()):
            raise ValueError("OUBI-CI-011: The scan artifact does not match the selected main commit")
        policies.extend(json.loads((directory / "waivers.json").read_text()))
        for row in REPORT.eligible_findings(directory, report):
            eligible[tuple(row.values())] = row
    entries = WAIVERS.load_waivers(Path(".trivyignore.yaml"))
    if kind == "minor" and (remaining := [entry for entry in entries if entry in policies]) != entries:
        WAIVERS.write_policy(plan_file.with_name("waivers.yaml"), remaining)
    verified, java, modules, wheels = verify({"findings": list(eligible.values())}, kind)
    plan_file.write_text(json.dumps({"source": source, "findings": verified, "java": java,
                                     "go": modules, "python": wheels}, indent=2) + "\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print(f"\nVerified released {kind} fixes: {len(verified)}.", file=summary)
        for row in verified:
            print(f"- {REPORT.summary_cell(row['advisory'])} / {REPORT.summary_cell(row['name'])}"
                  f" / {REPORT.summary_cell(row['variant'])}", file=summary)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4])
