"""Fail a dependency check if any advisory that the PR covers remains."""
import json
import sys
from pathlib import Path


def identity(row):
    return (row["variant"], row["type"], row["advisory"], row["name"], row["platform"])


def remaining(baseline, scanned):
    observed = {identity(row) for row in scanned}
    return sorted({identity(row) for row in baseline} & observed)


if __name__ == "__main__":
    baseline, candidate = [json.loads(Path(value).read_text())["findings"] for value in sys.argv[1:]]
    pending = remaining(baseline, candidate)
    for variant, kind, advisory, name, platform in pending:
        print(f"{variant} {platform}: {advisory} remains in {kind} package {name}", file=sys.stderr)
    sys.exit(bool(pending))
