import pytest

from release_tag_logic import (
    Answer,
    Check,
    Refusal,
    Report,
    Request,
    Ruleset,
    Sorted,
    Standing,
    Step,
    Unanswered,
    app_of,
    applies,
    check_of,
    checks_of_rule,
    creation_arguments,
    existing_tag,
    is_stable_version,
    matches,
    parts_match,
    newest_report,
    next_step,
    output_line,
    patterns_of,
    read,
    read_all,
    report_paths,
    reports_of,
    requested,
    required_checks,
    ruleset_of,
    rulesets_path,
    run_report,
    sort_checks,
    standing,
    status_report,
    tag_path,
    tag_ruleset_paths,
    unanswered,
)

# GitHub Actions is app 15368.
VALIDATE = Check("validate", 15368)
LEGACY = Check("legacy", None)
DOWN = Unanswered("HTTP 503")
NESTED = "[" * 200_000


@pytest.mark.parametrize(
    ("event", "ref", "default_branch", "typed", "expected"),
    [
        ("push", "refs/tags/v1.2.3", "main", "", Request("v1.2.3", manual=False)),
        # A pushed tag is taken as it is, whatever the caller lets start the run.
        ("push", "refs/tags/release/1", "main", "v9.9.9", Request("release/1", manual=False)),
        ("workflow_dispatch", "refs/heads/main", "main", "v1.2.3", Request("v1.2.3", manual=True)),
        ("workflow_dispatch", "refs/heads/release/x", "release/x", "v0.0.1", Request("v0.0.1", manual=True)),
        ("workflow_dispatch", "refs/heads/fix", "main", "v1.2.3", Refusal("Run manual releases from main.")),
        ("workflow_dispatch", "refs/heads/main2", "main", "v1.2.3", Refusal("Run manual releases from main.")),
        ("workflow_dispatch", "refs/tags/main", "main", "v1.2.3", Refusal("Run manual releases from main.")),
        ("workflow_dispatch", "refs/heads/main", "main", "", Refusal("Enter a release tag such as v1.2.3.")),
        ("workflow_dispatch", "refs/heads/main", "main", "1.2.3", Refusal("Enter a release tag such as v1.2.3.")),
        (
            "push",
            "refs/heads/main",
            "main",
            "v1.2.3",
            Refusal("Release requires a tag push or a manual run from main."),
        ),
        (
            "schedule",
            "refs/heads/main",
            "main",
            "v1.2.3",
            Refusal("Release requires a tag push or a manual run from main."),
        ),
        ("release", "refs/tags/v1.2.3", "main", "", Refusal("Release requires a tag push or a manual run from main.")),
        ("", "", "", "", Refusal("Release requires a tag push or a manual run from .")),
    ],
)
def test_requested(event, ref, default_branch, typed, expected):
    assert requested(event, ref, default_branch, typed) == expected


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v1.2.3", True),
        ("v0.0.0", True),
        ("v10.20.30", True),
        # Semantic Versioning allows no leading zeros.
        ("v01.2.3", False),
        ("v1.02.3", False),
        ("v1.2.03", False),
        ("v1.2", False),
        ("v1.2.3.4", False),
        ("v1.2.3-rc.1", False),
        ("v1.2.3+build", False),
        ("V1.2.3", False),
        ("1.2.3", False),
        (" v1.2.3", False),
        ("v1.2.3\n", False),
        ("v1.2.3\ntag=v9.9.9", False),
        ("v１.2.3", False),
        ("v1a2.3", False),
        ("", False),
    ],
)
def test_is_stable_version(tag, expected):
    assert is_stable_version(tag) is expected


@pytest.mark.parametrize(
    ("repo", "tag", "expected"),
    [("o/r", "v1.2.3", "repos/o/r/commits/refs%2Ftags%2Fv1.2.3")],
)
def test_tag_path(repo, tag, expected):
    assert tag_path(repo, tag) == expected


