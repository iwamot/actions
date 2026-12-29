# /// script
# requires-python = ">=3.12"
# dependencies = ["footfault==0.19.2"]
# ///
import importlib.util
import json
import os
import subprocess
import time
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from itertools import chain, combinations, product
from pathlib import Path

import footfault
from footfault import Failure, Patch

spec = importlib.util.spec_from_file_location("release_wait", Path(__file__).with_name("wait.py"))
wait = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wait)


def subsets(items):
    return chain.from_iterable(combinations(items, size) for size in range(len(items) + 1))


# --- which rulesets apply ------------------------------------------------------

PATTERNS = ("~ALL", "refs/tags/v*.*.*", "refs/tags/v1.*", "refs/tags/v2.*")
REFS = ("refs/tags/v1.2.3", "refs/tags/v2.0.0")
# Which pattern matches which ref, written out by hand.
MATCHES = {
    ("~ALL", "refs/tags/v1.2.3"): True,
    ("~ALL", "refs/tags/v2.0.0"): True,
    ("refs/tags/v*.*.*", "refs/tags/v1.2.3"): True,
    ("refs/tags/v*.*.*", "refs/tags/v2.0.0"): True,
    ("refs/tags/v1.*", "refs/tags/v1.2.3"): True,
    ("refs/tags/v1.*", "refs/tags/v2.0.0"): False,
    ("refs/tags/v2.*", "refs/tags/v1.2.3"): False,
    ("refs/tags/v2.*", "refs/tags/v2.0.0"): True,
}
RULES = [
    {"type": "deletion"},
    {"type": "required_signatures"},
    {"type": "required_deployments", "parameters": {"required_deployment_environments": ["production"]}},
    {
        "type": "required_status_checks",
        "parameters": {
            "required_status_checks": [
                {"context": "validate", "integration_id": 15368},
                {"context": "legacy"},
            ]
        },
    },
    {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "self-test", "integration_id": 15368}]}},
]
DECLARED = {("validate", 15368), ("legacy", None), ("self-test", 15368)}


class RulesetTests(unittest.TestCase):
    def test_only_active_rulesets_on_tags_are_read(self):
        for target, enforcement in product(("tag", "branch", "push"), ("active", "evaluate", "disabled")):
            summary = {"id": 1, "target": target, "enforcement": enforcement}
            self.assertEqual(wait.enforced_on_tags(summary), (target, enforcement) == ("tag", "active"), summary)

    def test_a_ruleset_requires_all_its_checks_where_it_applies_and_none_elsewhere(self):
        for include, exclude, ref in product(subsets(PATTERNS), subsets(PATTERNS), REFS):
            rule = {"conditions": {"ref_name": {"include": list(include), "exclude": list(exclude)}}, "rules": RULES}
            before = deepcopy(rule)
            applies = any(MATCHES[p, ref] for p in include) and not any(MATCHES[p, ref] for p in exclude)
            case = (include, exclude, ref)
            self.assertEqual(wait.checks_required_by(rule, ref), DECLARED if applies else set(), case)
            self.assertEqual(rule, before, case)

    def test_a_ruleset_without_conditions_applies_nowhere(self):
        for conditions, ref in product(({}, {"conditions": {}}, {"conditions": {"ref_name": {}}}), REFS):
            self.assertEqual(wait.checks_required_by({"rules": RULES} | conditions, ref), set(), conditions)


# --- which required checks are still pending or failed --------------------------

PASSING = ("success", "neutral", "skipped")
FAILING = ("failure", "cancelled", "timed_out", "action_required", "stale", "startup_failure")
RUN_STATES = [("queued", None), ("in_progress", None)] + [("completed", c) for c in PASSING + FAILING]
STATUS_STATES = ("pending", "success", "failure", "error")


def outcome_of_run(status, conclusion):
    if status != "completed":
        return "pending"
    return "passed" if conclusion in PASSING else "failed"


def outcome_of_status(state):
    return {"pending": "pending", "success": "passed"}.get(state, "failed")


def run(run_id, name, app, status, conclusion):
    return {"id": run_id, "name": name, "app": {"id": app}, "status": status, "conclusion": conclusion, "html_url": f"https://example/run/{run_id}"}


def status(status_id, context, state):
    return {"id": status_id, "context": context, "state": state, "target_url": f"https://example/status/{status_id}"}


def outcome(check, runs, statuses):
    pending, failed = wait.classify([check], runs, statuses)
    if pending:
        return "pending"
    return "failed" if failed else "passed"


def answers(check, item):
    """Tell whether a check run or status reports for the required check.

    A commit status carries no app, so one under the check's name reports for
    it whichever app the check names.
    """
    name, app = check
    if "app" in item:
        return item["name"] == name and app in (None, item["app"]["id"])
    return item["context"] == name


