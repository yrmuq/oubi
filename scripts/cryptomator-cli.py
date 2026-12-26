"""Fetch the locked Cryptomator CLI or update its lock from a signed release."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

PROJECT = "cryptomator/cli"
RELEASES = f"https://github.com/{PROJECT}/releases/download"
# Published in Cryptomator's installer-signature documentation.
SIGNER = "58117AFA1F85B3EEC154677D615D449FE6E6A235"
VERSION = re.compile(r"v?(\d+\.\d+\.\d+)")
ARCHITECTURES = {"amd64": "x64", "arm64": "aarch64"}


def version_number(tag):
    match = VERSION.fullmatch(tag)
    if not match:
        raise ValueError(f"OUBI-DOCKER-005: Invalid Cryptomator release tag: {tag}")
    return match[1]


def asset_url(tag, architecture):
    return f"{RELEASES}/{tag}/cryptomator-cli-{version_number(tag)}-linux-{ARCHITECTURES[architecture]}.zip"


def fetch(url, destination):
    with urlopen(url, timeout=60) as source, destination.open("wb") as output:
        shutil.copyfileobj(source, output)


def sha256(file):
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def update(lock, current):
    request = Request(f"https://api.github.com/repos/{PROJECT}/releases/latest")
    if token := os.environ.get("GH_TOKEN"):
        request.add_header("Authorization", f"Bearer {token}")
    with urlopen(request, timeout=30) as response:
        release = json.load(response)
    tag = release["tag_name"]
    previous = tuple(map(int, version_number(current["version"]).split(".")))
    available = tuple(map(int, version_number(tag).split(".")))
    if available <= previous or available[0] != previous[0]:
        return
    urls = {asset["browser_download_url"] for asset in release["assets"]}
    checksums = {}
    with TemporaryDirectory() as temporary:
        directory = Path(temporary)
        bundle = directory / "cli.zip"
        signature = directory / "cli.zip.asc"
        key = directory / "cryptomator.asc"
        keyring = directory / "cryptomator.gpg"
        fetch("https://github.com/cryptobot.gpg", key)
        subprocess.run(["gpg", "--batch", "--dearmor", "--output", keyring, key], check=True)
        for architecture in ARCHITECTURES:
            url = asset_url(tag, architecture)
            if not {url, url + ".asc"} <= urls:
                raise ValueError(f"OUBI-DOCKER-002: Cryptomator has no signed {architecture} archive")
            fetch(url, bundle)
            fetch(url + ".asc", signature)
            result = subprocess.run(["gpg", "--batch", "--no-autostart", "--homedir", temporary,
                                     "--no-default-keyring", "--keyring", keyring, "--status-fd", "1",
                                     "--verify", signature, bundle],
                                    check=True, text=True, stdout=subprocess.PIPE)
            if not any(line.split()[-1] == SIGNER for line in result.stdout.splitlines()
                       if line.startswith("[GNUPG:] VALIDSIG ")):
                raise ValueError("OUBI-DOCKER-003: Unexpected Cryptomator signing fingerprint")
            checksums[architecture] = sha256(bundle)
    lock.write_text(json.dumps({"version": tag, "sha256": checksums}, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("download", "update"))
    parser.add_argument("lock", type=Path)
    parser.add_argument("destination", type=Path, nargs="?")
    parser.add_argument("--architecture", choices=ARCHITECTURES)
    args = parser.parse_args()
    current = json.loads(args.lock.read_text(encoding="utf-8"))
    if args.operation == "update":
        update(args.lock, current)
    else:
        if args.destination is None or args.architecture is None:
            parser.error("OUBI-DOCKER-006: download requires a destination and architecture")
        fetch(asset_url(current["version"], args.architecture), args.destination)
        if sha256(args.destination) != current["sha256"][args.architecture]:
            args.destination.unlink()
            raise ValueError("OUBI-DOCKER-004: Cryptomator archive failed its SHA-256 check")


if __name__ == "__main__":
    main()
