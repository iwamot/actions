"""Run the step as the action does, with a `gh` that answers from a table.

Besides the main use, this holds what must not break: no tag is created when a
required check failed, and a tag is never moved.
"""

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

# Answers the paths it knows, and writes down what it is asked to create.
GH = """#!/usr/bin/env python3
import json, os, pathlib, sys

here = pathlib.Path(__file__).parent
if "POST" in sys.argv:
    (here / "created").write_text(" ".join(sys.argv[4:]))
    sys.exit()
answer = json.loads((here / "answers.json").read_text()).get(sys.argv[-1].partition("?")[0])
if answer is None:
    sys.exit("gh: Not Found (HTTP 404)")
print(json.dumps([answer]))
"""
TAG = "repos/o/r/commits/refs%2Ftags%2Fv1.2.3"
RULESETS = {
    "repos/o/r/rulesets": [{"id": 7, "target": "tag", "enforcement": "active"}],
    "repos/o/r/rulesets/7": {
        "conditions": {"ref_name": {"include": ["refs/tags/v*.*.*"], "exclude": []}},
        "rules": [
            {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": "validate", "integration_id": 1}]},
            }
        ],
    },
}


def run_of(conclusion):
    run = {
        "id": 1,
        "name": "validate",
        "app": {"id": 1},
        "status": "completed",
        "conclusion": conclusion,
        "html_url": "https://run",
    }
    return {"repos/o/r/commits/abc/check-runs": {"check_runs": [run]}}


@pytest.mark.parametrize(
    ("answers", "exit_code", "created", "output"),
    [
        (RULESETS | run_of("success"), 0, "repos/o/r/git/refs -f ref=refs/tags/v1.2.3 -f sha=abc", "tag=v1.2.3\n"),
        (RULESETS | run_of("failure"), 1, None, ""),
        (RULESETS | run_of("success") | {TAG: {"sha": "def"}}, 1, None, ""),
    ],
    ids=["creates the tag", "a required check failed", "the tag is on another commit"],
)
def test_manual_release(tmp_path, answers, exit_code, created, output):
    gh = tmp_path / "gh"
    gh.write_text(GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "answers.json").write_text(json.dumps(answers))
    (tmp_path / "output").touch()
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GH_REPO": "o/r",
        "EVENT_NAME": "workflow_dispatch",
        "SOURCE_REF": "refs/heads/main",
        "SOURCE_SHA": "abc",
        "DEFAULT_BRANCH": "main",
        "INPUT_TAG": "v1.2.3",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }
    ran = subprocess.run(
        ["python3", Path(__file__).with_name("release_tag.py")], env=env, capture_output=True, text=True, timeout=60
    )
    assert ran.returncode == exit_code, ran.stderr
    posted = tmp_path / "created"
    assert (posted.read_text() if posted.exists() else None) == created
    assert (tmp_path / "output").read_text() == output
