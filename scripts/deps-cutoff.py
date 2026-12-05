"""Keep immutable weekly checkpoints under the shared deps writer lock."""
import argparse
import os
import subprocess
import time
from datetime import datetime, time as utc_time, timedelta, timezone

TAG_ROOT = "refs/tags/ci/deps-cutoff"
GUARD_SECONDS = 120
WEEK = timedelta(days=7)


def cutoff_at(moment):
    days_since_friday = (moment.weekday() - 4) % 7
    cutoff = datetime.combine(moment.date() - timedelta(days=days_since_friday),
                              utc_time(17, tzinfo=timezone.utc))
    return cutoff if cutoff <= moment else cutoff - WEEK


def git(*args):
    return subprocess.check_output(("git", *args), text=True, timeout=60).strip()


def remote_commit(ref):
    for line in git("ls-remote", "origin", ref).splitlines():
        sha, name = line.split()
        if name == ref:
            return sha
    return ""


def reference(cutoff, suffix=""):
    return f"{TAG_ROOT}/{cutoff.date().isoformat()}{suffix}"


def checkpoint(cutoff, *, require_recorded=False):
    ref = reference(cutoff)
    if remote_commit(reference(cutoff, "-uncertain")):
        raise RuntimeError(f"Unable to prove the deps tip at {cutoff.isoformat()}")
    existing = remote_commit(ref)
    if existing:
        return existing
    if require_recorded:
        raise RuntimeError(f"OUBI-CI-002: No deps checkpoint was recorded for {cutoff.date()}")
    tip = remote_commit("refs/heads/deps")
    if not tip:
        raise RuntimeError("The deps branch does not exist")
    git("fetch", "--no-tags", "origin", "refs/heads/deps")
    git("push", "origin", f"{tip}:{ref}")
    return tip


def now():
    return datetime.now(timezone.utc)


def before_update():
    while True:
        current = now()
        cutoff = cutoff_at(current)
        following = cutoff + WEEK
        remaining = (following - current).total_seconds()
        if remaining <= GUARD_SECONDS:
            time.sleep(remaining + 1)
            continue
        checkpoint(cutoff)
        if (following - now()).total_seconds() > GUARD_SECONDS:
            return cutoff


def after_update(before):
    cutoff = cutoff_at(now())
    if cutoff > before:
        tip = remote_commit("refs/heads/deps")
        git("fetch", "--no-tags", "origin", "refs/heads/deps")
        git("push", "origin", f"{tip}:{reference(cutoff, '-uncertain')}")
        raise RuntimeError("A deps write crossed the cutoff; no prerelease will use that checkpoint")


def select(moment, *, recorded=False):
    cutoff = cutoff_at(moment)
    current_cutoff = cutoff_at(now())
    if recorded and (moment != cutoff or cutoff > current_cutoff):
        raise ValueError("OUBI-CI-003: The replay date must be a Friday whose cutoff has passed")
    source = checkpoint(cutoff, require_recorded=recorded or cutoff < current_cutoff)
    previous = remote_commit(reference(cutoff - WEEK))
    if not previous:
        print("Weekly comparison begins with the first recorded checkpoint.")
        return "", cutoff
    return source if source != previous else "", cutoff


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("before", "after", "select"))
    parser.add_argument("checkpoint", nargs="?")
    parser.add_argument("--recorded", action="store_true", help="Use an existing checkpoint for a replay")
    args = parser.parse_args()
    if args.operation == "before":
        print(before_update().isoformat())
    elif args.operation == "after":
        after_update(datetime.fromisoformat(args.checkpoint))
    else:
        moment = datetime.fromisoformat(args.checkpoint) if args.checkpoint else now()
        source, cutoff = select(moment, recorded=args.recorded)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"source={source}\ncutoff={cutoff.date().isoformat()}", file=output)


if __name__ == "__main__":
    main()
