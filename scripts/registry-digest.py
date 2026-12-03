"""Resolve immutable image digests from Docker Hub."""
import json
import re
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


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
