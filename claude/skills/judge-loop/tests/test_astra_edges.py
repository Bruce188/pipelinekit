"""Regression cases for held edits and worktree recovery."""

import pytest
from test_astra import box, build, git  # noqa: F401


@pytest.mark.parametrize("folder", [".github", ".claude"])
@pytest.mark.parametrize("setup", ["new", "changed", "nested", "checkout"])
def test_crlf(box, folder, setup):  # noqa: F811
    wt = box["wt"]
    name = folder + "/a.x"
    attrs = folder + "/.gitattributes" if setup == "nested" else ".gitattributes"
    if setup == "changed":
        (wt / attrs).write_text("* text eol=lf\n")
        git(wt, "add", attrs)
        git(wt, "commit", "-qm", "test: set LF")
    data = b"hi\r\nyou\r\n"
    script = f"write({name!r}, {data.decode()!r})"
    if setup == "checkout":
        git(wt, "config", "core.autocrlf", "true")
    else:
        script = f'write({attrs!r}, "* text eol=crlf\\n")\n' + script
    code, out = build(box, FAKE_SCRIPT=script)
    if code == 0:
        git(wt, "apply", str(next((wt / ".astra").glob("held-*.patch"))))
    else:
        assert setup != "checkout" and code == 5 and name in out, out
    assert (wt / name).read_bytes() == data
