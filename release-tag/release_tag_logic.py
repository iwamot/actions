"""Decide whether and when a release tag may be created.

Everything here takes values and gives values. What GitHub answers comes in as
an `Answer`. What cannot be read of it becomes `Unanswered`, which never lets a
tag be created.
"""

import fnmatch
import json
import re
from typing import Literal, NamedTuple


class Request(NamedTuple):
    """What the run asks for: a tag there is, or one to create."""

    tag: str
    manual: bool


class Refusal(NamedTuple):
    """Why the run cannot release."""

    text: str


class Answer(NamedTuple):
    """How `gh` ended, with what it printed on stdout and stderr."""

    exit_code: int
    out: str
    err: str


class Unanswered(NamedTuple):
    """Why nothing is known of what GitHub was asked."""

    why: str


class Check(NamedTuple):
    """A required check: its name, and the app that must report it, if any."""

    name: str
    app: int | None


class Ruleset(NamedTuple):
    """The refs a ruleset is for, as patterns, and the checks it requires."""

    include: list[str]
    exclude: list[str]
    checks: list[Check]


class Report(NamedTuple):
    """What a check run or a commit status says of a check."""

    source: Literal["run", "status"]
    id: int
    name: str
    app: int | None
    state: str
    link: str


class Standing(NamedTuple):
    """How a required check stands, and the line that says so."""

    kind: Literal["passed", "pending", "failed"]
    line: str


class Sorted(NamedTuple):
    """The required checks by how they stand, a line for each."""

    passed: list[str]
    pending: list[str]
    failed: list[str]


class Step(NamedTuple):
    """What to do next, and what to say."""

    kind: Literal["ready", "wait", "stop"]
    text: str


# --- what is asked for ----------------------------------------------------------


def requested(event: str, ref: str, default_branch: str, typed: str) -> Request | Refusal:
    """Read the tag to release from the event that started the run."""
    if event == "push" and ref.startswith("refs/tags/"):
        return Request(ref.removeprefix("refs/tags/"), manual=False)
    if event != "workflow_dispatch":
        return Refusal(f"Release requires a tag push or a manual run from {default_branch}.")
    if ref != f"refs/heads/{default_branch}":
        return Refusal(f"Run manual releases from {default_branch}.")
    if not is_stable_version(typed):
        return Refusal("Enter a release tag such as v1.2.3.")
    return Request(typed, manual=True)


def is_stable_version(tag: str) -> bool:
    """Tell whether a tag is vMAJOR.MINOR.PATCH, without leading zeros."""
    number = "(0|[1-9][0-9]*)"
    return re.fullmatch(rf"v{number}\.{number}\.{number}", tag) is not None


def tag_path(repo: str, tag: str) -> str:
    """Give the path of the commit a tag points to."""
    return f"repos/{repo}/commits/refs%2Ftags%2F{tag}"


def existing_tag(pages: list[object] | Unanswered, sha: str, tag: str) -> Step:
    """Decide on a tag from what its path answers.

    GitHub answers with an error for a tag that is not there. Any other error
    counts the same, since GitHub refuses to create a tag there already is.
    """
    match pages:
        case [{"sha": found}] if found == sha:
            return Step("ready", f"Tag {tag} already points to {sha}.")
        case [{"sha": _}]:
            return Step("stop", f"Tag {tag} points to another commit; refusing to move it.")
    return Step("wait", f"Tag {tag} is to be created at {sha}.")


def creation_arguments(repo: str, sha: str, tag: str) -> list[str]:
    """Give the arguments of `gh` that create a tag."""
    return ["api", "--method", "POST", f"repos/{repo}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={sha}"]


def output_line(tag: str) -> str:
    """Give the line that hands the tag to the steps that follow."""
    return f"tag={tag}\n"


# --- what GitHub answers --------------------------------------------------------


def read(answer: Answer) -> list[object] | Unanswered:
    """Read the pages of an answer."""
    if answer.exit_code != 0:
        return Unanswered(answer.err.strip() or f"gh exited with {answer.exit_code}")
    try:
        pages = json.loads(answer.out)
    except (ValueError, RecursionError):
        pages = None
    return pages if isinstance(pages, list) else Unanswered("the answer is not a list of pages")


