"""Regression cases for Astra's I/O boundaries."""

from test_astra import box, build, git  # noqa: F401

ASCII = dict(
    LC_ALL="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii", PYTHONCOERCECLOCALE="0"
)


def test_accented_commit(box):  # noqa: F811
    script = 'write("done", "ok")\nmsg("fix: caf\\u00e9")'
    code, out = build(box, mode="none", FAKE_SCRIPT=script, **ASCII)
    assert code == 0, out
    assert git(box["wt"], "log", "-1", "--format=%s") == "fix: café"