@pytest.mark.parametrize(
    ("pages", "sha", "tag", "expected"),
    [
        ([{"sha": "abc", "node_id": "C_1"}], "abc", "v1.2.3", Step("ready", "Tag v1.2.3 already points to abc.")),
        ([{"sha": "def"}], "abc", "v1.2.3", Step("stop", "Tag v1.2.3 points to another commit; refusing to move it.")),
        ([{"sha": None}], "abc", "v1.2.3", Step("stop", "Tag v1.2.3 points to another commit; refusing to move it.")),
        (
            Unanswered("gh: No commit found for SHA: refs/tags/v1.2.3 (HTTP 422)"),
            "abc",
            "v1.2.3",
            Step("wait", "Tag v1.2.3 is to be created at abc."),
        ),
        ([], "abc", "v1.2.3", Step("wait", "Tag v1.2.3 is to be created at abc.")),
        ([{"message": "abc"}], "abc", "v1.2.3", Step("wait", "Tag v1.2.3 is to be created at abc.")),
    ],
)
def test_existing_tag(pages, sha, tag, expected):
    assert existing_tag(pages, sha, tag) == expected


@pytest.mark.parametrize(
    ("repo", "sha", "tag", "expected"),
    [
        (
            "o/r",
            "abc",
            "v1.2.3",
            ["api", "--method", "POST", "repos/o/r/git/refs", "-f", "ref=refs/tags/v1.2.3", "-f", "sha=abc"],
        )
    ],
)
def test_creation_arguments(repo, sha, tag, expected):
    assert creation_arguments(repo, sha, tag) == expected


@pytest.mark.parametrize(("tag", "expected"), [("v1.2.3", "tag=v1.2.3\n")])
def test_output_line(tag, expected):
    assert output_line(tag) == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (Answer(0, '[[{"id": 1}], []]', ""), [[{"id": 1}], []]),
        (Answer(0, "[]", "a warning"), []),
        # gh prints the error of GitHub on stdout too.
        (
            Answer(1, '[{"message": "Not Found", "status": "404"}]', "gh: Not Found (HTTP 404)\n"),
            Unanswered("gh: Not Found (HTTP 404)"),
        ),
        (Answer(4, "", " \n"), Unanswered("gh exited with 4")),
        (Answer(0, "", ""), Unanswered("the answer is not a list of pages")),
        (Answer(0, '[{"check_runs": [', ""), Unanswered("the answer is not a list of pages")),
        (Answer(0, '{"message": "x"}', ""), Unanswered("the answer is not a list of pages")),
        (Answer(0, "null", ""), Unanswered("the answer is not a list of pages")),
        (Answer(0, NESTED, ""), Unanswered("the answer is not a list of pages")),
    ],
    ids=str,
)
def test_read(answer, expected):
    assert read(answer) == expected


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ([], []),
        ([Answer(0, "[1, 2]", ""), Answer(0, "[]", ""), Answer(0, "[3]", "")], [1, 2, 3]),
        # One missing answer leaves the rest without a meaning.
        ([Answer(0, "[1]", ""), Answer(1, "", "first"), Answer(1, "", "second")], Unanswered("first")),
    ],
)
def test_read_all(answers, expected):
    assert read_all(answers) == expected


@pytest.mark.parametrize(("repo", "expected"), [("o/r", "repos/o/r/rulesets?per_page=100")])
def test_rulesets_path(repo, expected):
    assert rulesets_path(repo) == expected


@pytest.mark.parametrize(
    ("repo", "pages", "expected"),
    [
        (
            "o/r",
            [
                [
                    {"id": 1, "target": "tag", "enforcement": "active"},
                    {"id": 2, "target": "branch", "enforcement": "active"},
                ],
                [
                    {"id": 3, "target": "push", "enforcement": "active"},
                    {"id": 4, "target": "tag", "enforcement": "active"},
                ],
            ],
            ["repos/o/r/rulesets/1", "repos/o/r/rulesets/4"],
        ),
        (
            "o/r",
            [
                [
                    {"id": 1, "target": "tag", "enforcement": "evaluate"},
                    {"id": 2, "target": "tag", "enforcement": "disabled"},
                ]
            ],
            [],
        ),
        ("o/r", [[]], []),
        ("o/r", [], []),
        # What cannot be read might be a ruleset on tags.
        ("o/r", [[{"id": 1, "enforcement": "active"}]], Unanswered("the list of rulesets cannot be read")),
        (
            "o/r",
            [[{"id": "1", "target": "tag", "enforcement": "active"}]],
            Unanswered("the list of rulesets cannot be read"),
        ),
        ("o/r", [[None]], Unanswered("the list of rulesets cannot be read")),
        ("o/r", [[], {"message": "x"}], Unanswered("the list of rulesets cannot be read")),
        ("o/r", DOWN, DOWN),
    ],
)
def test_tag_ruleset_paths(repo, pages, expected):
    assert tag_ruleset_paths(repo, pages) == expected


