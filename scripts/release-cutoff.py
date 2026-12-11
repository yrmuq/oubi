"""Select the main tip at the cutoff from GitHub's timestamped ref updates."""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, time, timedelta, timezone


def cutoff_at(moment):
    friday = moment.date() - timedelta(days=(moment.weekday() - 4) % 7)
    cutoff = datetime.combine(friday, time(17, tzinfo=timezone.utc))
    return cutoff if cutoff <= moment else cutoff - timedelta(days=7)


def source_at(head, cutoff, activity):
    for event in activity:
        if event["after"] != head:
            continue
        if datetime.fromisoformat(event["timestamp"]) <= cutoff:
            return head
        head = event["before"]
    raise RuntimeError("OUBI-CI-002: GitHub ref activity does not prove the main tip at the cutoff")


def api(*args):
    return subprocess.check_output(("gh", "api", *args), text=True, timeout=90).strip()


if __name__ == "__main__":
    endpoint = f"repos/{os.environ['GITHUB_REPOSITORY']}"
    now = datetime.now(timezone.utc)
    requested = sys.argv[1] if len(sys.argv) > 1 else ""
    if requested:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", requested):
            raise ValueError("OUBI-CI-003: Expected a Friday cutoff date in YYYY-MM-DD format")
        cutoff = datetime.fromisoformat(f"{requested}T17:00:00+00:00")
        if cutoff > now or cutoff != cutoff_at(cutoff):
            raise ValueError("OUBI-CI-003: The cutoff must be a Friday whose cutoff has passed")
    else:
        created = api(f"{endpoint}/actions/runs/{os.environ['GITHUB_RUN_ID']}", "--jq", ".created_at")
        cutoff = cutoff_at(datetime.fromisoformat(created))
    head = api(f"{endpoint}/git/ref/heads/main", "--jq", ".object.sha")
    pages = json.loads(api("--paginate", "--slurp", "--method", "GET", f"{endpoint}/activity",
                           "-f", "ref=refs/heads/main", "-F", "per_page=100"))
    source = source_at(head, cutoff, (event for page in pages for event in page))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"source={source}\ncutoff={cutoff.date()}", file=output)
