"""Update explicitly pinned Ubuntu LTS runner labels supported by GitHub."""
import re
from pathlib import Path
from urllib.request import urlopen

with urlopen("https://changelogs.ubuntu.com/meta-release-lts", timeout=30) as response:
    releases = response.read().decode()
versions = [tuple(map(int, match.split("."))) for match in re.findall(r"^Version: (\d{2}\.04)(?:\.\d+)? LTS", releases, re.M)]
if not versions:
    raise SystemExit("OUBI-CI-012: Canonical did not list an Ubuntu LTS release")
major, minor = max(versions)
version = f"{major:02d}.{minor:02d}"
with urlopen("https://raw.githubusercontent.com/actions/runner-images/main/README.md", timeout=30) as response:
    runners = response.read().decode()
if not all(re.search(rf"(?<![-\w])ubuntu-{re.escape(version)}{suffix}(?![-\w])", runners)
           for suffix in ("", "-arm")):
    raise SystemExit(0)

for path in Path(".github/workflows").glob("*.yml"):
    original = path.read_text(encoding="utf-8")
    updated = re.sub(r"ubuntu-\d{2}\.04\b", f"ubuntu-{version}", original)
    if updated != original:
        path.write_text(updated, encoding="utf-8")