FOR_V1 = {
    "conditions": {"ref_name": {"include": ["refs/tags/v1.*"], "exclude": []}},
    "rules": [
        {
            "type": "required_status_checks",
            "parameters": {
                "required_status_checks": [{"context": "validate", "integration_id": 15368}, {"context": "legacy"}]
            },
        }
    ],
}
FOR_ALL = {
    "conditions": {"ref_name": {"include": ["~ALL"], "exclude": []}},
    "rules": [
        {
            "type": "required_status_checks",
            "parameters": {
                "required_status_checks": [{"context": "validate", "integration_id": 7}, {"context": "legacy"}]
            },
        }
    ],
}


@pytest.mark.parametrize(
    ("pages", "tag", "expected"),
    [
        # A check that two rulesets require is one, and one of another app is another.
        ([FOR_V1, FOR_ALL], "v1.2.3", [Check("legacy", None), Check("validate", 7), Check("validate", 15368)]),
        ([FOR_V1, FOR_ALL], "v2.0.0", [Check("legacy", None), Check("validate", 7)]),
        ([FOR_V1], "v2.0.0", []),
        ([], "v1.2.3", []),
        # What is not known is not taken for nothing required.
        ([FOR_V1, {"message": "x"}], "v1.2.3", Unanswered("a ruleset cannot be read")),
        ([None], "v1.2.3", Unanswered("a ruleset cannot be read")),
        (DOWN, "v1.2.3", DOWN),
    ],
)
def test_required_checks(pages, tag, expected):
    assert required_checks(pages, tag) == expected


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        (
            {
                "id": 7,
                "conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": ["refs/tags/v0.*"]}},
                "rules": [
                    {"type": "deletion"},
                    {
                        "type": "required_status_checks",
                        "parameters": {"required_status_checks": [{"context": "validate", "integration_id": 15368}]},
                    },
                    {
                        "type": "required_status_checks",
                        "parameters": {"required_status_checks": [{"context": "legacy"}]},
                    },
                ],
            },
            Ruleset(["refs/tags/v*"], ["refs/tags/v0.*"], [VALIDATE, LEGACY]),
        ),
        ({"rules": []}, Ruleset([], [], [])),
        ({"conditions": {"ref_name": {"include": None}}, "rules": []}, None),
        ({"conditions": {"ref_name": {"exclude": "x"}}, "rules": []}, None),
        ({"rules": [{"type": "deletion"}, {"type": "required_status_checks"}]}, None),
        ({"rules": None}, None),
        ({"message": "Not Found"}, None),
        (None, None),
    ],
)
def test_ruleset_of(page, expected):
    assert ruleset_of(page) == expected


