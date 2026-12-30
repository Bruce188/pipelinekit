"""pr_merge_guard.py: pre-push refuses a push that would close an open PR as merged.

GitHub marks a pull request as merged once its base branch holds its head
commit. The guard asks gh for the open pull requests into each pushed branch
and refuses when the new tip holds one's head; it lets the push through, and
says so, when gh is missing, fails or does not answer.
"""

import importlib.util
import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "pr_merge_guard", HOOKS / "pr_merge_guard.py"
)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

URL = "git@github.com:acme/widgets.git"
ZERO = "0" * 40

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys, time
d = os.environ["FAKE_GH_DIR"]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
with open(os.path.join(d, "env.jsonl"), "a") as f:
    f.write(json.dumps(os.environ.get("GH_HOST")) + "\n")
m = os.path.join(d, "mode")
mode = open(m).read().strip() if os.path.exists(m) else ""
args = sys.argv[1:]
base = args[args.index("--base") + 1]
if mode in ("fail", "fail:" + base):
    sys.exit("error connecting to api.github.com")
if mode == "escape":
    sys.stderr.write("\x1b[31merror\x07 \x9b2J\n")
    sys.exit(1)
if mode == "slow":
    time.sleep(10)
if mode == "garbage":
    print("not json")
    sys.exit()
prs = json.load(open(os.path.join(d, "prs.json")))
limit = int(args[args.index("--limit") + 1])
print(json.dumps(prs.get(base, [])[:limit]))
"""

FAKE_SSH = r"""#!/usr/bin/env python3
import json, os, sys
if sys.argv[1:2] != ["-G"]:
    sys.exit("fake ssh: only -G")
