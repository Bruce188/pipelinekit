"""The kit report names the Git config helper and explains its absence."""

from check_fixtures import check


def test_gitconfig_helper(kit):
    rc, out = check(kit, "--quick", "--verbose")
    assert rc == 0, out
    assert "[pass] hook helper: gitconfigguard.py" in out

    (kit["home"] / "hooks" / "gitconfigguard.py").unlink()
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    assert (
        "[fail] hook helper missing: gitconfigguard.py "
        "(bash-guard.py cannot start, so the commands it checks are refused, "
        "and commits and merges are not checked against the never-stage list)"
    ) in out
