"""/kit protect (protect.py) and the self-check line about the default branch,
against a fake gh that answers from a table and logs every call."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from check_fixtures import KIT, check, check_py

protect = check_py.protect
PROTECT = KIT / "protect.py"
REPO_VIEW = "repo view --json nameWithOwner,defaultBranchRef,viewerPermission"
LIST = "api repos/o/r/rulesets?includes_parents=true&per_page=100"
FAKE = r"""#!/usr/bin/env python3
import json, os, sys, time
table = json.load(open(os.environ["FAKE_GH"]))
args = sys.argv[1:]
body = sys.stdin.read() if "--input" in args else ""
with open(os.environ["FAKE_GH"] + ".log", "a") as f:
    f.write(json.dumps({"args": args, "stdin": body}) + "\n")
answer = table.get(" ".join(args), {"rc": 1, "err": "HTTP 404: Not Found"})
if "after" in answer:
    with open(os.environ["FAKE_GH"], "w") as f:
        json.dump(answer["after"], f)
time.sleep(answer.get("sleep", 0))
if "raw" in answer:
    print(answer["raw"])
if "out" in answer:
    print(json.dumps(answer["out"]))
sys.stderr.write(answer.get("err", ""))
sys.exit(answer.get("rc", 0))
"""


def ruleset(**change):
    r = json.loads(json.dumps(protect.RULESET))
    r.update(id=7, current_user_can_bypass="never")
    r.update(change)
    return r


def table(*, rulesets=None, created=None, rules=None, **more):
    t = {
        REPO_VIEW: {
            "out": {
                "nameWithOwner": "o/r",
                "defaultBranchRef": {"name": "main"},
                "viewerPermission": "ADMIN",
            }
        }
    }
    found = rulesets or []
    t[LIST] = {
        "out": [
            {"id": r["id"], "name": r["name"], "target": r["target"]} for r in found
        ]
    }
    for r in found:
        t[f"api repos/o/r/rulesets/{r['id']}"] = {"out": r}
    t["api --method POST repos/o/r/rulesets --input -"] = {"out": created or {"id": 42}}
    t["api repos/o/r/rules/branches/main"] = {"out": rules or []}
    t["api repos/o/r/branches/main"] = {"out": {"name": "main", "protected": False}}
    t.update(more)
    return t


@pytest.fixture
def gh(tmp_path, monkeypatch):
    """Put a fake gh on PATH; set(answers) fills its table, calls() reads its log."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "gh"
    fake.write_text(FAKE.replace("/usr/bin/env python3", sys.executable, 1))
    fake.chmod(0o755)
    data = tmp_path / "gh.json"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH", str(data))

    class Gh:
        def set(self, answers: dict) -> None:
            data.write_text(json.dumps(answers))

        def calls(self) -> list[dict]:
            log = Path(f"{data}.log")
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text().splitlines()]

        def writes(self) -> list[dict]:
            return [c for c in self.calls() if "POST" in c["args"]]

    return Gh()


def run(*args: str) -> tuple[int, str]:
    p = subprocess.run(
        [sys.executable, str(PROTECT), *args], capture_output=True, text=True
    )
    return p.returncode, p.stdout + p.stderr


def test_plan_on_an_open_branch_says_what_would_change(gh, tmp_path):
    script = tmp_path / "kit's protect.py"
    script.write_bytes(PROTECT.read_bytes())
    gh.set(table())
    out = subprocess.check_output([sys.executable, script, "plan"], text=True)
    prefix, command = out.splitlines()[-1].split("Apply with: ")
    assert prefix == "No ruleset doing all of this on o/r (main). "
    assert command == f"python3 {shlex.quote(str(script))} apply o/r"
    assert "Would create the ruleset 'Protect default branch' on o/r" in out
    assert gh.writes() == []
    subprocess.run(["sh", "-c", command], check=True)
    assert len(gh.writes()) == 1


