"""The live probe checks a file already present in the incoming tree."""

from check_fixtures import check


def test_probe_catches_a_hook_that_accepts_oversized_incoming_files(kit):
    path = kit["home"] / "git-hooks" / "pre-merge-commit"
    original = path.rename(path.with_suffix(".original"))
    path.write_text(r"""#!/bin/sh
for head in $(env | sed -n 's/^GITHEAD_\([a-f0-9]*\)=.*/\1/p'); do
    if git cat-file -e "$head:kit-probe-big.txt"; then exit 0; fi
done
exec "$0.original"
""")
    path.chmod(0o755)
    assert original.is_file()
    rc, out = check(kit, "--no-remote")
    assert rc != 0
    assert "pre-merge-commit: a file over the size limit gave 'accept'" in out


def test_git_hook_timeouts_include_empty_index_and_messages(kit, monkeypatch):
    import check_core as core

    monkeypatch.setenv("HOME", kit["env"]["HOME"])
    monkeypatch.setattr(core, "SIZE_PROBE_TIMEOUT", 0)
    c = core.Check(str(kit["home"]), quick=False)
    core.probe(c)
    failures = [i["msg"] for i in c.items if i["level"] == "fail"]
    for name, label in (
        ("pre-commit", "nothing staged"),
        ("pre-merge-commit", "nothing staged"),
        ("commit-msg", "a conventional message"),
        ("commit-msg", "a non-conventional message"),
    ):
        assert f"{name} timed out after 0 seconds with {label}" in failures


def test_git_hook_startup_failures_are_not_timeouts(kit):
    folder = kit["home"] / "git-hooks"
    (folder / "pre-commit").write_bytes(b"#!/bin/sh\r\n")
    (folder / "commit-msg").write_text("#!/nonexistent/interpreter\n")
    rc, out = check(kit, "--no-remote")
    assert rc == 1, out
    assert "commit-msg does not start (CRLF line endings, or no interpreter?)" in out
    assert "pre-commit does not start (CRLF line endings)" in out
