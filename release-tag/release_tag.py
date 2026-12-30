"""Resolve the tag a run releases, and create it for a manual run.

The decisions are in `release_tag_logic`; this asks GitHub and acts on them.
"""

import os
import subprocess
import sys
import time

from release_tag_logic import (
    Answer,
    Check,
    Refusal,
    Step,
    Unanswered,
    creation_arguments,
    existing_tag,
    next_step,
    output_line,
    read,
    read_all,
    report_paths,
    requested,
    required_checks,
    rulesets_path,
    sort_checks,
    tag_path,
    tag_ruleset_paths,
)

WAIT_SECONDS = 600
SECONDS_BETWEEN = 10


def main() -> None:
    env = os.environ
    request = requested(env["EVENT_NAME"], env["SOURCE_REF"], env["DEFAULT_BRANCH"], env["INPUT_TAG"])
    if isinstance(request, Refusal):
        sys.exit(request.text)
    if request.manual:
        make_tag(env["GH_REPO"], env["SOURCE_SHA"], request.tag)
    with open(env["GITHUB_OUTPUT"], "a") as output:
        output.write(output_line(request.tag))


def make_tag(repo: str, sha: str, tag: str) -> None:
    """Create the tag once the required checks passed, unless it is there."""
    existing = existing_tag(read(ask(tag_path(repo, tag))), sha, tag)
    follow(existing)
    if existing.kind == "ready":
        return
    wait_for_checks(repo, sha, tag)
    # gh itself says why it could not.
    if subprocess.run(["gh", *creation_arguments(repo, sha, tag)]).returncode != 0:
        sys.exit(1)


def wait_for_checks(repo: str, sha: str, tag: str) -> None:
    """Return when the required checks passed, and end the run if they do not."""
    deadline = time.monotonic() + WAIT_SECONDS
    required: list[Check] | Unanswered = Unanswered("not asked yet")
    while True:
        # The rulesets are asked for until they are known, and then no more.
        if isinstance(required, Unanswered):
            required = ask_required_checks(repo, tag)
        pages = read_all([ask(path) for path in report_paths(repo, sha, required)])
        step = next_step(tag, sort_checks(required, pages), deadline - time.monotonic())
        follow(step)
        if step.kind == "ready":
            return
        time.sleep(SECONDS_BETWEEN)


def ask_required_checks(repo: str, tag: str) -> list[Check] | Unanswered:
    """Ask for the rulesets on tags, and then for each of them."""
    paths = tag_ruleset_paths(repo, read(ask(rulesets_path(repo))))
    if isinstance(paths, Unanswered):
        return paths
    return required_checks(read_all([ask(path) for path in paths]), tag)


def follow(step: Step) -> None:
    """Say what the step says, and end the run if it is to stop."""
    if step.kind == "stop":
        sys.exit(step.text)
    print(step.text, flush=True)


def ask(path: str) -> Answer:
    """Ask GitHub for every page at a path."""
    asked = subprocess.run(["gh", "api", "--paginate", "--slurp", path], capture_output=True, encoding="utf-8")
    return Answer(asked.returncode, asked.stdout, asked.stderr)


if __name__ == "__main__":
    main()