def test_apply_refuses_a_different_repository(gh):
    gh.set(table())
    rc, out = run("apply", "other/repo")
    assert rc == 1 and out.startswith("Cannot protect:")
    assert "other/repo" in out and "o/r" in out
    assert gh.writes() == []


def test_apply_creates_the_ruleset(gh):
    gh.set(table())
    rc, out = run("apply", "o/r")
    assert rc == 0, out
    assert out.startswith(
        "Created ruleset 'Protect default branch' (id 42) on o/r (main)"
    )
    (write,) = gh.writes()
    body = json.loads(write["stdin"])
    assert body == protect.RULESET
    assert body["bypass_actors"] == []
    assert body["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]
    assert {r["type"] for r in body["rules"]} == {
        "deletion",
        "non_fast_forward",
        "pull_request",
    }
    (pr,) = [r for r in body["rules"] if r["type"] == "pull_request"]
    assert pr["parameters"]["required_approving_review_count"] == 0


@pytest.mark.parametrize("step", [("plan",), ("apply", "o/r")])
def test_running_it_again_changes_nothing_and_says_so(gh, step):
    gh.set(table(rulesets=[ruleset(name="Protect main branch")]))
    rc, out = run(*step)
    assert rc == 0
    assert out.startswith("Already protected: ruleset 'Protect main branch' on o/r")
    assert "Nothing to change." in out or "Nothing changed." in out
    assert gh.writes() == []


@pytest.mark.parametrize(
    "change",
    [
        {"enforcement": "evaluate"},
        {"enforcement": "disabled"},
        {"bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole"}]},
        {"current_user_can_bypass": "always"},
        {"target": "tag"},
        {"conditions": {"ref_name": {"include": ["refs/heads/other"], "exclude": []}}},
        {
            "conditions": {
                "ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/main"]}
            }
        },
        {"rules": [{"type": "deletion"}, {"type": "non_fast_forward"}]},
        {"rules": [{"type": "pull_request"}]},
        {
            "conditions": {
                "ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/ma*"]}
            }
        },
        {
            "conditions": {
                "ref_name": {"include": ["~ALL"], "exclude": ["~DEFAULT_BRANCH"]}
            }
        },
    ],
)
def test_a_ruleset_that_does_less_is_not_taken_for_it(gh, change):
    assert not protect.covers(ruleset(**change), "main")
    gh.set(table(rulesets=[ruleset(name="Other", **change)]))
    rc, out = run("apply", "o/r")
    assert rc == 0 and out.startswith("Created ruleset"), out


@pytest.mark.parametrize("step", [("plan",), ("apply", "o/r")])
def test_the_kits_own_ruleset_disabled_is_said_and_nothing_written(gh, step):
    gh.set(table(rulesets=[ruleset(name=protect.NAME, enforcement="disabled")]))
    rc, out = run(*step)
    assert (rc, out.strip()) == (
        1,
        "Cannot protect: ruleset 'Protect default branch' exists but is disabled "
        "or changed; enable or fix it under Settings > Rules > Rulesets",
    )
    assert gh.writes() == []


def test_an_exclude_of_another_branch_still_counts():
    r = ruleset(
        conditions={"ref_name": {"include": ["~ALL"], "exclude": ["refs/heads/x*"]}}
    )
    assert protect.covers(r, "main")


@pytest.mark.parametrize(
    "include", [["~DEFAULT_BRANCH"], ["~ALL"], ["refs/heads/main"]]
)
def test_any_include_of_the_default_branch_counts(include):
    r = ruleset(conditions={"ref_name": {"include": include, "exclude": []}})
    assert protect.covers(r, "main")


def test_extra_rules_still_count():
    r = ruleset()
    r["rules"].append({"type": "required_linear_history"})
    assert protect.covers(r, "main")


