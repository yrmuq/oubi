"""Keep the signed Cryptomator CLI's Linux FUSE runtime dependencies current."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from xml.etree import ElementTree

MAVEN = "https://repo.maven.apache.org/maven2"
GROUPS = (
    ("com.fasterxml.jackson.core", ("jackson-annotations", "jackson-core", "jackson-databind"),
     r"2\.18\.\d+"),
    ("com.google.guava", ("guava",), r"33\.\d+\.\d+-jre"),
    ("com.google.guava", ("failureaccess",), r"1\.0\.\d+"),
)
WEBDAV = ("webdav-nio-adapter", "jetty-", "httpcore-", "jackrabbit-webdav-")


def fetch(url):
    with urlopen(url, timeout=30) as response:
        return response.read()


def artifact_url(group, name):
    return f"{MAVEN}/{group.replace('.', '/')}/{name}"


def version_key(version):
    return tuple(map(int, version.split("-", 1)[0].split(".")))


def jar_url(group, name, version):
    return f"{artifact_url(group, name)}/{version}/{name}-{version}.jar"


def update(lock):
    entries = []
    for group, names, pattern in GROUPS:
        releases = []
        for name in names:
            metadata = ElementTree.fromstring(fetch(artifact_url(group, name) + "/maven-metadata.xml"))
            releases.append({entry.text for entry in metadata.findall("./versioning/versions/version")
                             if entry.text and re.fullmatch(pattern, entry.text)})
        version = max(set.intersection(*releases), key=version_key)
        for name in names:
            url = jar_url(group, name, version)
            try:
                checksum = fetch(url + ".sha256").decode("ascii").strip()
            except HTTPError as error:
                if error.code != 404:
                    raise
                checksum = hashlib.sha256(fetch(url)).hexdigest()
            if not re.fullmatch(r"[a-f0-9]{64}", checksum):
                raise ValueError(f"OUBI-DOCKER-007: Invalid Maven checksum for {name} {version}")
            entries.append({"group": group, "name": name, "version": version, "sha256": checksum})
    if lock.is_file():
        managed = {(entry["group"], entry["name"]): entry for entry in entries}
        for entry in json.loads(lock.read_text(encoding="utf-8")):
            key = (entry["group"], entry["name"])
            current = managed.get(key)
            if current is None or version_key(entry["version"]) > version_key(current["version"]):
                managed[key] = entry
        entries = list(managed.values())
    lock.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")


def install(lock, application):
    app = application / "lib" / "app"
    modules = app / "mods"
    config = app / "cryptomator-cli.cfg"
    # Oubi selects the Linux FUSE provider explicitly.
    for directory in (app, modules):
        for jar in directory.glob("*.jar"):
            if jar.name.startswith(WEBDAV):
                jar.unlink()
    config.write_text("".join(line for line in config.read_text(encoding="utf-8").splitlines(keepends=True)
                              if not line.startswith(tuple("app.classpath=$APPDIR/" + name for name in WEBDAV))),
                      encoding="utf-8")
    for entry in json.loads(lock.read_text(encoding="utf-8")):
        name, version = entry["name"], entry["version"]
        installed = sorted(modules.glob(f"{name}-[0-9]*.jar"))
        if len(installed) > 1:
            raise ValueError(f"OUBI-DOCKER-008: Multiple bundled versions of {name}")
        if not installed:
            continue
        bundled = installed[0].stem.removeprefix(name + "-")
        if version_key(bundled) >= version_key(version):
            continue
        content = fetch(jar_url(entry["group"], name, version))
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError(f"OUBI-DOCKER-009: Maven checksum mismatch for {name} {version}")
        (modules / f"{name}-{version}.jar").write_bytes(content)
        installed[0].unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("update", "install"))
    parser.add_argument("lock", type=Path)
    parser.add_argument("application", type=Path, nargs="?")
    args = parser.parse_args()
    if args.operation == "update":
        update(args.lock)
    elif args.application is not None:
        install(args.lock, args.application)
    else:
        parser.error("OUBI-DOCKER-010: install requires the Cryptomator CLI directory")


if __name__ == "__main__":
    main()
