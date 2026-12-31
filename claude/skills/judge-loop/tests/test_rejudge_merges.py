"""Re-judge merges whose resolutions can be invisible in a remerge diff."""

import pytest


def gitlink(sb, commit):
    (sb.root / "lib").mkdir(exist_ok=True)
    sb.git("update-index", "--add", "--cacheinfo", f"160000,{commit},lib")


def rejudged(sb):
    run = sb.run("start", "build")
    assert run.code == 0, run
    assert "Re-judge: 1 merge with changes of its own since" in run.out
    assert sb.state("build.1")["outcome"] == "done"


@pytest.mark.parametrize(
    "kind", ["binary", "modify/delete", "rename/delete", "rename/rename", "submodule"]
)
def test_conflict_kept_ours(sb, kind):
    branch = sb.branch()
    if kind == "binary":
        sb.write("data.bin", b"ours\0")
    elif kind == "modify/delete":
        sb.write("README.md", "changed\n")
    elif kind.startswith("rename"):
        sb.git("mv", "README.md", "ours.md")
    else:
        gitlink(sb, sb.head())
        sb.git("commit", "-qm", "feat: add library")
    sb.start_build()
    assert sb.judge(dict.fromkeys(sb.state()["panel"], 10)).code == 0

    sb.git("checkout", "-q", "main")
    if kind == "binary":
        sb.write("data.bin", b"theirs\0")
        sb.git("add", "data.bin")
    elif kind.endswith("/delete"):
        sb.git("rm", "README.md")
    elif kind == "rename/rename":
        sb.git("mv", "README.md", "theirs.md")
    else:
        gitlink(sb, sb.git("rev-parse", branch))
    sb.git("commit", "-qm", "feat: change base")
    sb.git("push", "-q", "origin", "main")
    sb.git("checkout", "-q", branch)
    sb.git("merge", "--no-edit", "main", check=False)
    assert sb.git("ls-files", "-u")
    sb.git("read-tree", "--reset", "-u", "HEAD")
    sb.git("commit", "-qm", "fix: keep branch version")
    rejudged(sb)


@pytest.mark.parametrize("hidden", [False, True])
def test_submodule_added_during_merge(sb, hidden):
    sb.start_build()
    assert sb.judge(dict.fromkeys(sb.state()["panel"], 10)).code == 0
    sb.on_base("base.txt", "base\n")
    sb.git("merge", "--no-commit", "main")
    gitlink(sb, sb.head())
    sb.git("commit", "-qm", "feat: add library during merge")
    if hidden:
        sb.git("config", "diff.ignoreSubmodules", "all")
    rejudged(sb)