def test_an_error_from_github_is_said_and_nothing_written(gh):
    t = table()
    t[LIST] = {"rc": 1, "err": "gh: Upgrade to GitHub Pro to use rulesets (HTTP 403)\n"}
    gh.set(t)
    rc, out = run("apply", "o/r")
    assert rc == 1
    assert out.strip() == (
        "Cannot protect: gh api failed: "
        "gh: Upgrade to GitHub Pro to use rulesets (HTTP 403). "
        "Next: run gh auth login as a repository admin or check that your plan "
        "includes rulesets."
    )
    assert gh.writes() == []


def test_a_repository_without_a_default_branch(gh):
    gh.set({REPO_VIEW: {"out": {"nameWithOwner": "o/r", "defaultBranchRef": None}}})
    rc, out = run("plan")
    assert (rc, out.strip()) == (
        1,
        "Cannot protect: the repository has no default branch yet",
    )


def test_without_gh(tmp_path):
    env = dict(os.environ, PATH=str(tmp_path))
    p = subprocess.run(
        [sys.executable, str(PROTECT), "plan"], capture_output=True, text=True, env=env
    )
    assert (p.returncode, p.stdout.strip()) == (
        1,
        "Cannot protect: gh is not installed. Next: install gh from "
        "https://cli.github.com/.",
    )


@pytest.mark.parametrize("args", [[], ["delete"], ["plan", "apply"], ["apply"]])
def test_usage(args):
    rc, out = run(*args)
    assert rc == 2 and "usage: protect.py plan | apply" in out


def test_github_names_are_shown_as_plain_text(gh):
    gh.set(table(rulesets=[ruleset(name="Prot\x1b[31mect\nmain")]))
    rc, out = run("plan")
    assert "'Prot[31mectmain'" in out and "\x1b" not in out


def test_a_branch_name_goes_into_the_path_encoded(gh):
    t = table()
    t[REPO_VIEW] = {
        "out": {"nameWithOwner": "o/r", "defaultBranchRef": {"name": "rel/1"}}
    }
    t["api repos/o/r/rules/branches/rel%2F1"] = {"out": []}
    t["api repos/o/r/branches/rel%2F1"] = {"out": {"protected": False}}
    gh.set(t)
    assert protect.state() == ("open", "o/r", "rel/1", False)


# ------------------------------------------------------------- state() / check


@pytest.mark.parametrize(
    "rules,branch,protection,expected",
    [
        ([{"type": "deletion"}], None, None, "open"),
        ([], None, None, "open"),
        (
            [],
            {"protected": True},
            {"allow_force_pushes": {"enabled": False}},
            "protected",
        ),
        ([], {"protected": True}, {"allow_force_pushes": {"enabled": True}}, "open"),
        ([], {"protected": True}, {"allow_deletions": {"enabled": True}}, "open"),
        # no classic protection: GitHub says so with a 404
        ([], {"protected": True}, "gh: Branch not protected (HTTP 404)\n", "open"),
        # not an admin, a timeout or a server error: it cannot tell
        ([], {"protected": True}, "gh: Not Found (HTTP 404)\n", "refused"),
        ([], {"protected": True}, "gh: Server Error (HTTP 502)\n", "refused"),
    ],
)
def test_state(gh, rules, branch, protection, expected):
    more = {}
    if branch:
        more["api repos/o/r/branches/main"] = {"out": dict(branch, name="main")}
    if isinstance(protection, str):
        more["api repos/o/r/branches/main/protection"] = {"rc": 1, "err": protection}
    elif protection:
        more["api repos/o/r/branches/main/protection"] = {"out": protection}
    gh.set(table(rules=rules, **more))
    if expected == "refused":
        with pytest.raises(protect.Refused):
            protect.state()
        return
    assert protect.state() == (expected, "o/r", "main", True)


def test_check_says_when_branch_protection_cannot_be_read(gh, github_repo):
    gh.set(table(**{"api repos/o/r/branches/main": {"out": {"protected": True}}}))
    c = Lines()
    check_py.check_protection(c)
    assert [level for level, _, _ in c.items] == ["info"]