d = os.environ["FAKE_GH_DIR"]
host = sys.argv[2]
p = os.path.join(d, "ssh.json")
names = json.load(open(p)) if os.path.exists(p) else {}
print("user git")
print("hostname " + names.get(host, host))
print("port 22")
"""


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "ssh").write_text(FAKE_SSH)
    (bin_dir / "ssh").chmod(0o755)
    ghd = tmp_path / "gh"
    ghd.mkdir()
    (ghd / "prs.json").write_text("{}")
    state = tmp_path / "state"
    for key, value in {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@e",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@e",
        "FAKE_GH_DIR": str(ghd),
        "PIPELINEKIT_STATE_DIR": str(state),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("ALLOW_PR_MERGE_PUSH", raising=False)
    monkeypatch.delenv("GH_HOST", raising=False)
    monkeypatch.delenv("PIPELINEKIT_LOG", raising=False)
    work = tmp_path / "work"
    git(tmp_path, "init", "-q", "-b", "feat/base", str(work))
    for name in ("one", "two"):
        Path(work, name).write_text(name)
        git(work, "add", name)
        git(work, "commit", "-q", "-m", f"feat: {name}")
    monkeypatch.chdir(work)
    r = type("Repo", (), {})()
    r.work, r.gh, r.state = work, ghd, state
    r.base = git(work, "rev-parse", "HEAD~1")
    r.top = git(work, "rev-parse", "HEAD")
    r.prs = lambda prs: (ghd / "prs.json").write_text(json.dumps(prs))
    r.mode = lambda mode: (ghd / "mode").write_text(mode)
    r.ssh = lambda names: (ghd / "ssh.json").write_text(json.dumps(names))
    r.env = lambda: [
        json.loads(x) for x in (ghd / "env.jsonl").read_text().splitlines()
    ]
    r.calls = lambda: (
        [json.loads(x) for x in (ghd / "calls.jsonl").read_text().splitlines()]
        if (ghd / "calls.jsonl").exists()
        else []
    )
    r.events = lambda: (
        [json.loads(x) for x in (state / "events.jsonl").read_text().splitlines()]
        if (state / "events.jsonl").exists()
        else []
    )
    return r


def push(capsys, lines, url=URL):
    rc = guard.main(["origin", url], "".join(line + "\n" for line in lines))
    out = capsys.readouterr()
    return rc, out.out + out.err


def ref(branch, sha, rref=None):
    return f"refs/heads/{branch} {sha} {rref or 'refs/heads/' + branch} {ZERO}"


def open_pr(number, head, sha):
    return {"number": number, "headRefName": head, "headRefOid": sha}


@pytest.mark.parametrize(
    "url, want",
    [
        ("git@github.com:acme/widgets.git", "github.com/acme/widgets"),
        ("https://github.com/acme/widgets.git", "github.com/acme/widgets"),
        ("https://github.com/acme/widgets", "github.com/acme/widgets"),
        ("https://user:secret@github.com/acme/widgets.git", "github.com/acme/widgets"),
        ("ssh://git@github.com/acme/widgets.git", "github.com/acme/widgets"),
        ("ssh://git@ssh.github.com:443/acme/widgets.git", "github.com/acme/widgets"),
        ("github.com:acme/widgets", "github.com/acme/widgets"),
        ("https://gitlab.com/acme/widgets.git", ""),
        ("git@gitlab.com:acme/widgets.git", ""),
        ("/srv/git/widgets.git", ""),
        ("../widgets.git", ""),
        ("file:///srv/git/github.com/acme/widgets.git", ""),
        ("https://github.com/acme", ""),
        ("https://github.com/acme/widgets/extra", ""),
        ("https://github.com/../..", ""),
        ("", ""),
    ],
)
def test_github_repo_of_a_remote_url(url, want):
    assert guard.github_repo(url) == want


def test_an_enterprise_host_named_in_gh_host_counts():
    assert guard.github_repo("git@ghe.example.com:acme/w.git", "ghe.example.com") == (
        "ghe.example.com/acme/w"
    )
    assert guard.github_repo("git@ghe.example.com:acme/w.git", "") == ""


def test_only_branch_updates_are_checked():
    text = "\n".join(
        [
            ref("feat/a", "a" * 40),
            f"refs/tags/v1 {'b' * 40} refs/tags/v1 {ZERO}",
            f"(delete) {ZERO} refs/heads/gone {'c' * 40}",
            "garbage",
        ]
    )
    assert guard.pushed(text) == [("feat/a", "a" * 40)]


def test_refuses_a_push_whose_tip_holds_an_open_pull_requests_head(repo, capsys):
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == guard.REFUSE
    assert "#7" in out and "feat/top" in out and "feat/base" in out
    assert "[pre-push.pr-merged-by-push]" in out
    assert "ALLOW_PR_MERGE_PUSH=1" in out
    assert "undo the merge on feat/base (git branch -f feat/base origin/" in out
    script = shlex.quote(str(HOOKS.parent / "skills/ship/ship_stack.py"))
    assert f"python3 {script} update feat/top" in out
    call = repo.calls()[0]
    assert call[:2] == ["pr", "list"]
    assert call[call.index("--repo") + 1] == "github.com/acme/widgets"
    assert call[call.index("--state") + 1] == "open"
    events = repo.events()
    assert [(e["kind"], e["rule"]) for e in events] == [
        ("block", "pre-push.pr-merged-by-push")
    ]


@pytest.mark.parametrize("folder", [".claude", "another kit"])
def test_refusal_names_the_kit_folder_of_the_hook(repo, capsys, monkeypatch, folder):
    monkeypatch.setenv("HOME", str(repo.work))
    kit = repo.work / folder
    monkeypatch.setattr(guard, "__file__", str(kit / "hooks/pr_merge_guard.py"))
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == guard.REFUSE
    script = "~/.claude/skills/ship/ship_stack.py"
    if folder != ".claude":
        script = f"'{kit}/skills/ship/ship_stack.py'"
    assert f"python3 {script} update feat/top" in out


def test_the_head_ahead_of_the_tip_is_allowed(repo, capsys):
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.base)])
    assert rc == 0
    assert out == ""


def test_a_push_to_another_name_checks_the_remote_branch(repo, capsys):
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/top", repo.top, "refs/heads/feat/base")])
    assert rc == guard.REFUSE
    assert "#7" in out


def test_no_open_pull_request_allows(repo, capsys):
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == 0
    assert out == ""
    assert len(repo.calls()) == 1


def test_a_head_commit_that_is_not_here_allows(repo, capsys):
    repo.prs(
        {"feat/base": [open_pr(7, "feat/top", "d" * 40), open_pr(8, "x", "not-a-sha")]}
    )
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == 0
    assert out == ""


def test_a_remote_that_is_not_github_is_not_checked(repo, capsys):
    rc, out = push(capsys, [ref("feat/base", repo.top)], url="/srv/git/w.git")
    assert rc == 0 and out == ""
    assert repo.calls() == []


def test_a_rewritten_github_remote_is_named_without_printing_urls(repo, capsys):
    git(repo.work, "remote", "add", "origin", URL)
    mirror = "https://user:secret@mirror.example/"
    git(repo.work, "config", f"url.{mirror}.insteadOf", "git@github.com:")
    rewritten = git(repo.work, "remote", "get-url", "--push", "origin")
    rc, out = push(capsys, [ref("feat/base", repo.top)], url=rewritten)
    assert rc == 0 and repo.calls() == []
    assert "check skipped" in out and "origin" in out and "insteadOf" in out
    assert "secret" not in out and not repo.events()


def test_a_configured_non_github_push_url_is_quiet(repo, capsys):
    git(repo.work, "remote", "add", "origin", URL)
    mirror = "https://mirror.example/acme/widgets"
    git(repo.work, "remote", "set-url", "--push", "origin", mirror)
    rc, out = push(capsys, [ref("feat/base", repo.top)], url=mirror)
    assert rc == 0 and out == "" and repo.calls() == []


def test_deletions_and_tags_do_not_ask_gh(repo, capsys):
    rc, out = push(
        capsys,
        [
            f"(delete) {ZERO} refs/heads/feat/base {repo.top}",
            f"refs/tags/v1 {repo.top} refs/tags/v1 {ZERO}",
        ],
    )
    assert rc == 0 and out == ""
    assert repo.calls() == []


@pytest.mark.parametrize(
    "mode, said",
    [
        ("fail", "gh failed: error connecting"),
        ("garbage", "could not read"),
        ("slow", "no answer within 1 s"),
    ],
)
def test_gh_failing_lets_the_push_through_and_says_so(
    repo, capsys, monkeypatch, mode, said
):
    monkeypatch.setattr(guard, "TIMEOUT", 1)
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    repo.mode(mode)
    branches = ("feat/base", "feat/other", "feat/third")
    rc, out = push(capsys, [ref(b, repo.top) for b in branches])
    assert rc == 0
    assert said in out
    # Ask for every branch and group identical failures on one line.
    assert out.count("check skipped") == 1
    assert "(feat/base, feat/other, feat/third not checked)" in out
    assert len(repo.calls()) == len(branches)
    assert [(e["kind"], e["rule"]) for e in repo.events()] == [
        ("error", "pre-push.pr-check-skipped")
    ]


def test_control_characters_from_gh_are_not_printed_or_logged(repo, capsys):
    repo.mode("escape")
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == 0
    assert "check skipped: gh failed: ?[31merror?" in out
    logged = (repo.state / "events.jsonl").read_text()
    assert [(e["kind"], e["rule"]) for e in repo.events()] == [
        ("error", "pre-push.pr-check-skipped")
    ]
    for bad in ("\x1b", "\x07", "\x9b"):
        assert bad not in out
        assert bad not in "".join(e["reason"] for e in repo.events())
    assert "\\u001b" not in logged


def test_a_failed_lookup_does_not_hide_a_later_hit(repo, capsys):
    repo.mode("fail:feat/other")
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/other", repo.top), ref("feat/base", repo.top)])
    assert rc == guard.REFUSE
    assert "(feat/other not checked)" in out and "the push goes on" not in out
    assert "#7" in out and "[pre-push.pr-merged-by-push]" in out


def test_a_hit_still_refuses_when_a_later_branch_cannot_be_checked(repo, capsys):
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    repo.mode("fail:feat/other")
    rc, out = push(capsys, [ref("feat/base", repo.top), ref("feat/other", repo.top)])
    assert rc == guard.REFUSE
    assert "#7" in out and "[pre-push.pr-merged-by-push]" in out
    assert out.count("check skipped") == 1 and "feat/other" in out
    assert [(e["kind"], e["rule"]) for e in repo.events()] == [
        ("error", "pre-push.pr-check-skipped"),
        ("block", "pre-push.pr-merged-by-push"),
    ]


def test_the_override_still_lets_a_hit_through_past_a_skipped_branch(
    repo, capsys, monkeypatch
):
    monkeypatch.setenv("ALLOW_PR_MERGE_PUSH", "1")
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    repo.mode("fail:feat/other")
    rc, out = push(capsys, [ref("feat/base", repo.top), ref("feat/other", repo.top)])
    assert rc == 0
    assert "#7" in out and out.count("check skipped") == 1
    assert [(e["kind"], e["rule"]) for e in repo.events()] == [
        ("error", "pre-push.pr-check-skipped"),
        ("override", "pre-push.allow-pr-merge"),
    ]


def test_gh_missing_lets_the_push_through_and_says_so(repo, capsys, monkeypatch):
    monkeypatch.setenv("PATH", str(repo.work / "no-such-dir"))
    rc, out = push(capsys, [ref("feat/base", repo.top), ref("feat/other", repo.top)])
    assert rc == 0
    assert "check skipped: gh is not installed" in out
    assert out.count("check skipped") == 1 and "feat/base, feat/other" in out
    assert repo.events() == []


def test_a_crash_in_the_guard_fails_open(repo, capsys, monkeypatch):
    def boom(*_):
        raise RuntimeError("bug")

    monkeypatch.setattr(guard, "open_prs", boom)
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == 0
    assert "check skipped: the check itself failed (RuntimeError)" in out
    assert [(e["kind"], e["rule"]) for e in repo.events()] == [
        ("error", "pre-push.pr-check-skipped")
    ]


def test_the_override_lets_it_through_and_is_logged(repo, capsys, monkeypatch):
    monkeypatch.setenv("ALLOW_PR_MERGE_PUSH", "1")
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == 0
    assert "#7" in out
    assert [(e["kind"], e["rule"]) for e in repo.events()] == [
        ("override", "pre-push.allow-pr-merge")
    ]


def test_names_from_github_are_printed_as_plain_text(repo, capsys):
    repo.prs({"feat/base": [open_pr(7, "x\x1b[31m;$(rm -rf ~)", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == guard.REFUSE
    assert "\x1b" not in out and "$(" not in out


def test_gh_host_does_not_redirect_a_github_com_remote(repo, capsys, monkeypatch):
    monkeypatch.setenv("GH_HOST", "ghe.example.com")
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, _ = push(capsys, [ref("feat/base", repo.top)])
    assert rc == guard.REFUSE
    call = repo.calls()[0]
    assert call[call.index("--repo") + 1] == "github.com/acme/widgets"
    assert repo.env() == [None]


def test_an_ssh_alias_for_github_is_checked(repo, capsys):
    repo.ssh({"github-work": "github.com"})
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.top)], "git@github-work:acme/w.git")
    assert rc == guard.REFUSE, out
    call = repo.calls()[0]
    assert call[call.index("--repo") + 1] == "github.com/acme/w"


def test_an_ssh_alias_that_is_not_resolved_is_skipped_and_said(repo, capsys):
    rc, out = push(capsys, [ref("feat/base", repo.top)], "git@github-work:acme/w.git")
    assert rc == 0
    assert "check skipped" in out and "github-work" in out
    assert repo.calls() == []


def test_another_ssh_host_is_skipped_quietly(repo, capsys):
    rc, out = push(capsys, [ref("feat/base", repo.top)], "git@gitlab.com:acme/w.git")
    assert rc == 0 and out == ""
    assert repo.calls() == []


def test_a_list_cut_at_the_limit_is_skipped_and_said(repo, capsys, monkeypatch):
    monkeypatch.setattr(guard, "LIMIT", 2)
    repo.prs(
        {
            "feat/base": [
                open_pr(1, "a", "d" * 40),
                open_pr(2, "b", "e" * 40),
                open_pr(7, "feat/top", repo.top),
            ]
        }
    )
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == 0
    assert "check skipped" in out and "first 2" in out


def test_a_hit_within_the_limit_still_refuses(repo, capsys, monkeypatch):
    monkeypatch.setattr(guard, "LIMIT", 2)
    repo.prs(
        {
            "feat/base": [
                open_pr(7, "feat/top", repo.top),
                open_pr(1, "a", "d" * 40),
                open_pr(2, "b", "e" * 40),
            ]
        }
    )
    rc, _ = push(capsys, [ref("feat/base", repo.top)])
    assert rc == guard.REFUSE


def test_later_comparison_timeout_keeps_a_refusal(repo, capsys, monkeypatch):
    repo.mode("fail:feat/other")
    repo.prs(
        {
            "feat/base": [open_pr(7, "feat/top", repo.top)],
            "feat/last": [open_pr(8, "feat/x", repo.base)],
        }
    )
    run = subprocess.run

    def timeout(cmd, **kwargs):
        if cmd[:3] == ["git", "merge-base", "--is-ancestor"] and repo.base in cmd:
            raise subprocess.TimeoutExpired(cmd, 60)
        return run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", timeout)
    branches = ("feat/base", "feat/other", "feat/last")
    rc, out = push(capsys, [ref(b, repo.top) for b in branches])
    assert rc == guard.REFUSE, out
    assert "#7" in out and "the push goes on" not in out
    assert "feat/other" in out and "feat/last" in out


def test_refusal_without_a_home_directory(repo, capsys, monkeypatch):
    def unknown_user(uid):
        raise KeyError(uid)

    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setattr("pwd.getpwuid", unknown_user)
    repo.prs({"feat/base": [open_pr(7, "feat/top", repo.top)]})
    rc, out = push(capsys, [ref("feat/base", repo.top)])
    assert rc == guard.REFUSE, out
    script = shlex.quote(str(HOOKS.parent / "skills/ship/ship_stack.py"))
    assert f"python3 {script} update feat/top" in out