class ClassifyTests(unittest.TestCase):
    def test_one_run_or_status_decides_as_its_state_says(self):
        for check in (("validate", 15368), ("validate", None)):
            for state in RUN_STATES:
                self.assertEqual(outcome(check, [run(1, "validate", 15368, *state)], []), outcome_of_run(*state), (check, state))
        for state in STATUS_STATES:
            self.assertEqual(outcome(("legacy", None), [], [status(1, "legacy", state)]), outcome_of_status(state), state)

    def test_the_newest_report_for_a_check_decides_and_others_do_not_matter(self):
        # Two runs and a status, from the required app or another, under the
        # required name or another, in either order.
        run_shapes = list(product(("validate", "other"), (15368, 999), RUN_STATES))
        status_shapes = [None] + list(product(("validate", "other"), STATUS_STATES))
        for check in (("validate", 15368), ("validate", None)):
            for first, second, status_shape in product(run_shapes, run_shapes, status_shapes):
                runs = [run(1, first[0], first[1], *first[2]), run(2, second[0], second[1], *second[2])]
                statuses = [] if status_shape is None else [status(7, *status_shape)]
                case = (check, first, second, status_shape)
                before = deepcopy((runs, statuses))
                got = outcome(check, runs, statuses)
                self.assertEqual((runs, statuses), before, case)
                self.assertEqual(outcome(check, runs[::-1], statuses), got, case)

                reporting_runs = [r for r in runs if answers(check, r)]
                reporting_statuses = [s for s in statuses if answers(check, s)]
                if reporting_runs:
                    newest = max(reporting_runs, key=lambda r: r["id"])
                    self.assertEqual(got, outcome_of_run(newest["status"], newest["conclusion"]), case)
                elif reporting_statuses:
                    self.assertEqual(got, outcome_of_status(reporting_statuses[0]["state"]), case)
                else:
                    self.assertEqual(got, "pending", case)

    def test_the_newest_status_decides_among_statuses(self):
        for older, newer in product(STATUS_STATES, repeat=2):
            statuses = [status(2, "legacy", newer), status(1, "legacy", older)]
            self.assertEqual(outcome(("legacy", None), [], statuses), outcome_of_status(newer), (older, newer))

    def test_several_checks_are_sorted_independently_each_with_its_state_and_link(self):
        required = [("validate", 15368), ("legacy", None), ("self-test", 15368)]
        for states in product(RUN_STATES + [None], STATUS_STATES + (None,), RUN_STATES + [None]):
            runs = [run(n, name, 15368, *state) for n, (name, state) in enumerate(zip(("validate", None, "self-test"), states)) if name and state]
            statuses = [status(1, "legacy", states[1])] if states[1] else []
            lines = {"pending": [], "passed": [], "failed": []}
            for n, ((name, _), state) in enumerate(zip(required, states)):
                if state is None:
                    lines["pending"].append(f"{name} (not reported yet)")
                    continue
                told, link = (state, "https://example/status/1") if name == "legacy" else (state[1], f"https://example/run/{n}")
                result = outcome_of_status(state) if name == "legacy" else outcome_of_run(*state)
                lines[result].append(f"{name}: {link}" if result == "pending" else f"{name} ({told}): {link}")
            self.assertEqual(wait.classify(required, runs, statuses), (lines["pending"], lines["failed"]), states)

    def test_a_status_without_a_link_is_told_without_one(self):
        for link, state in product(({}, {"target_url": None}, {"target_url": ""}), STATUS_STATES):
            report = {"id": 1, "context": "legacy", "state": state} | link
            line = "legacy: " if state == "pending" else f"legacy ({state}): "
            expected = {"pending": ([line], []), "passed": ([], []), "failed": ([], [line])}[outcome_of_status(state)]
            self.assertEqual(wait.classify([("legacy", None)], [], [report]), expected, report)


# --- what is done when GitHub does not answer ----------------------------------

NO_GH = Failure(FileNotFoundError("gh"))
UNANSWERED = [
    NO_GH,
    Failure(subprocess.CalledProcessError(1, ["gh"]), label="gh exits with 1"),
    Failure("", label="gh prints nothing"),
    Failure('[{"check_runs": [', label="gh prints a part of its answer"),
]


class ApiTests(unittest.TestCase):
    def test_an_answer_is_read_whole_or_raises(self):
        pages = [{"total_count": 1}, {"total_count": 2}]
        patches = [Patch(subprocess.check_output, fake=lambda *_, **__: json.dumps(pages), failures=UNANSWERED)]
        for paginate in (False, True):
            for result in footfault.run(wait.api, patches, args=["repos/o/r"], kwargs={"paginate": paginate}):
                (asked,) = result.calls()
                self.assertEqual(asked.args[0][:3], ["gh", "api", "repos/o/r"])
                # The pages come as one list only when they are asked for so.
                self.assertEqual(asked.args[0][3:], ["--paginate", "--slurp"] if paginate else [])
                if result.failures():
                    self.assertIsInstance(result.raised, (subprocess.CalledProcessError, OSError, ValueError))
                else:
                    self.assertEqual(result.return_value, pages)