def read_all(answers: list[Answer]) -> list[object] | Unanswered:
    """Read the pages of several answers as one list, or say why one cannot be."""
    pages = []
    for each in map(read, answers):
        if isinstance(each, Unanswered):
            return each
        pages += each
    return pages


# --- which checks are required --------------------------------------------------


def rulesets_path(repo: str) -> str:
    """Give the path of the rulesets of a repository."""
    return f"repos/{repo}/rulesets?per_page=100"


def tag_ruleset_paths(repo: str, pages: list[object] | Unanswered) -> list[str] | Unanswered:
    """Give the paths of the active rulesets on tags."""
    if isinstance(pages, Unanswered):
        return pages
    paths = []
    for page in pages:
        if not isinstance(page, list):
            return Unanswered("the list of rulesets cannot be read")
        for summary in page:
            match summary:
                case {"id": int(number), "target": "tag", "enforcement": "active"}:
                    paths.append(f"repos/{repo}/rulesets/{number}")
                case {"id": int(), "target": str(), "enforcement": str()}:
                    pass
                case _:
                    return Unanswered("the list of rulesets cannot be read")
    return paths


def required_checks(pages: list[object] | Unanswered, tag: str) -> list[Check] | Unanswered:
    """List the checks that the rulesets, one a page, require for a tag, by name."""
    if isinstance(pages, Unanswered):
        return pages
    checks = set()
    for page in pages:
        ruleset = ruleset_of(page)
        if ruleset is None:
            return Unanswered("a ruleset cannot be read")
        if applies(ruleset, f"refs/tags/{tag}"):
            checks.update(ruleset.checks)
    return sorted(checks, key=lambda check: (check.name, check.app or 0))


def ruleset_of(page: object) -> Ruleset | None:
    """Read a ruleset. One without conditions names no refs."""
    match page:
        case {"rules": list(rules)}:
            include, exclude = patterns_of(page, "include"), patterns_of(page, "exclude")
            checks = [checks_of_rule(rule) for rule in rules]
            if include is None or exclude is None or None in checks:
                return None
            return Ruleset(include, exclude, [check for each in checks if each is not None for check in each])
    return None


def patterns_of(page: object, key: str) -> list[str] | None:
    """Read the patterns a ruleset has under "include" or "exclude"."""
    match page:
        case {"conditions": {"ref_name": dict(by_key)}} if key in by_key:
            patterns = by_key[key]
            if not isinstance(patterns, list) or not all(isinstance(each, str) for each in patterns):
                return None
            return patterns
    return []


def checks_of_rule(rule: object) -> list[Check] | None:
    """Read the checks one rule requires."""
    match rule:
        case {"type": "required_status_checks", "parameters": {"required_status_checks": list(required)}}:
            checks = [check for each in required if (check := check_of(each)) is not None]
            return checks if len(checks) == len(required) else None
        case {"type": str(kind)} if kind != "required_status_checks":
            return []
    return None


def check_of(item: object) -> Check | None:
    """Read a required check, which names the app that must report it or none."""
    match item:
        case {"context": str(name), "integration_id": int(app)}:
            return Check(name, app)
        case {"context": str(name)} if item.get("integration_id") is None:
            return Check(name, None)
    return None


def applies(ruleset: Ruleset, ref: str) -> bool:
    """Tell whether a ruleset is for a ref.

    One of its include patterns has to match, and none of its exclude patterns.
    """
    included = any(matches(each, ref) for each in ruleset.include)
    excluded = any(matches(each, ref) for each in ruleset.exclude)
    return included and not excluded


def matches(pattern: str, ref: str) -> bool:
    """Tell whether a pattern of a ruleset matches a ref.

    GitHub matches them as Ruby's File.fnmatch does with FNM_PATHNAME.
    """
    return pattern == "~ALL" or parts_match(pattern.split("/"), ref.split("/"))


def parts_match(patterns: list[str], parts: list[str]) -> bool:
    """Tell whether patterns match the parts of a path, one each.

    A `**` before another pattern stands for any number of parts, even none.
    """
    if not patterns or not parts:
        return patterns == parts
    if patterns[0] == "**" and len(patterns) > 1:
        return parts_match(patterns[1:], parts) or parts_match(patterns, parts[1:])
    return fnmatch.fnmatchcase(parts[0], patterns[0]) and parts_match(patterns[1:], parts[1:])


# --- how the required checks stand ----------------------------------------------


