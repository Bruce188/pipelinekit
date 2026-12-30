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


def test_probe_catches_a_merge_without_a_secret_scan(kit):
    path = kit["home"] / "git-hooks" / "pre-merge-commit"
    path.write_text(path.read_text().replace("merge_scan pre-merge-commit", "true"))
    rc, out = check(kit, "--no-remote")
    assert rc != 0
    assert "pre-merge-commit: a secret gave 'accept'" in out
