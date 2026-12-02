"""Apply published package pins chosen by the scanner triage."""
import json
import re
import sys
from pathlib import Path


def jar_version(entry):
    return tuple(map(int, entry["version"].split("-")[0].split(".")))


def numeric_version(version):
    return tuple(map(int, re.match(r"\d+([.]\d+)*", version).group().split(".")))

def main(plan):
    paths = (Path("dependencies/pip.txt"), Path("dependencies/jxl.txt"))
    for path in paths:
        name, installed = path.read_text().strip().split("==", 1)
        if fixed := plan["python"].get(name):
            if numeric_version(installed) < numeric_version(fixed):
                path.write_text(f"{name}=={fixed}\n")
    path = Path("dependencies/cryptomator-runtime.json")
    current = {f"{entry['group']}:{entry['name']}": entry for entry in json.loads(path.read_text())}
    for coordinate, fix in plan["java"].items():
        existing = current.get(coordinate)
        if not existing or jar_version(existing) < jar_version(fix):
            current[coordinate] = fix
    path.write_text(json.dumps(list(current.values()), indent=2) + "\n")

    if update := plan.get("go_base"):
        version, base = update
        dockerfile = Path("tpm/Dockerfile")
        content = dockerfile.read_text()
        match = re.search(r"(?m)^(FROM )golang:(\d+\.\d+\.\d+)-[^ ]+( AS build)$", content)
        if not match:
            raise ValueError("No matching Go build stage")
        if numeric_version(match[2]) < numeric_version(version):
            dockerfile.write_text(content[:match.start()] + match[1] + base + match[3] + content[match.end():])


if __name__ == "__main__":
    main(json.loads(Path(sys.argv[1]).read_text()))
