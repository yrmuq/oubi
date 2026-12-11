"""Check an OCI archive's published manifest and source labels."""
import argparse
import hashlib
import json
import os
import re
import tarfile

DIGEST = re.compile(r"sha256:([a-f0-9]{64})")


def read_json(archive, path):
    with archive.extractfile(path) as stream:
        return json.load(stream)


def read_blob(archive, descriptor):
    match = DIGEST.fullmatch(descriptor["digest"])
    if match is None:
        raise ValueError("Invalid OCI digest")
    with archive.extractfile("blobs/sha256/" + match[1]) as stream:
        data = stream.read()
    if len(data) != descriptor["size"] or hashlib.sha256(data).hexdigest() != match[1]:
        raise ValueError("OCI metadata does not match the digest")
    return json.loads(data)


def manifest_digest(path, source, version, architecture):
    with tarfile.open(path) as archive:
        manifest, = read_json(archive, "index.json")["manifests"]
        config = read_blob(archive, read_blob(archive, manifest)["config"])
    if (config["os"], config["architecture"]) != ("linux", architecture):
        raise ValueError("Unexpected OCI platform")
    labels = config["config"]["Labels"]
    if labels["org.opencontainers.image.revision"] != source or labels["org.opencontainers.image.version"] != version:
        raise ValueError("OCI labels do not match the selected source and version")
    repository = os.environ.get("GITHUB_REPOSITORY", "yrmuq/oubi")
    if labels["org.opencontainers.image.source"] != f"https://github.com/{repository}" or \
            labels["org.opencontainers.image.licenses"] != "GPL-3.0-only":
        raise ValueError("OUBI-CI-013: OCI repository or license does not match Oubi")
    return manifest["digest"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("source")
    parser.add_argument("version")
    parser.add_argument("architecture", choices=("amd64", "arm64"))
    args = parser.parse_args()
    print(manifest_digest(args.archive, args.source, args.version, args.architecture))
