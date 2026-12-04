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

registry_spec = spec_from_file_location("registry_pins", Path(__file__).with_name("registry-digest.py"))
REGISTRY = module_from_spec(registry_spec)
registry_spec.loader.exec_module(REGISTRY)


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
    return (row["variant"], row["type"], row["advisory"], row["name"])


def os_fixes(rows, platform):
    selected = [row for row in rows if row["type"] == platform and NAME.fullmatch(row["name"]) and versions(row)]
    if not selected:
        return set()
    if platform == "debian":
        base = image("Dockerfile", "python-base")
        shell = '''
apt-get -o Acquire::Retries=3 update >&2
while [ "$#" -ge 3 ]; do
    package=$1 fixed=$2 index=$3
    shift 3
    for candidate in $(apt-cache madison "$package" | cut -d '|' -f 2); do
        if dpkg --compare-versions "$candidate" ge "$fixed"; then
            printf '%s\n' "$index"
            break
        fi
    done
done
'''
    else:
        base = image("tpm/Dockerfile", "runtime")
        shell = '''
apk update >&2
while [ "$#" -ge 3 ]; do
    package=$1 fixed=$2 index=$3
    shift 3
    for result in $(apk search -x "$package"); do
        candidate=${result#"$package-"}
        case "$(apk version -t "$candidate" "$fixed")" in
            '>'|'=') printf '%s\n' "$index"; break ;;
        esac
    done
done
'''
    args = [value for index, row in enumerate(selected) for version in versions(row)
            for value in (row["name"], version, str(index))]
    indexes = subprocess.check_output(["docker", "run", "--rm", base, "sh", "-ec", shell, "oubi-triage", *args],
                                      text=True, timeout=150).splitlines()
    return {package_platform(selected[int(index)]) for index in indexes}


def wheel_platform(filename):
    stem, sep, suffix = filename.rpartition(".")
    if suffix != "whl" or not sep:
        return False
    _, python_tags, abi, platform_tags = stem.rsplit("-", 3)
    version = re.search(r"python:(\d+)\.(\d+)", image("Dockerfile", "python-base"))
    major, minor = version.groups()
    for tag in python_tags.split("."):
        if tag in {f"cp{major}{minor}", f"py{major}", f"py{major}{minor}"}:
            break
        if abi == "abi3" and re.fullmatch(rf"cp{major}[0-9]+", tag) and int(tag[3:]) <= int(minor):
            break
    else:
        return False
    for platform in platform_tags.split("."):
        if platform in {"any", "linux_x86_64"}:
            return True
        baseline = re.fullmatch(r"manylinux_(\d+)_(\d+)_x86_64", platform)
        if baseline and tuple(map(int, baseline.groups())) <= (2, 36):
            return True
        if platform in {"manylinux1_x86_64", "manylinux2010_x86_64", "manylinux2014_x86_64"}:
            return True
    return False

def python_fix(row):
    for version in versions(row):
        raw = download(f"https://pypi.org/pypi/{quote(row['name'], safe='')}/{quote(version, safe='')}/json")
        if raw and any(file["packagetype"] == "bdist_wheel" and wheel_platform(file["filename"]) and not file.get("yanked")
                       for file in json.loads(raw)["urls"]):
            return version
    return ""


def java_fix(row):
    group, separator, name = row["name"].partition(":")
    if not separator or not NAME.fullmatch(group) or not NAME.fullmatch(name):
        return None
    for version in versions(row):
        if not re.fullmatch(r"\d+(?:\.\d+)+(?:-jre|-android)?", version) or \
                version.split(".", 1)[0] != row["installed"].split(".", 1)[0]:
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


def go_toolchain_fix(row):
    base = image("tpm/Dockerfile", "build")
    match = re.fullmatch(r"golang:(\d+\.\d+\.\d+)(-alpine[\d.]+)@sha256:[a-f0-9]{64}", base)
    if not match:
        return None
    deployed, alpine = match.groups()
    for version in versions(row):
        version = version.removeprefix("go").removeprefix("v")
        if not re.fullmatch(r"\d+\.\d+\.\d+", version) or \
                version.rsplit(".", 1)[0] != deployed.rsplit(".", 1)[0]:
            continue
        try:
            replacement = REGISTRY.digest("library/golang", version + alpine).removeprefix("library/")
        except HTTPError as error:
            if error.code == 404:
                continue
            raise
        return version, replacement
    return None

def verify(report):
    rows = [row for row in report["findings"] if REPORT.fixable(row) and (NAME.fullmatch(row["name"]) or GO_MODULE.fullmatch(row["name"]))]
    os_matches = os_fixes(rows, "debian") | os_fixes(rows, "alpine")
    verified, java, modules, wheels = [], {}, {}, {}
    go_base = None
    for row in rows:
        kind, name = row["type"], row["name"]
        if package_platform(row) in os_matches:
            verified.append(row)
        elif kind in {"pip", "python-pkg", "pipenv", "poetry", "uv"} and (version := python_fix(row)):
            wheels[name] = version
            verified.append(row)
        elif kind in {"jar", "pom"} and (fixed := java_fix(row)):
            previous = java.get(name)
            if previous is None or java_version(fixed) > java_version(previous):
                java[name] = fixed
            verified.append(row)
        elif kind == "gobinary" and name == "stdlib" and (toolchain := go_toolchain_fix(row)):
            if go_base is None or tuple(map(int, toolchain[0].split("."))) > tuple(map(int, go_base[0].split("."))):
                go_base = toolchain
            verified.append(row)
        elif kind in {"gomod", "gobinary"} and (fixed := go_fix(row)):
            modules[name] = fixed
            verified.append(row)
    return verified, java, modules, wheels, go_base


def main(raw, source, plan_file):
    directory = Path(raw)
    report = REPORT.findings(directory)
    if report["source"] != source or report != json.loads((directory / "findings.json").read_text()):
        raise ValueError("The scan artifact does not match the selected deps commit")
    if not (directory / "waivers.json").is_file():
        raise ValueError("The weekly scan is missing its waiver review")
    eligible = REPORT.eligible_findings(directory, report)
    verified, java, modules, wheels, go_base = verify({"findings": eligible})
    plan_file.write_text(json.dumps({"source": source, "findings": verified, "java": java,
                                     "go": modules, "python": wheels, "go_base": go_base}, indent=2) + "\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        pending = [row for row in eligible if REPORT.fixable(row) and row not in verified]
        print(f"\nVerified released fixes: {len(verified)}. Findings awaiting a compatible source: {len(pending)}.", file=summary)
        for row in pending:
            print(f"- {REPORT.summary_cell(row['advisory'])} / {REPORT.summary_cell(row['name'])}"
                  f" / {REPORT.summary_cell(row['variant'])}", file=summary)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
