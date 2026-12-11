"""Keep the package resolver within reviewed release series."""
import json
import re
import sys
from pathlib import Path

fixes = json.loads(Path(sys.argv[1]).read_text())["python"]
allow_major = sys.argv[2] == "major"
versions = {}
for path in sorted(Path("dependencies").glob("cpu-*.lock.txt")):
    for package, major in re.findall(r"^([a-z0-9._-]+)==(\d+)(?:[.\s]|$)", path.read_text(), re.M):
        versions[package] = min(versions.get(package, int(major)), int(major))

for package, version in sorted(fixes.items()):
    print(f"{package}>={version}")
for package, major in sorted(versions.items()):
    if not (allow_major and package in fixes):
        print(f"{package}<{major + 1}")
