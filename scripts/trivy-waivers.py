"""Match temporary waivers using Trivy's native report filtering."""
import json
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

TARGETS = ("repository", "oubi", "tpm")


def load_waivers(path):
    if not path.is_file():
        return []
    document = json.loads(subprocess.check_output(["yq", "-o=json", ".", path]))
    if set(document) != {"vulnerabilities"} or not isinstance(document["vulnerabilities"], list):
        raise ValueError("Expected vulnerability waivers in .trivyignore.yaml")
    for entry in document["vulnerabilities"]:
        if not isinstance(entry, dict) or set(entry) - {"id", "paths", "purls", "statement", "expired_at"}:
            raise ValueError("Invalid Trivy waiver fields")
        for field in ("id", "statement", "expired_at"):
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                raise ValueError(f"Trivy waiver needs {field}")
        expires = date.fromisoformat(entry["expired_at"])
        if expires.isoformat() != entry["expired_at"] or expires > date.today() + timedelta(days=30):
            raise ValueError(f"Invalid expiration for {entry['id']}")
        scopes = [entry[field] for field in ("paths", "purls") if field in entry]
        if not scopes or any(not isinstance(scope, list) or not scope or any(
                not isinstance(item, str) or not item.strip() or item.strip() == "*" for item in scope
        ) for scope in scopes):
            raise ValueError(f"Missing package or path scope for {entry['id']}")
    return document["vulnerabilities"]


def count(path):
    results = json.loads(path.read_text()).get("Results") or []
    return sum(len(row.get("Vulnerabilities") or []) for row in results)


def convert(reports, ignorefile, destination):
    destination.mkdir(exist_ok=True)
    for target in TARGETS:
        original = reports / f"{target}.json"
        filtered = destination / original.name
        subprocess.run(["trivy", "convert", "--config", "", "--ignorefile", ignorefile,
                        "--format", "json", "--output", filtered, original], check=True)


def write_policy(path, entries):
    # Trivy expects an unquoted YAML date, not a quoted JSON date string.
    policy = subprocess.check_output(
        ["yq", "-P", '(.vulnerabilities[].expired_at) tag = "!!timestamp"'],
        input=json.dumps({"vulnerabilities": entries}).encode(),
    )
    path.write_bytes(policy)


def main(reports, review_waivers):
    entries = load_waivers(Path(".trivyignore.yaml"))
    relevant = []
    if entries:
        with tempfile.TemporaryDirectory() as work:
            scratch = Path(work)
            policy = scratch / "waivers.yaml"
            filtered = scratch / "filtered"
            original = {target: count(reports / f"{target}.json") for target in TARGETS}
            for entry in entries:
                write_policy(policy, [entry])
                convert(reports, policy, filtered)
                if any(count(filtered / f"{target}.json") < original[target] for target in TARGETS):
                    relevant.append(entry)
            if relevant:
                write_policy(policy, relevant)
                convert(reports, policy, reports / "gate")
    (reports / "waivers.json").write_text(json.dumps(relevant, indent=2) + "\n")
    if review_waivers and relevant != entries:
        write_policy(reports / "remaining-waivers.yaml", relevant)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2] == "true")
