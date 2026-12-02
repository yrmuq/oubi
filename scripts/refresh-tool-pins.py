"""Refresh OCI tool images and the Trivy release outside Dependabot's manifests."""
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
IMAGES = re.compile(r"(docker/dockerfile|moby/buildkit):([\w.-]+)@(sha256:[a-f0-9]{64})")


@lru_cache(maxsize=None)
def digest(image, version):
    query = urlencode({"service": "registry.docker.io", "scope": f"repository:{image}:pull"})
    with urlopen(f"https://auth.docker.io/token?{query}", timeout=15) as result:
        token = json.load(result)["token"]
    request = Request(f"https://registry-1.docker.io/v2/{image}/manifests/{version}", headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json",
    }, method="HEAD")
    with urlopen(request, timeout=15) as result:
        value = result.headers.get("Docker-Content-Digest", "")
    if not DIGEST.fullmatch(value):
        raise ValueError(f"{image}: invalid registry digest")
    return f"{image}:{version}@{value}"


def main():
    for path in map(Path, ("Dockerfile", "tpm/Dockerfile", ".github/actions/build-candidate/action.yml")):
        old = path.read_text()
        new = IMAGES.sub(lambda match: digest(match[1], match[2]), old)
        if new != old:
            path.write_text(new)
    with urlopen("https://api.github.com/repos/aquasecurity/trivy/releases/latest", timeout=15) as response:
        release = json.load(response)["tag_name"]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", release):
        raise ValueError("Invalid upstream Trivy release")
    path = Path(".github/actions/scan-candidate/action.yml")
    old = path.read_text()
    new, count = re.subn(r"(?m)^(        version: )v\d+\.\d+\.\d+$", rf"\g<1>{release}", old)
    if count != 1:
        raise ValueError("Expected one Trivy binary pin")
    if old != new:
        path.write_text(new)


if __name__ == "__main__":
    main()
