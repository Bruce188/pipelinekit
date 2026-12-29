"""bash-guard.py refuses a pull request merge made other than through
`ship.py merge`, which runs the merge checks first (#425)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GUARD = HOOKS / "bash-guard.py"
MERGE = "block gh.pr-merge"
FETCH = "block fetch.pr-merge"
UNPARSABLE = "block parse.unparsable"
PUT = "gh api -X PUT repos/o/r/pulls/7/merge"
MUTATION = 'mutation {{ {}(input: {{pullRequestId: "x"}}) {{ clientMutationId }} }}'

BLOCKED = [
    ("gh pr --repo o/r -- merge 7", MERGE),
    ("gh alias set m 'pr -- merge 7'", MERGE),
    ("php -r 'system(\"gh pr merge 7\");'", MERGE),
    ("lua -e 'os.execute(\"gh pr merge 7\")'", MERGE),
    ("trap 'gh pr merge 7' EXIT", MERGE),
    ("parallel 'gh pr merge {}' ::: 7", MERGE),
    ("GH_CONFIG_DIR=alternate gh pm 7", UNPARSABLE),
    ("env GH_CONFIG_DIR=alternate gh pm 7", UNPARSABLE),
    ("curl -K options.txt", UNPARSABLE),
    ("curl --config=options.txt", UNPARSABLE),
    ("curl -sKoptions.txt", UNPARSABLE),
    ("curl -XPUT https://api.github.com/repos/o/r/pulls/7/./merge", FETCH),
    ("wget https://api.github.com/repos/o/r/pulls/7/x/../merge", FETCH),
    (
        "curl https://api.github.com/graphql -d "
        r"""'{"query":"mutation{m\u0065rgePullRequest}"}'""",
        FETCH,
    ),
    ("printf 'gh pr m%sge 7' er > f; . f", MERGE),
    # gh pr merge in every form
    ("gh pr merge", MERGE),
    ("gh pr merge 7", MERGE),
    ("gh pr merge 7 --squash --delete-branch", MERGE),
    ("gh pr merge --auto --squash 7", MERGE),
    ("gh pr merge 7 --admin --merge", MERGE),
    ("gh pr merge https://github.com/o/r/pull/7 --rebase", MERGE),
    ("gh pr -R o/r merge 7", MERGE),
    ("gh pr --repo=o/r merge 7", MERGE),
    ("gh pr --repo o/r merge 7", MERGE),
    ("/usr/local/bin/gh pr merge 7", MERGE),
    ("env GH_TOKEN=x gh pr merge 7", MERGE),
    ("GH_REPO=o/r gh pr merge 7", MERGE),
    ("timeout 60 gh pr merge 7", MERGE),
    ("command gh pr merge 7", MERGE),
    ("'gh' 'pr' 'merge' 7", MERGE),
    ("gh p\\r mer\\ge 7", MERGE),
    # inside a shell, eval or substitution, and after && ; |
    ("bash -c 'gh pr merge 7'", MERGE),
    ('sh -c "gh pr merge 7 --auto"', MERGE),
    ("bash -lc 'cd x && gh pr merge 7'", MERGE),
    ("eval gh pr merge 7", MERGE),
    ("eval 'gh pr merge 7'", MERGE),
    ("git status && gh pr merge 7", MERGE),
    ("true; gh pr merge 7", MERGE),
    ("false || gh pr merge 7", MERGE),
    ("echo y | gh pr merge 7", MERGE),
    ("x=$(gh pr merge 7)", MERGE),
    ("echo `gh pr merge 7`", MERGE),
    ("echo 7 | xargs gh pr merge", MERGE),
    # words gh gets only at run time
    ("echo merge 7 | xargs gh pr", UNPARSABLE),
    ("echo 7 | xargs -I{} gh pr {} 7", UNPARSABLE),
    ("gh pr $SUB 7", UNPARSABLE),
    ("gh $(echo pr) merge 7", UNPARSABLE),
    # the REST endpoints
    (PUT, MERGE),
    ("gh api repos/o/r/pulls/7/merge", MERGE),
    ("gh api -X GET repos/o/r/pulls/7/merge", MERGE),
    ("gh api repositories/123/pulls/7/merge", MERGE),
    ("gh api /api/v3/repos/o/r/pulls/7/merge", MERGE),
    ("gh api https://host/api/v3/repos/o/r/pulls/7/merge", MERGE),
    ("gh api pulls/7/merge", MERGE),
    ("gh api --method PUT 'repos/{owner}/{repo}/pulls/7/merge'", MERGE),
    ("gh api repos/o/r/pulls/7/merge -f merge_method=squash", MERGE),
    ("gh api -XPUT /repos/o/r/pulls/7/merge", MERGE),
    ("gh api -X put repos/o/r/pulls/7/merge", MERGE),
    ("gh api --method=PUT repos/o/r/pulls/7/merge", MERGE),
    ("gh api -X PUT https://api.github.com/repos/o/r/pulls/7/merge", MERGE),
    ("gh api -X PUT repos/o/r/pulls/7/merge/", MERGE),
    ("gh api -X PUT repos/o/r/pulls/7//merge", MERGE),
    ("gh api -X PUT repos/o/r/pulls/7/./merge", MERGE),
    ("gh api -X PUT repos/o/r/pulls/7/%6Derge", MERGE),
    ("gh api -X PUT REPOS/o/r/PULLS/7/MERGE", MERGE),
    ("gh api -X PUT repos/o/r/pulls/7/merge?x=1", MERGE),
    ("gh api repos/o/r/pulls/7/merge --input body.json -X PUT", MERGE),
    ("gh api -X POST repos/o/r/merges -f base=main -f head=feat", MERGE),
    ("bash -c 'gh api -X PUT repos/o/r/pulls/7/merge'", MERGE),
]

for name in (
    "mergePullRequest",
    "enablePullRequestAutoMerge",
    "enqueuePullRequest",
    "mergeBranch",
):
    BLOCKED.append((f"gh api graphql -f query='{MUTATION.format(name)}'", MERGE))
BLOCKED += [
    (f"gh api graphql -F query='{MUTATION.format('mergePullRequest')}'", MERGE),
    ("gh api graphql -f query='mutation{mergePullRequest(input:{}){x}}'", MERGE),
    ("gh api -X GET graphql -f query='mutation{mergePullRequest(input:{}){x}}'", MERGE),
    (
        "gh api graphql --method=GET "
        f"-F query='{MUTATION.format('enablePullRequestAutoMerge')}'",
        MERGE,
    ),
    # a GraphQL query the guard cannot read (ghguard.py refuses it)
    ("gh api graphql -F query=@merge.graphql", UNPARSABLE),
    ("gh api graphql --input q.json", UNPARSABLE),
    # aliases
    ("gh alias set pm 'pr merge'", MERGE),
    ("gh alias set pm 'pr \"merge\"'", MERGE),
    ("gh alias set --shell pm 'gh pr merge \"$1\"'", MERGE),
    ("gh alias set pm '!gh pr m''erge $1'", MERGE),
    (f"gh alias set pm '{PUT[3:]}'", MERGE),
    ("gh alias set pm '!gh pr $(echo m)erge'", UNPARSABLE),
    ("gh alias import aliases.yml", UNPARSABLE),
    ("gh alias set p pr", MERGE),
    ("gh alias set x 'pr $1 7'", MERGE),
    ("gh alias set a api", MERGE),
    ("gh alias set a 'api $1'", MERGE),
    ("gh alias set g 'api graphql'", MERGE),
    ("gh alias set m 'api repos/o/r/pulls/7/merge'", MERGE),
    # curl and wget to the same endpoints
    (
        "curl -X PUT -H 'Authorization: token x' "
        "https://api.github.com/repos/o/r/pulls/7/merge",
        FETCH,
    ),
    ("curl -X PUT https://api.github.com/repos/o/r/pulls/7/%6derge", FETCH),
    ("curl -X POST https://api.github.com/repos/o/r/merges -d x", FETCH),
    (
        "curl https://api.github.com/graphql -d "
        f'\'{{"query": "{MUTATION.format("mergePullRequest")}"}}\'',
        FETCH,
    ),
    ("wget --method=PUT https://api.github.com/repos/o/r/pulls/7/merge", FETCH),
    ("bash -c 'curl -X PUT https://api.github.com/repos/o/r/pulls/7/merge'", FETCH),
    ("gh api -X POST repositories/123/merges -f base=main -f head=f", MERGE),
    ("curl -X POST https://api.github.com/repositories/123/merges -d x", FETCH),
    # what the guard cannot read: a glob, xargs, an endpoint made at run time
    ("gh pr merg? 7", UNPARSABLE),
    ("echo merge | xargs -I% gh pr % 7", UNPARSABLE),
    ("echo pr | xargs -I% gh % merge 7", UNPARSABLE),
    ("echo PUT | xargs gh api repos/o/r/pulls/7/merge -X", UNPARSABLE),
    ("'gh' api -X PUT \"repos/o/r/pulls/7/$(echo merge)\"", UNPARSABLE),
    ("'gh' api graphql --input - <<< x", UNPARSABLE),
    # shell aliases whose $1 completes a merge
    ("gh alias set -s x 'gh pr mer\"$1\"ge 7'", MERGE),
    ("gh alias set -s y 'gh pr \"$1$2\" 7'", MERGE),
    ("gh alias set z '!gh $1 merge'", MERGE),
    # interpreters given their code with -c or -e
    ("python3 -c \"import os; os.system('gh pr merge 7')\"", MERGE),
    ("node -e \"require('child_process').execSync('gh pr merge 7')\"", MERGE),
    # text git runs as a command
    ("git rebase -x 'gh pr merge 1' HEAD~1", MERGE),
    ("git -c core.editor='gh pr merge 1;:' commit --allow-empty", MERGE),
    ("git bisect run gh pr merge 1", MERGE),
    ("git submodule foreach 'gh pr merge 1'", MERGE),
    ("git config alias.m '!gh pr merge 1'", MERGE),
    ("GIT_EDITOR='gh pr merge 1' git commit", MERGE),
    # a shell alias, awk and sed code, wrappers the guard does not know
    ("alias x='gh pr merge 1'\nx", MERGE),
    ("awk 'BEGIN{system(\"gh pr merge 1\")}'", MERGE),
    ("sed -n '1e gh pr merge 1' notes.txt", MERGE),
    ("prlimit gh pr merge 1", MERGE),
    ("uv run gh pr merge 1", MERGE),
    ("gh.exe pr merge 1", MERGE),
    # a file written and then run by the same command
    ("echo gh pr merge 1 > /tmp/m; . /tmp/m", MERGE),
    ("echo 'gh pr merge 1' | tee m.sh; bash m.sh", MERGE),
    ("printf 'aliases:\\n    m: pr merge\\n' >> ~/.config/gh/config.yml", UNPARSABLE),
    # a call to GitHub's API whose URL or body is known only at run time
    (
        'curl -H "Authorization: bearer $(gh auth token)" -d @m.json '
        "https://api.github.com/graphql",
        UNPARSABLE,
    ),
    ("wget --post-file=m.json https://api.github.com/graphql", UNPARSABLE),
    ('curl -X PUT -H "Authorization: token $GH_TOKEN" "$URL"', UNPARSABLE),
]

ALLOWED = [
    """gh alias set mq 'pr list --search "-label:merge-queue"'""",
    "gh pr --repo o/r -- view 7",
    "php -r 'echo 42;'",
    "lua -e 'print(42)'",
    "trap 'echo done' EXIT",
    "parallel 'gh pr view {}' ::: 7",
    "GH_CONFIG_DIR=alternate gh pr view 7",
    "echo GH_CONFIG_DIR=alternate; gh pm 7",
    "curl -H 'X-Key: K' https://example.org",
    "curl https://example.org/a/../merge-notes",
    "curl https://api.github.com/graphql -d "
    r"""'{"query":"query{v\u0069ewer{login}}"}'""",
    "printf 'echo %s' ok > f; . f",
    "printf 'gh pr m%sge' er > notes; echo ok > f; . f",
    "cat 3<<< 'notes'; cat <<< 'gh pr merge 7' | bash <<< 'echo ok'",
    "cat <<< 'gh pr merge 7' | bash <<< 'echo ok'",
    "cat <<< \"$USER\"; bash <<< 'echo ok'",
    "bash <<< 'echo ok'; cat <<EOF\ngh pr merge 7 $USER\nEOF",
    "cat <<EOF\n$USER\nEOF\nbash <<'END'\necho ok\nEND",
    "gh pr view 7",
    "gh pr view 7 --json mergeable,mergeStateStatus,mergedAt",
    "gh pr list --search 'is:merged merge'",
    "gh pr checks 7",
    "gh pr create --draft --title 'merge the docs' --body 'gh pr merge later'",
    "gh pr view merge",
    "gh search prs merge",
    "gh repo view --json mergeCommitAllowed",
    "gh api repos/o/r/pulls/7 --jq .merged",
    "gh api -X GET repos/o/r/pulls/7/merged-files",
    "gh api repos/o/r/contents/pulls/7/merge",
    "gh api -X GET repos/o/r/contents/repos/o/r/pulls/7/merge",
    "gh api repos/o/r/merges",
    'gh api graphql -X GET -f query=\'query($ref: String!) { repository(owner:"o", '
    'name:"r") { ref(qualifiedName:$ref) { id } } }\' -f ref=refs/heads/mergeBranch',
    'gh api graphql -f query=\'query { repository(owner: "o", name: "r") '
    "{ pullRequest(number: 7) { mergeable merged } } }'",
    "gh alias set co 'pr checkout'",
    "gh alias set st 'pr view --json mergeable,mergedAt'",
    "gh alias set find 'issue list --search merge'",
    "gh alias set mine 'pr list --author @me'",
    "gh alias set issues 'api repos/{owner}/{repo}/issues'",
    "gh alias set --shell co2 'gh pr checkout $1'",
    "git commit -m 'docs: never run gh pr merge directly'",
    "git merge --ff-only origin/main",
    "echo 'gh pr merge 7'",
    "grep -rn 'gh pr merge' .",
    "python3 ~/.claude/skills/ship/ship.py merge 123",
    "python3 /opt/kit/skills/ship/ship.py merge 123 --dry-run",
    "cd repo && python3 ~/.claude/skills/ship/ship.py merge 7",
    "curl -s https://api.github.com/repos/o/r/pulls/7",
    "curl -s https://api.github.com/repos/o/r/pulls/7/merged-files",
    "echo pr | xargs gh pr view",
    "gh api -X POST repos/{owner}/{repo}/issues -f title=merge",
    "python3 -c 'print(1)'",
]

# Group merge runs for every Bash command, so commands no rule looked at
# before must pass: names known only at run time, globs, sourced files.
EVERYDAY = [
    "$EDITOR docs/merge-notes.md",
    "$EDITOR notes.txt",
    '"$VIRTUAL_ENV/bin/python" -m pytest',
    "${PYTHON:-python3} -m pytest -q",
    '$SHELL -lc "echo hi"',
    "./build/*/bin/tool --help",
    'source .venv/bin/activate; gh pr edit 5 --title "fix merge order"',
    "diff <(gh pr view 5 --json commits) <(git log $(git merge-base HEAD main)..HEAD)",
    "ls -la | tail -3",
    "git status",
    "git ls-files '*.sh' | xargs -n1 bash -n",
    "find . -name '*.js' | xargs node --check",
    "jq . <(gh pr list --json number)",
    "grep -rn TODO . <(git diff)",
    "node -v && cat <<EOF > .env\nHOME=$HOME\nEOF",
    "python3 --version && cat <<EOF > notes\n$USER\nEOF",
    "sed -i 's/gh pr merge/ship.py merge/' CLAUDE.md",
    "git commit -m 'use ship.py merge, not gh pr merge'",
    "echo gh pr merge is refused",
    "awk '{print $1}' notes.txt",
    'curl -s -H "Authorization: token $GH_TOKEN" https://api.github.com/repos/o/r/pulls',
    "cat <<'EOF' > t.sh\necho hi\nEOF\nbash t.sh",
]


def guard(cmd: str, groups: list[str], cwd: Path, extra: dict | None = None):
    payload = json.dumps(dict(tool_input=dict(command=cmd), cwd=str(cwd)))
    # gh's config in `cwd`, which has none: the developer's own aliases
    # must not change the results.
    e = {**os.environ, "PIPELINEKIT_LOG": "0", "GH_CONFIG_DIR": str(cwd)}
    e.update(extra or {})
    return subprocess.run(
        [str(GUARD), *groups], input=payload, capture_output=True, text=True, env=e
    )


def verdict(cmd: str, groups: list[str], cwd: Path) -> str:
    """'allow' or 'block <rule>'."""
    p = guard(cmd, groups, cwd)
    if p.returncode == 2:
        lines = p.stderr.splitlines()
        assert lines[0].startswith("BLOCKED: ") and lines[0].endswith("]"), p.stderr
        assert lines[-1].startswith("Next: "), p.stderr
        return "block " + lines[0][lines[0].rindex("[") + 1 : -1]
    assert p.returncode == 0 and not p.stdout, (p.stdout, p.stderr)
    return "allow"


def group_of(cmd: str) -> list[str]:
    """The group settings.json runs the guard with for this command."""
    if "curl" in cmd:
        return ["fetch", "curl"]
    if "wget" in cmd:
        return ["fetch", "wget"]
    return ["gh", "gh"]


@pytest.mark.parametrize("cmd,expected", BLOCKED, ids=[c for c, _ in BLOCKED])
def test_a_direct_merge_is_refused(cmd, expected, tmp_path):
    assert verdict(cmd, group_of(cmd), tmp_path) == expected
    assert verdict(cmd, [], tmp_path) == expected


@pytest.mark.parametrize("cmd", ALLOWED)
def test_look_alikes_and_ship_py_pass(cmd, tmp_path):
    assert verdict(cmd, [], tmp_path) == "allow"


@pytest.mark.parametrize("name", ["mergePullRequest", "enablePullRequestAutoMerge"])
@pytest.mark.parametrize("groups", [["merge"], ["gh", "gh"], []])
def test_graphql_merge_on_stdin_explains_how_to_merge(name, groups, tmp_path):
    body = json.dumps({"query": MUTATION.format(name)})
    cmd = f"gh api graphql --input - <<'EOF'\n{body}\nEOF"
    p = guard(cmd, groups, tmp_path)
    assert p.returncode == 2, p.stderr
    assert "ship.py merge <pr>" in p.stderr
    assert "Release pull requests stay with the owner" in p.stderr


def test_an_alias_set_earlier_that_merges_is_refused(tmp_path):
    (tmp_path / "config.yml").write_text(
        "version: 1\naliases:\n    pm: pr merge --squash\n"
        "    'am': '!gh api -X PUT repos/o/r/pulls/$1/merge'\n"
        "    co: pr checkout\n    long: |\n        pr merge\n"
        "git_protocol: https\npm2: pr merge\n"
    )
    env = dict(GH_CONFIG_DIR=str(tmp_path))
    for cmd, code in [
        ("gh pm 7", 2),
        ("gh am 7", 2),
        ("gh long 7", 2),
        ("gh co 7", 0),
        ("gh pm2 7", 0),
        ("gh pr view 7", 0),
    ]:
        p = guard(cmd, ["gh", "gh"], tmp_path, env)
        assert p.returncode == code, (cmd, p.stderr)
        if code:
            assert "[gh.pr-merge]" in p.stderr, p.stderr


# A shell or interpreter that reads its code from stdin or <(...): the
# guard cannot split that code, so it reads the command's text.
FED = [
    "echo 'gh pr merge 7' > f && . ./f",
    "echo 'gh pr merge 7' >> run.sh; ./run.sh",
    "printf 'gh pr %s 7' merge > f; chmod +x f; ./f",
    "exec 3<<< 'gh pr merge 7'; sh <&3",
    "echo 'gh pr merge 7' > f; sh < f",
    "echo 'gh pr merge 7' > f; cat f | sh",
    "cat <<'E' > f\ngh pr merge 7\nE\nbash < f",
    "echo 'gh pr merge 7' | python3 3<<< 'notes'",
    "cat <<< 'ok'; bash <<< 'gh pr merge 7'",
    "bash <<'EOF'\ngh pr merge 7 --squash\nEOF",
    "echo 'gh pr merge 7' | bash",
    "bash -s <<< 'gh pr merge 7'",
    "printf 'gh pr merge 7\\n' | sh",
    ". <(echo gh pr merge 7)",
    "bash <(echo gh pr merge 7)",
    "echo 'gh api -X PUT repos/o/r/pulls/7/merge' | bash",
    "cat <<'EOF' | sh\ngh pr me\"\"rge 7\nEOF",
    "python3 <<'EOF'\nimport os; os.system('gh pr merge 7')\nEOF",
    "bash /dev/stdin <<< 'gh pr merge 7'",
    "bash /dev/fd/3 3<<< 'gh pr merge 7'",
    # printf fills in the word, but the gh command it stands in is readable
    "printf 'gh pr m%sge 7' er | bash",
    "bash <(printf 'gh pr m%sge' er)",
]
# Code fed to a shell that is made at run time: the guard cannot read it.
FED_MADE = [
    "cat <<EOF | bash\n$CODE\nEOF",
    'bash <<< "$CODE"',
    "bash <<< \"$(printf 'gh pr m%sge 7' er)\"",
    "echo Z2ggcHIgbWVyZ2UgNw== | base64 -d | bash",
    "bash <<EOF\n$(printf x)\nEOF",
]
# The same beside a command that has its own answer: a refusal that names the
# command is the one shown; a question never replaces the refusal.
FED_MADE_BESIDE = [
    ("base64 -d x | sh; git push origin main", "block git.push-protected"),
    ("base64 -d x | sh; git push -f origin feat", UNPARSABLE),
    ("git push -f origin feat; base64 -d x | sh", UNPARSABLE),
    ("base64 -d x | sh; git status", UNPARSABLE),
    ("bash -c 'base64 -d x | sh'; git status", UNPARSABLE),
    ("GIT_EDITOR='base64 -d x | sh' npm test", "allow"),
    ("GIT_EDITOR='base64 -d x | sh' git commit", UNPARSABLE),
]
FED_FINE = [
    "echo 'gh pr merge 7' > notes; ./build.sh",
    "echo 'gh pr merge 7' > notes; sh < build.sh",
    "bash <<'EOF'\ngh pr view 7\nEOF",
    "echo 'gh pr checks 7' | bash",
    "bash scripts/check.sh merge",
    "source .venv/bin/activate && python3 ~/.claude/skills/ship/ship.py merge 7",
]


@pytest.mark.parametrize("cmd", FED)
def test_a_merge_fed_to_a_shell_is_refused(cmd, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == MERGE
    assert verdict(cmd, [], tmp_path) == MERGE


@pytest.mark.parametrize("cmd", FED_MADE)
def test_code_made_at_run_time_for_a_shell_is_refused(cmd, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == UNPARSABLE


@pytest.mark.parametrize("cmd,expected", FED_MADE_BESIDE)
def test_the_clearest_refusal_beside_code_made_at_run_time(cmd, expected, tmp_path):
    assert verdict(cmd, [], tmp_path) == expected


@pytest.mark.parametrize("cmd", EVERYDAY)
def test_the_merge_group_alone_passes_everyday_commands(cmd, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == "allow"


@pytest.mark.parametrize("cmd", FED_FINE)
def test_other_code_fed_to_a_shell_passes(cmd, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == "allow"


# settings.json runs the guard with group "merge" for every Bash command, as
# a merge can hide its words from any `if` pattern (`me""rge`, eval, bash -c).
@pytest.mark.parametrize("cmd,expected", BLOCKED, ids=[c for c, _ in BLOCKED])
def test_the_merge_group_alone_refuses_each_form(cmd, expected, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == expected


@pytest.mark.parametrize("cmd", ALLOWED)
def test_the_merge_group_alone_passes_look_alikes(cmd, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == "allow"


def test_an_alias_that_ends_in_a_merge_is_refused(tmp_path):
    (tmp_path / "config.yml").write_text(
        "aliases:\n    p: pr\n    x: pr $1 7\n    a: api\n    co: pr checkout\n"
        "    sx: '!gh pr $1 7'\n    sy: '!gh pr \"$1$2\" 7'\n"
    )
    env = dict(GH_CONFIG_DIR=str(tmp_path))
    for cmd, code in [
        ("gh p merge 7", 2),
        ("gh p --repo o/r merge 7", 2),
        ("gh x merge", 2),
        ("gh a -X PUT repos/o/r/pulls/7/merge", 2),
        ("gh a repos/o/r/pulls/7/merge", 2),
        ("gh sx merge", 2),
        ("gh sy mer ge", 2),
        ("bash -c 'gh p merge 7'", 2),
        ("gh a repos/o/r/pulls/7 --jq .merged", 0),
        ("gh p view 7", 0),
        ("gh x view", 0),
        ("gh co 7", 0),
        ("gh sx view", 0),
    ]:
        for groups in (["gh", "gh"], ["merge"]):
            p = guard(cmd, groups, tmp_path, env)
            assert p.returncode == code, (cmd, groups, p.stderr)
            if code:
                assert "[gh.pr-merge]" in p.stderr, p.stderr
    # gh reached by a name known only at run time still meets its aliases
    for cmd in ('"$(command -v gh)" sx merge', "${GH:-gh} sx 7"):
        p = guard(cmd, ["merge"], tmp_path, env)
        assert p.returncode == 2 and "[parse.unparsable]" in p.stderr, p.stderr
    assert guard("${GH:-gh} issue list", ["merge"], tmp_path, env).returncode == 0


@pytest.mark.parametrize(
    "data",
    [None, b"\xff", b"x" * ((1 << 20) + 1)],
    ids=["directory", "invalid", "large"],
)
def test_unreadable_alias_config_is_refused(tmp_path, data):
    config = tmp_path / "config.yml"
    if data is None:
        config.mkdir()
    else:
        config.write_bytes(data)
    p = guard("gh pm 7", ["merge"], tmp_path)
    assert p.returncode == 2 and "config.yml" in p.stderr
    assert verdict("echo gh pm 7", ["merge"], tmp_path) == "allow"