class GitHub:
    """Answers `gh api` for a repository whose tags require the check
    `validate` and the legacy status `legacy`, and keeps the time, which passes
    only while it is slept. `validate` is in each of `states` for ten seconds, and
    in the last one from then on."""

    def __init__(self, *states, rulesets=True):
        self.states = states
        self.rulesets = [{"id": 7, "target": "tag", "enforcement": "active"}] if rulesets else []
        self.now = 0.0

    def answer(self, args, **_):
        path = args[2].partition("?")[0].removeprefix("repos/o/r/")
        if path == "rulesets":
            return json.dumps([self.rulesets])
        if path == "rulesets/7":
            checks = [{"context": "validate", "integration_id": 1}, {"context": "legacy"}]
            rule = {"type": "required_status_checks", "parameters": {"required_status_checks": checks}}
            return json.dumps({"conditions": {"ref_name": {"include": ["~ALL"]}}, "rules": [rule]})
        if path == "commits/abc/check-runs":
            state = self.states[min(int(self.now // 10), len(self.states) - 1)]
            if state is SILENT:
                raise subprocess.CalledProcessError(1, args)
            status, conclusion = state
            report = {"id": 1, "name": "validate", "app": {"id": 1}, "status": status, "conclusion": conclusion}
            return json.dumps([{"check_runs": [report | {"html_url": "https://run"}]}])
        assert path == "commits/abc/status", path
        return json.dumps([{"statuses": [{"id": 1, "context": "legacy", "state": "success"}]}])

    def sleep(self, seconds):
        self.now += seconds


def ending():
    """What `main` exits with, None when it only returns."""
    try:
        wait.main()
    except SystemExit as stop:
        return stop.code


RUNNING, PASSED, BROKEN = ("in_progress", None), ("completed", "success"), ("completed", "failure")
SILENT = "GitHub does not answer"
READY = "All required CI checks passed; ready to create the tag."
TIMED_OUT = "Timed out waiting for required CI; no tag was created. Rerun after the linked checks finish."


class MainTests(unittest.TestCase):
    def test_the_tag_may_be_created_only_after_every_check_is_seen_to_pass(self):
        os.environ |= {"GH_REPO": "o/r", "SOURCE_SHA": "abc", "RELEASE_TAG": "v1.2.3", "WAIT_SECONDS": "40"}
        failed = "Required CI failed; no tag was created:\nvalidate (failure): https://run"
        # What the repository answers, then what is printed last or what stops
        # the release, and how long that takes.
        for github, last, stopped, seconds in [
            (GitHub(rulesets=False), "No required status checks configured for v1.2.3.", None, 0),
            (GitHub(PASSED), READY, None, 0),
            (GitHub(RUNNING, RUNNING, PASSED), READY, None, 20),
            (GitHub(BROKEN), None, failed, 0),
            (GitHub(RUNNING, BROKEN), None, failed, 10),
            (GitHub(RUNNING), None, TIMED_OUT, 40),
            (GitHub(SILENT), None, TIMED_OUT, 40),
        ]:
            printed = StringIO()

            def start_afresh(printed=printed):
                printed.seek(0)
                printed.truncate()

            patches = [
                Patch(subprocess.check_output, fake=github.answer, failures=UNANSWERED),
                Patch(time.sleep, fake=github.sleep, failures=[]),
                Patch(time.monotonic, fake=lambda github=github: github.now, failures=[]),
            ]
            with self.subTest(last=last, stopped=stopped), redirect_stdout(printed):
                for result in footfault.run(ending, patches, reset=[github, start_afresh]):
                    lines = printed.getvalue().splitlines()
                    if NO_GH in result.failures():
                        # Asking again is of no use.
                        self.assertIs(result.raised, NO_GH.effect)
                        self.assertNotIn(READY, lines)
                        continue
                    self.assertIsNone(result.raised)
                    if result.calls(to=subprocess.check_output)[-1].failure:
                        # Nothing is known of the checks up to the end.
                        self.assertEqual((result.return_value, github.now), (TIMED_OUT, 40))
                        self.assertNotIn(READY, lines)
                        continue
                    # Each answer that does not come costs one more wait at
                    # most, and changes nothing else.
                    self.assertEqual(result.return_value, stopped)
                    self.assertLessEqual(seconds, github.now)
                    self.assertLessEqual(github.now, min(seconds + 10 * len(result.failures()), 40))
                    if last is None:
                        self.assertNotIn(READY, lines)
                    else:
                        self.assertEqual(lines[-1], last)


if __name__ == "__main__":
    unittest.main()