class Lines:
    def __init__(self):
        self.items = []

    def add(self, section, level, msg, fix=""):
        self.items.append((level, msg, fix))


@pytest.fixture
def github_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "remote",
            "add",
            "origin",
            "https://github.com/o/r.git",
        ],
        check=True,
    )
    monkeypatch.chdir(repo)
    monkeypatch.delenv("PIPELINEKIT_PROTECT_CHECK", raising=False)
    return repo


def test_check_warns_on_an_open_default_branch(gh, github_repo):
    gh.set(table())
    c = Lines()
    check_py.check_protection(c)
    ((level, msg, fix),) = c.items
    assert level == "warn"
    assert msg == (
        "GitHub does not refuse both a force push to main on o/r and its deletion"
    )
    assert "/kit protect" in fix


BOTH = [{"type": kind, "ruleset_id": 7} for kind in ("deletion", "non_fast_forward")]


@pytest.mark.parametrize(
    "bypass,state,level",
    [
        ("always", "open", "warn"),
        ("never", "protected", "pass"),
        (None, "protected", "pass"),
    ],
)
def test_state_checks_current_user_bypass(gh, github_repo, bypass, state, level):
    r = ruleset(current_user_can_bypass=bypass)
    if bypass is None:
        del r["current_user_can_bypass"]
    gh.set(table(rules=BOTH, rulesets=[r]))
    assert protect.state() == (state, "o/r", "main", True)
    assert len([c for c in gh.calls() if c["args"][-1].endswith("/rulesets/7")]) == 1
    c = Lines()
    check_py.check_protection(c)
    assert [item[0] for item in c.items] == [level]


def test_unreadable_ruleset_is_not_a_pass(gh, github_repo):
    gh.set(table(rules=BOTH))
    c = Lines()
    check_py.check_protection(c)
    ((level, msg, _),) = c.items
    assert level == "info" and "not checked" in msg
    assert "HTTP 404" in msg and "gh auth login" in msg and "plan" in msg


def test_non_admin_gets_a_warning_without_protect_advice(gh, github_repo):
    t = table()
    t[REPO_VIEW]["out"]["viewerPermission"] = "WRITE"
    gh.set(t)
    c = Lines()
    check_py.check_protection(c)
    ((level, msg, fix),) = c.items
    assert level == "warn" and "only an admin of the repository" in fix
    assert "force push to main" in msg and "/kit protect" not in msg + fix


def test_check_says_when_it_cannot_tell(gh, github_repo):
    gh.set({REPO_VIEW: {"rc": 1, "err": "HTTP 401: Bad credentials"}})
    c = Lines()
    check_py.check_protection(c)
    assert [level for level, _, _ in c.items] == ["info"]


def test_check_leaves_other_repositories_alone(gh, github_repo):
    subprocess.run(
        ["git", "remote", "set-url", "origin", "https://gitlab.example/o/r.git"],
        check=True,
    )
    gh.set(table())
    c = Lines()
    check_py.check_protection(c)
    assert c.items == [] and gh.calls() == []