@pytest.mark.parametrize(
    ("page", "key", "expected"),
    [
        ({"conditions": {"ref_name": {"include": ["a", "b"], "exclude": ["c"]}}}, "include", ["a", "b"]),
        ({"conditions": {"ref_name": {"include": ["a", "b"], "exclude": ["c"]}}}, "exclude", ["c"]),
        # GitHub documents the conditions and both lists as optional.
        ({"conditions": {"ref_name": {"include": ["a"]}}}, "exclude", []),
        ({"conditions": {}}, "include", []),
        ({"conditions": None}, "include", []),
        ({}, "include", []),
        ({"conditions": {"ref_name": {"include": None}}}, "include", None),
        ({"conditions": {"ref_name": {"include": "a"}}}, "include", None),
        ({"conditions": {"ref_name": {"include": ["a", 1]}}}, "include", None),
        (None, "include", []),
    ],
)
def test_patterns_of(page, key, expected):
    assert patterns_of(page, key) == expected


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        (
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [{"context": "validate", "integration_id": 15368}, {"context": "legacy"}],
                },
            },
            [VALIDATE, LEGACY],
        ),
        ({"type": "required_status_checks", "parameters": {"required_status_checks": []}}, []),
        ({"type": "required_deployments", "parameters": {"required_deployment_environments": ["production"]}}, []),
        ({"type": "deletion"}, []),
        (
            {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "legacy"}, {}]}},
            None,
        ),
        ({"type": "required_status_checks", "parameters": {"required_status_checks": None}}, None),
        ({"type": "required_status_checks"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_checks_of_rule(rule, expected):
    assert checks_of_rule(rule) == expected


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"context": "validate", "integration_id": 15368}, VALIDATE),
        ({"context": "legacy"}, LEGACY),
        ({"context": "legacy", "integration_id": None}, LEGACY),
        # Any app must not do where one is named.
        ({"context": "validate", "integration_id": "15368"}, None),
        ({"integration_id": 15368}, None),
        ({}, None),
        (None, None),
    ],
)
def test_check_of(item, expected):
    assert check_of(item) == expected


@pytest.mark.parametrize(
    ("ruleset", "ref", "expected"),
    [
        (Ruleset(["refs/tags/v*.*.*"], [], []), "refs/tags/v1.2.3", True),
        (Ruleset(["refs/tags/x", "~ALL"], ["refs/tags/v2.*"], []), "refs/tags/v1.2.3", True),
        (Ruleset(["~ALL"], ["refs/tags/x", "refs/tags/v1.*"], []), "refs/tags/v1.2.3", False),
        (Ruleset(["~ALL"], ["~ALL"], []), "refs/tags/v1.2.3", False),
        (Ruleset(["refs/tags/v2.*"], [], []), "refs/tags/v1.2.3", False),
        (Ruleset([], [], []), "refs/tags/v1.2.3", False),
    ],
)
def test_applies(ruleset, ref, expected):
    assert applies(ruleset, ref) is expected


@pytest.mark.parametrize(
    ("pattern", "ref", "expected"),
    [
        ("~ALL", "refs/tags/v1.2.3", True),
        ("refs/tags/v*.*.*", "refs/tags/v1.2.3", True),
        ("refs/tags/v1.2.3", "refs/tags/v1.2.3", True),
        ("refs/tags/v1.*", "refs/tags/v10.2.3", False),
        ("refs/tags/v[12].*", "refs/tags/v2.0.0", True),
        ("refs/tags/v?.0.0", "refs/tags/v2.0.0", True),
        ("refs/tags/V*", "refs/tags/v1.2.3", False),
        ("v*", "refs/tags/v1.2.3", False),
        ("~DEFAULT_BRANCH", "refs/tags/v1.2.3", False),
        ("", "refs/tags/v1.2.3", False),
        ("refs/tags/**/*", "refs/tags/v1.2.3", True),
        ("refs/*", "refs/tags/v1.2.3", False),
        ("*", "refs/tags/v1.2.3", False),
    ],
)
def test_matches(pattern, ref, expected):
    assert matches(pattern, ref) is expected


# Each expected value is what Ruby's File.fnmatch gives for the joined path
# with FNM_PATHNAME.
@pytest.mark.parametrize(
    ("patterns", "parts", "expected"),
    [
        (["refs", "tags", "v*"], ["refs", "tags", "v1"], True),
        (["refs", "*"], ["refs", "tags", "v1"], False),
        (["refs", "tags", "v1"], ["refs", "tags"], False),
        (["refs", "tags"], ["refs", "tags", "v1"], False),
        (["*"], ["v1"], True),
        (["**"], ["v1"], True),
        (["**"], ["tags", "v1"], False),
        (["**", "v1"], ["v1"], True),
        (["**", "v1"], ["refs", "tags", "v1"], True),
        (["**", "v2"], ["refs", "tags", "v1"], False),
        (["refs", "**", "*"], ["refs", "v1"], True),
        (["refs", "**", "*"], ["refs", "tags", "a", "v1"], True),
        (["refs", "**", "*"], ["heads", "v1"], False),
        (["refs", "**", "**", "v1"], ["refs", "tags", "v1"], True),
        (["refs", "**"], ["refs", "tags", "v1"], False),
        (["refs", "t**", "v1"], ["refs", "tags", "v1"], True),
        (["refs", "t**", "v1"], ["refs", "tags", "a", "v1"], False),
    ],
)
def test_parts_match(patterns, parts, expected):
    assert parts_match(patterns, parts) is expected


