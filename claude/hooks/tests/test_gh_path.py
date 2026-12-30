"""gh api paths written another way: %-encoded, doubled slashes, /./ and /../.

GitHub reads `git%2Frefs` as `git/refs`, so ghguard.py and mergeguard.py read
an endpoint through one function, ghguard.path_of()."""

import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS))
import ghguard  # noqa: E402

R = "repos/o/r"
WRITES = [
    (f"{R}/contents/../pulls/5/merge", "gh.pr-merge"),
    (f"{R}/x/%2e%2e/pulls/5/merge", "gh.pr-merge"),
    (f"{R}/pulls/5%252Fmerge", "gh.pr-merge"),
    (f"{R}/git%2Frefs/heads/main", "gh.refs-write"),
    (f"{R}/git%2frefs%2Fheads%2Fmain", "gh.refs-write"),
    (f"{R}/git//refs/heads/main", "gh.refs-write"),
    (f"{R}/git/./refs/heads/main", "gh.refs-write"),
    (f"{R}/git/x/../refs/heads/main", "gh.refs-write"),
    (f"{R}/git/x/%2E%2E/refs/heads/main", "gh.refs-write"),
    (f"{R}/x%3Fy/../git/refs/heads/main", "gh.refs-write"),
    (f"{R}/x%23y/../git/refs/heads/main", "gh.refs-write"),
    (f"//{R}/%67it/re%66s/heads/main?a=b", "gh.refs-write"),
    (f"{R}/git%252Frefs/heads/main", "gh.refs-write"),
    (f"https://api.github.com//{R}/git%2Frefs/heads/main", "gh.refs-write"),
    (f"{R}/%72ulesets/1", "gh.ruleset-write"),
    (f"{R}/RULE%53ets/1", "gh.ruleset-write"),
    ("orgs/o//%72ulesets", "gh.ruleset-write"),
    (f"{R}/branches/main/%70rotection", "gh.protection-write"),
    (f"{R}/branches%2Fmain%2Fprotection", "gh.protection-write"),
    (f"{R}/branches//main//protection/enforce_admins", "gh.protection-write"),
    # contents/ is left out only as the API path of a file
    (f"{R}/contents/../rulesets/1", "gh.ruleset-write"),
    (f"{R}/contents/%2E%2E/git/refs/heads/main", "gh.refs-write"),
    (f"{R}/contents%252F..%252Frulesets/1", "gh.ruleset-write"),
    (f"{R}/CONTENTS/x//../../RuleSets/1", "gh.ruleset-write"),
    (f"{R}/git/refs/heads/contents/x", "gh.refs-write"),
    (f"{R}/branches/contents/x/protection", "gh.protection-write"),
    ("orgs/contents/rulesets/1", "gh.ruleset-write"),
    (f"{R}/pulls/5%2Fmerge", "gh.pr-merge"),
    (f"{R}/x%3Fy/../pulls/5/merge", "gh.pr-merge"),
]
OTHERS = [
    f"{R}/issues/5/comments",
    f"{R}/contents/docs%2Frulesets.md",
    f"{R}/issues/5/comments?ref=git%2Frefs",
    # a file whose path reads like a ref, a ruleset or branch protection
    f"{R}/contents/.github/rulesets/main.json",
    f"{R}/contents/%72ulesets",
    f"/{R}//contents/docs/git/refs/x.md",
    f"{R}/contents/branches/main/protection",
    "repos/{owner}/{repo}/contents/rulesets/main.json",
    "repositories/12/contents/rulesets/main.json",
    f"https://api.github.com/{R}/contents/rulesets/main.json",
    f"{R}/labels/50%25",
    f"{R}/pulls/5/requested_reviewers",
]


@pytest.mark.parametrize("path,want", WRITES)
def test_a_write_to_a_path_written_another_way_is_refused(
    path, want, tmp_path, guard_verdict
):
    assert guard_verdict(f"gh api -X PATCH '{path}'", tmp_path) == "block " + want
    assert guard_verdict(f"gh api '{path}' -f a=b", tmp_path) == "block " + want


@pytest.mark.parametrize("path", [p for p, r in WRITES if r != "gh.pr-merge"])
def test_a_read_of_the_same_path_passes(path, tmp_path, guard_verdict):
    assert guard_verdict(f"gh api '{path}'", tmp_path) == "allow"
    assert guard_verdict(f"gh api -X GET '{path}' -f per_page=5", tmp_path) == "allow"


@pytest.mark.parametrize("path", OTHERS)
def test_a_write_elsewhere_passes(path, tmp_path, guard_verdict):
    fields = "branch=feat" if "/contents/" in path else "a=b"
    assert guard_verdict(f"gh api -X POST '{path}' -f {fields}", tmp_path) == "allow"


def test_an_encoded_graphql_endpoint_is_read_as_graphql(tmp_path, guard_verdict):
    query = "query='mutation { deleteRef(input: {refId: 1}) { x } }'"
    assert (
        guard_verdict(f"gh api graph%71l -f {query}", tmp_path) == "block gh.refs-write"
    )


def test_path_of():
    assert ghguard.path_of("https://h/api/v3//a/./b%2Fc/?q=1#x") == "a/b/c"
    assert ghguard.path_of("") == ""