def test_check_can_be_switched_off(gh, github_repo, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_PROTECT_CHECK", "0")
    gh.set(table())
    c = Lines()
    check_py.check_protection(c)
    assert c.items == [] and gh.calls() == []


def test_the_report_shows_it_and_stays_offline_when_asked(kit, gh, github_repo):
    gh.set(table())
    on = {
        "PATH": os.environ["PATH"],
        "FAKE_GH": os.environ["FAKE_GH"],
        "PIPELINEKIT_PROTECT_CHECK": "1",
    }
    _, out = check(kit, cwd=github_repo, env=on)
    assert "[warn]" in out and "force push to main on o/r" in out
    _, out = check(kit, "--quick", cwd=github_repo, env=on)
    assert "force push to main" not in out
    _, out = check(kit, "--no-remote", cwd=github_repo, env=on)
    assert "force push to main" not in out


@pytest.mark.parametrize(
    "answer,message",
    [
        ({"raw": "oops"}, "gh repo gave no JSON"),
        ({"out": []}, "gh repo view gave no repository"),
        ({"out": {"nameWithOwner": "bad"}}, "gh repo view gave no repository name"),
        ({"sleep": 5}, "gh did not answer (TimeoutExpired). Next: try again."),
    ],
)
def test_bad_repo_response(gh, answer, message):
    gh.set({REPO_VIEW: answer})
    with pytest.raises(protect.Refused) as exc:
        protect.state(timeout=1)
    assert str(exc.value) == message


def test_gh_cannot_start(gh, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(protect.Refused) as exc:
        protect.state()
    assert str(exc.value) == "gh did not answer (OSError). Next: try again."


def test_check_timeout(gh, github_repo, monkeypatch):
    gh.set({REPO_VIEW: {"sleep": 5}})
    monkeypatch.setattr(check_py, "UPDATE_TIMEOUT", 1)
    c = Lines()
    check_py.check_protection(c)
    assert c.items == [
        (
            "info",
            "default branch protection not checked: gh did not answer "
            "(TimeoutExpired). Next: try again.",
            "",
        )
    ]


@pytest.mark.parametrize("confirmed", [True, False])
def test_post_lost_response(gh, confirmed):
    t = table()
    after = table(rulesets=[ruleset()]) if confirmed else {LIST: {"rc": 1}}
    t["api --method POST repos/o/r/rulesets --input -"] = {
        "rc": 1,
        "err": "gh: Bad Gateway (HTTP 502)",
        "after": after,
    }
    gh.set(t)
    rc, out = run("apply", "o/r")
    last = out.splitlines()[-1]
    if confirmed:
        assert rc == 0 and last.startswith("Created ruleset 'Protect default branch'")
        assert run("apply", "o/r")[1].startswith("Already protected:")
    else:
        assert last.count("Next:") == 1
        assert rc == 1 and "unknown" in last and "protect.py plan" in last
    assert len(gh.writes()) == 1


def test_post_refused_by_github(gh):
    t = table()
    t["api --method POST repos/o/r/rulesets --input -"] = {
        "rc": 1,
        "err": "gh: Resource not accessible (HTTP 403)",
    }
    gh.set(t)
    rc, out = run("apply", "o/r")
    last = out.splitlines()[-1]
    assert rc == 1 and last.startswith("Cannot protect: ") and "HTTP 403" in last
    assert "gh auth login" in last and "unknown" not in last
    assert len(gh.writes()) == 1


@pytest.mark.parametrize(
    "bypass,expected", [("never", "protected"), ("always", "open")]
)
def test_each_rule_must_bind_the_viewer(gh, bypass, expected):
    rules = [BOTH[0], dict(BOTH[1], ruleset_id=8)]
    other = ruleset(id=8, current_user_can_bypass=bypass)
    gh.set(table(rules=rules, rulesets=[ruleset(), other]))
    assert protect.state()[0] == expected


def test_unreadable_second_ruleset_is_not_reported_as_open(gh):
    rules = [BOTH[0], dict(BOTH[1], ruleset_id=8)]
    gh.set(table(rules=rules, rulesets=[ruleset(current_user_can_bypass="always")]))
    with pytest.raises(protect.Refused, match="HTTP 404"):
        protect.state()


@pytest.mark.parametrize("step", [("plan",), ("apply", "o/r")])
def test_rare_stricter_approval_rule(gh, step):
    r = ruleset()
    r["rules"][-1]["parameters"]["required_approving_review_count"] = 2
    gh.set(table(rulesets=[r]))
    rc, out = run(*step)
    assert rc == 0 and "Already protected" in out
    assert "no approval needed" not in out
    assert not gh.writes()