@pytest.mark.parametrize(
    ("repo", "sha", "required", "expected"),
    [
        ("o/r", "abc", [VALIDATE, Check("dco", 1)], ["repos/o/r/commits/abc/check-runs?per_page=100&filter=latest"]),
        (
            "o/r",
            "abc",
            [LEGACY, VALIDATE],
            [
                "repos/o/r/commits/abc/check-runs?per_page=100&filter=latest",
                "repos/o/r/commits/abc/status?per_page=100",
            ],
        ),
        ("o/r", "abc", [], []),
        ("o/r", "abc", DOWN, []),
    ],
)
def test_report_paths(repo, sha, required, expected):
    assert report_paths(repo, sha, required) == expected


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        (
            [
                {
                    "total_count": 2,
                    "check_runs": [
                        {
                            "id": 1,
                            "name": "validate",
                            "app": {"id": 15368},
                            "status": "queued",
                            "conclusion": None,
                            "html_url": "https://run/1",
                        }
                    ],
                },
                {
                    "total_count": 2,
                    "check_runs": [
                        {
                            "id": 3,
                            "name": "dco",
                            "app": None,
                            "status": "completed",
                            "conclusion": "success",
                            "html_url": None,
                        }
                    ],
                },
                {"state": "success", "statuses": [{"id": 4, "context": "legacy", "state": "success"}]},
            ],
            [
                Report("run", 1, "validate", 15368, "pending", "https://run/1"),
                Report("run", 3, "dco", None, "success", ""),
                Report("status", 4, "legacy", None, "success", ""),
            ],
        ),
        ([{"total_count": 0, "check_runs": []}, {"state": "pending", "statuses": []}], []),
        ([], []),
        # The one that cannot be read might be the newest.
        ([{"check_runs": [{"id": 1, "name": "v", "status": "queued"}, {"id": 2, "name": "v"}]}], None),
        ([{"statuses": [None]}], None),
        ([{"check_runs": None}], None),
        ([{"message": "x"}], None),
        ([None], None),
    ],
)
def test_reports_of(pages, expected):
    assert reports_of(pages) == expected


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        # Every status GitHub documents but "completed" is before the end.
        (
            {"id": 1, "name": "v", "app": {"id": 2}, "status": "queued", "conclusion": None, "html_url": "u"},
            Report("run", 1, "v", 2, "pending", "u"),
        ),
        (
            {"id": 1, "name": "v", "app": {"id": 2}, "status": "in_progress", "conclusion": None, "html_url": "u"},
            Report("run", 1, "v", 2, "pending", "u"),
        ),
        (
            {"id": 1, "name": "v", "app": {"id": 2}, "status": "waiting", "conclusion": None, "html_url": "u"},
            Report("run", 1, "v", 2, "pending", "u"),
        ),
        (
            {"id": 1, "name": "v", "app": {"id": 2}, "status": "completed", "conclusion": "success", "html_url": "u"},
            Report("run", 1, "v", 2, "success", "u"),
        ),
        (
            {"id": 1, "name": "v", "app": {"id": 2}, "status": "completed", "conclusion": "timed_out", "html_url": "u"},
            Report("run", 1, "v", 2, "timed_out", "u"),
        ),
        # Completed without a conclusion is not known to have passed.
        (
            {"id": 1, "name": "v", "app": {"id": 2}, "status": "completed", "conclusion": None, "html_url": "u"},
            Report("run", 1, "v", 2, "None", "u"),
        ),
        # The app and the link can be null.
        (
            {"id": 1, "name": "v", "app": None, "status": "completed", "conclusion": "failure", "html_url": None},
            Report("run", 1, "v", None, "failure", ""),
        ),
        ({"id": 1, "name": "v"}, None),
        ({"id": None, "name": "v", "status": "queued"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_run_report(item, expected):
    assert run_report(item) == expected


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"app": {"id": 15368, "slug": "github-actions"}}, 15368),
        ({"app": None}, None),
        ({"app": {}}, None),
        ({}, None),
        (None, None),
    ],
)
def test_app_of(item, expected):
    assert app_of(item) == expected


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            {"id": 1, "context": "legacy", "state": "failure", "target_url": "u"},
            Report("status", 1, "legacy", None, "failure", "u"),
        ),
        (
            {"id": 1, "context": "legacy", "state": "pending", "target_url": None},
            Report("status", 1, "legacy", None, "pending", ""),
        ),
        ({"id": 1, "context": "legacy", "state": "success"}, Report("status", 1, "legacy", None, "success", "")),
        ({"id": 1, "context": "legacy"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_status_report(item, expected):
    assert status_report(item) == expected


@pytest.mark.parametrize(
    ("check", "reports", "expected"),
    [
        (
            VALIDATE,
            [Report("run", 1, "validate", 15368, "success", "")],
            Report("run", 1, "validate", 15368, "success", ""),
        ),
        # Of a rerun the newest counts, wherever it is in the list.
        (
            VALIDATE,
            [
                Report("run", 1, "validate", 15368, "failure", ""),
                Report("run", 3, "validate", 15368, "pending", ""),
                Report("run", 2, "validate", 15368, "success", ""),
            ],
            Report("run", 3, "validate", 15368, "pending", ""),
        ),
        (
            LEGACY,
            [Report("status", 2, "legacy", None, "success", ""), Report("status", 1, "legacy", None, "failure", "")],
            Report("status", 2, "legacy", None, "success", ""),
        ),
        # A run of another app or another name does not.
        (
            VALIDATE,
            [Report("run", 1, "validate", 999, "success", ""), Report("run", 2, "Validate", 15368, "success", "")],
            None,
        ),
        (VALIDATE, [Report("run", 1, "validate", None, "success", "")], None),
        (
            LEGACY,
            [Report("run", 1, "legacy", 999, "success", ""), Report("status", 3, "x", None, "failure", "")],
            Report("run", 1, "legacy", 999, "success", ""),
        ),
        (LEGACY, [Report("run", 1, "legacy", None, "success", "")], Report("run", 1, "legacy", None, "success", "")),
        # A check run counts before a status, though it is older.
        (
            LEGACY,
            [Report("run", 1, "legacy", 7, "failure", ""), Report("status", 9, "legacy", None, "success", "")],
            Report("run", 1, "legacy", 7, "failure", ""),
        ),
        (
            VALIDATE,
            [Report("run", 1, "validate", 999, "failure", ""), Report("status", 2, "validate", None, "success", "")],
            Report("status", 2, "validate", None, "success", ""),
        ),
        (VALIDATE, [], None),
    ],
)
def test_newest_report(check, reports, expected):
    assert newest_report(check, reports) == expected


@pytest.mark.parametrize(
    ("name", "report", "expected"),
    [
        # GitHub lets these three satisfy a required check.
        ("v", Report("run", 1, "v", 1, "success", "u"), Standing("passed", "v")),
        ("v", Report("run", 1, "v", 1, "neutral", "u"), Standing("passed", "v")),
        ("v", Report("run", 1, "v", 1, "skipped", "u"), Standing("passed", "v")),
        ("v", Report("run", 1, "v", 1, "failure", "u"), Standing("failed", "v (failure): u")),
        ("v", Report("run", 1, "v", 1, "cancelled", "u"), Standing("failed", "v (cancelled): u")),
        ("v", Report("run", 1, "v", 1, "timed_out", "u"), Standing("failed", "v (timed_out): u")),
        ("v", Report("run", 1, "v", 1, "action_required", "u"), Standing("failed", "v (action_required): u")),
        ("v", Report("run", 1, "v", 1, "stale", "u"), Standing("failed", "v (stale): u")),
        ("v", Report("run", 1, "v", 1, "startup_failure", "u"), Standing("failed", "v (startup_failure): u")),
        ("v", Report("status", 1, "v", None, "error", ""), Standing("failed", "v (error): ")),
        ("v", Report("run", 1, "v", 1, "None", "u"), Standing("failed", "v (None): u")),
        ("v", Report("run", 1, "v", 1, "pending", "u"), Standing("pending", "v: u")),
        ("v", None, Standing("pending", "v (not reported yet)")),
    ],
)
def test_standing(name, report, expected):
    assert standing(name, report) == expected


@pytest.mark.parametrize(
    ("required", "pages", "expected"),
    [
        (
            [LEGACY, Check("lint", 15368), Check("test", 15368), VALIDATE],
            [
                {
                    "check_runs": [
                        {
                            "id": 1,
                            "name": "validate",
                            "app": {"id": 15368},
                            "status": "completed",
                            "conclusion": "skipped",
                            "html_url": "https://run/1",
                        },
                        {
                            "id": 2,
                            "name": "lint",
                            "app": {"id": 15368},
                            "status": "in_progress",
                            "conclusion": None,
                            "html_url": "https://run/2",
                        },
                        {
                            "id": 3,
                            "name": "other",
                            "app": {"id": 15368},
                            "status": "completed",
                            "conclusion": "failure",
                            "html_url": "https://run/3",
                        },
                    ]
                },
                {"statuses": [{"id": 1, "context": "legacy", "state": "error", "target_url": "https://status/1"}]},
            ],
            Sorted(
                ["validate"], ["lint: https://run/2", "test (not reported yet)"], ["legacy (error): https://status/1"]
            ),
        ),
        ([], [], Sorted([], [], [])),
        ([VALIDATE], [], Sorted([], ["validate (not reported yet)"], [])),
        # Nothing passes while GitHub does not answer.
        (
            [VALIDATE],
            [{"message": "x"}],
            Sorted([], ["GitHub did not answer: the reports of the checks cannot be read"], []),
        ),
        ([VALIDATE], DOWN, Sorted([], ["GitHub did not answer: HTTP 503"], [])),
        (DOWN, [], Sorted([], ["GitHub did not answer: HTTP 503"], [])),
        (DOWN, Unanswered("later"), Sorted([], ["GitHub did not answer: HTTP 503"], [])),
    ],
)
def test_sort_checks(required, pages, expected):
    assert sort_checks(required, pages) == expected


@pytest.mark.parametrize(("answer", "expected"), [(DOWN, Sorted([], ["GitHub did not answer: HTTP 503"], []))])
def test_unanswered(answer, expected):
    assert unanswered(answer) == expected


@pytest.mark.parametrize(
    ("tag", "checks", "seconds_left", "expected"),
    [
        (
            "v1.2.3",
            Sorted(["dco", "validate"], [], []),
            600.0,
            Step("ready", "All required CI checks passed (dco, validate); ready to create the tag."),
        ),
        ("v1.2.3", Sorted([], [], []), 600.0, Step("ready", "No required status checks configured for v1.2.3.")),
        # What passed at the last look counts, though the time is up.
        (
            "v1.2.3",
            Sorted(["validate"], [], []),
            -5.0,
            Step("ready", "All required CI checks passed (validate); ready to create the tag."),
        ),
        (
            "v1.2.3",
            Sorted(["dco"], ["a: u", "b (not reported yet)"], []),
            0.1,
            Step("wait", "Waiting for required CI:\na: u\nb (not reported yet)"),
        ),
        (
            "v1.2.3",
            Sorted(["dco"], ["a: u"], []),
            0.0,
            Step(
                "stop", "Timed out waiting for required CI; no tag was created. Rerun after these checks finish:\na: u"
            ),
        ),
        # A failure is final, so the rest is not waited for.
        (
            "v1.2.3",
            Sorted(["dco"], ["a: u"], ["b (failure): u", "c (stale): u"]),
            600.0,
            Step("stop", "Required CI failed; no tag was created:\nb (failure): u\nc (stale): u"),
        ),
        (
            "v1.2.3",
            Sorted([], ["a: u"], ["b (failure): u"]),
            -5.0,
            Step("stop", "Required CI failed; no tag was created:\nb (failure): u"),
        ),
    ],
)
def test_next_step(tag, checks, seconds_left, expected):
    assert next_step(tag, checks, seconds_left) == expected