def report_paths(repo: str, sha: str, required: list[Check] | Unanswered) -> list[str]:
    """Give the paths that tell how the required checks of a commit stand.

    Only a check that any app may report can be a commit status.
    """
    if isinstance(required, Unanswered) or not required:
        return []
    runs = f"repos/{repo}/commits/{sha}/check-runs?per_page=100&filter=latest"
    if all(check.app is not None for check in required):
        return [runs]
    return [runs, f"repos/{repo}/commits/{sha}/status?per_page=100"]


def reports_of(pages: list[object]) -> list[Report] | None:
    """Read the pages of check runs and of commit statuses."""
    reports = []
    for page in pages:
        match page:
            case {"check_runs": list(runs)}:
                reports += [run_report(run) for run in runs]
            case {"statuses": list(statuses)}:
                reports += [status_report(status) for status in statuses]
            case _:
                return None
    return None if None in reports else reports


def run_report(item: object) -> Report | None:
    """Read a check run. Until it is completed it is pending."""
    match item:
        case {"id": int(number), "name": str(name), "status": str(status)}:
            state = str(item.get("conclusion")) if status == "completed" else "pending"
            return Report("run", number, name, app_of(item), state, str(item.get("html_url") or ""))
    return None


def app_of(item: object) -> int | None:
    """Give the app that made a check run, where GitHub names one."""
    match item:
        case {"app": {"id": int(app)}}:
            return app
    return None


def status_report(item: object) -> Report | None:
    """Read a commit status, which names no app."""
    match item:
        case {"id": int(number), "context": str(name), "state": str(state)}:
            return Report("status", number, name, None, state, str(item.get("target_url") or ""))
    return None


def newest_report(check: Check, reports: list[Report]) -> Report | None:
    """Pick the report that counts for a check.

    A check run from the required app does before a commit status, and of
    several the newest, which has the highest id.
    """
    named = [each for each in reports if each.name == check.name]
    runs = [each for each in named if each.source == "run" and check.app in (None, each.app)]
    statuses = [each for each in named if each.source == "status"]
    return max(runs or statuses, key=lambda report: report.id, default=None)


def standing(name: str, report: Report | None) -> Standing:
    """Tell how a check stands. One that nothing has reported is pending."""
    if report is None:
        return Standing("pending", f"{name} (not reported yet)")
    if report.state == "pending":
        return Standing("pending", f"{name}: {report.link}")
    if report.state in ("success", "neutral", "skipped"):
        return Standing("passed", name)
    return Standing("failed", f"{name} ({report.state}): {report.link}")


def sort_checks(required: list[Check] | Unanswered, pages: list[object] | Unanswered) -> Sorted:
    """Sort the required checks by how they stand.

    While GitHub does not answer, that is what is pending.
    """
    if isinstance(required, Unanswered):
        return unanswered(required)
    if isinstance(pages, Unanswered):
        return unanswered(pages)
    reports = reports_of(pages)
    if reports is None:
        return unanswered(Unanswered("the reports of the checks cannot be read"))
    all_standing = [standing(check.name, newest_report(check, reports)) for check in required]
    return Sorted(
        [each.line for each in all_standing if each.kind == "passed"],
        [each.line for each in all_standing if each.kind == "pending"],
        [each.line for each in all_standing if each.kind == "failed"],
    )


def unanswered(answer: Unanswered) -> Sorted:
    """Count what is not known as pending."""
    return Sorted([], [f"GitHub did not answer: {answer.why}"], [])


# --- what to do next ------------------------------------------------------------


def next_step(tag: str, checks: Sorted, seconds_left: float) -> Step:
    """Decide whether to create the tag, to look again, or to give up."""
    if checks.failed:
        return Step("stop", "\n".join(["Required CI failed; no tag was created:", *checks.failed]))
    if checks.pending and seconds_left <= 0:
        gave_up = "Timed out waiting for required CI; no tag was created. Rerun after these checks finish:"
        return Step("stop", "\n".join([gave_up, *checks.pending]))
    if checks.pending:
        return Step("wait", "\n".join(["Waiting for required CI:", *checks.pending]))
    if not checks.passed:
        return Step("ready", f"No required status checks configured for {tag}.")
    return Step("ready", f"All required CI checks passed ({', '.join(checks.passed)}); ready to create the tag.")
