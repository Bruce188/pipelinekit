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
    ("cat > run <<'EOF'\ngh pr merge 1\nEOF\nbash run", MERGE),
    ("export GH_CONFIG_DIR=/tmp/x; gh m 5", UNPARSABLE),
    ('bash <<< "$CODE"', UNPARSABLE),
    ("gh api $(echo flags) repos/o/r/pulls/7/merge", UNPARSABLE),
    ("git rebase --exec='gh pr merge 1' HEAD~1", MERGE),
    ("git rebase -x'gh pr merge 1' HEAD~1", MERGE),
    ("git -ccore.editor='gh pr merge 1' commit", MERGE),
    ("sed 's/x/gh pr merge 1/e' file", MERGE),
    ("perl -e 'system(\"gh pr merge 1\")'", MERGE),
    ("ruby -e 'system(\"gh pr merge 1\")'", MERGE),
    ("curl -sd @q.json https://api.github.com/graphql", UNPARSABLE),
    ("GH_CONFIG_DIR=/tmp/x gh m 5", UNPARSABLE),
    ("XDG_CONFIG_HOME=/tmp/x gh m 5", UNPARSABLE),
    ("curl $OPTS https://api.github.com/repos/o/r/releases", UNPARSABLE),
    ('U=https://api.github.com/repos/o/r/pulls/5/merge; curl -X PUT "$U"', FETCH),
    ('curl -X PUT "$BASE/repos/o/r/pulls/5/merge"', FETCH),
    ('curl -X PUT -H "Authorization: bearer $(gh auth token)" "$URL"', UNPARSABLE),
    ('wget --method=PUT --header="Authorization: token ghp_abc" "$URL"', UNPARSABLE),
    ('curl -X PUT "https://github.com/$PATH"', UNPARSABLE),
    ('curl -X PUT -H "Authorization: bearer $GITHUB_PAT" "$URL"', UNPARSABLE),
    ('BASE=https://api.github.com; curl -X PUT "$BASE/$ENDPOINT"', UNPARSABLE),
    *[
        (f"{var}='gh pr merge 1' git status", MERGE)
        for var in (
            "GIT_SEQUENCE_EDITOR",
            "GIT_SSH_COMMAND",
            "GIT_PAGER",
            "VISUAL",
            "PAGER",
        )
    ],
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
    # a call to GitHub's API whose URL or body is known only at run time
    (
        'curl -H "Authorization: bearer $(gh auth token)" -d @m.json '
        "https://api.github.com/graphql",
        UNPARSABLE,
    ),
    ("wget --post-file=m.json https://api.github.com/graphql", UNPARSABLE),
    ('curl -X PUT -H "Authorization: token $GH_TOKEN" "$URL"', UNPARSABLE),
]
# /graphql is GitHub's on its hosts, as /api/graphql (GitHub Enterprise
# Server), on a host the guard cannot read and beside a GitHub token.
BLOCKED += [
    (f"curl {url} -d @q.json", UNPARSABLE)
    for url in (
        "https://api.github.com/graphql",
        "HTTPS://API.GITHUB.COM/GRAPHQL",
        "https://api.github.com//graphql",
        "https://api.github.com/graph%71l",
        "https://api%2Egithub%2Ecom/graphql",
        "'https://api.git{hub}.com/graphql'",
        '"https://api.github.com"/graphql',
        "https://api.corp.ghe.com/graphql",
        "https://git.example.com/api/graphql",
        "https://git.example.com//api//graphql",
        "https://git.example.com/api/./graphql",
        "https://git.example.com/api/x/../graphql?a=b",
        "https://git.example.com/api%2Fgraph%71l",
        "https://git.example.com/API/GraphQL/",
        "git.example.com/api/graphql",
        "--url=https://git.example.com/api/graphql",
        "https://$HOST/graphql",
        '"$BASE/graphql"',
        "https://example.com/graphql --next https://api.github.com/graphql",
        "https://example.com/graphql -H 'Authorization: bearer ghp_abc'",
        'https://example.com/graphql -H "Authorization: bearer $GH_TOKEN"',
        'https://example.com/graphql -H "Authorization: bearer $GITHUB_PAT"',
    )
]
# The help of gh pr merge is given only without another argument.
BLOCKED += [
    ("gh pr merge 5 --help", MERGE),
    ("gh pr merge --help 5", MERGE),
    ("gh pr merge -h -h", MERGE),
    ("gh pr merge --body --help", MERGE),
    ("gh pr merge -b -h", MERGE),
    ("gh pr merge --help=false", MERGE),
    ("gh pr merge --hel", MERGE),
    ("gh pr merge -H", MERGE),
    ("gh pr -R o/r merge --help", MERGE),
    ("gh pr merge $H", MERGE),
    ("H=--help; gh pr merge $H", MERGE),
    ("for h in --help 5; do gh pr merge $h; done", MERGE),
    ("echo 5 | xargs -I-h gh pr merge -h", MERGE),
    ("echo 5 | xargs gh pr merge --help", MERGE),
    ("parallel -I-h gh pr merge -h ::: 5", MERGE),
    ("parallel gh pr merge --help ::: 5", MERGE),
    ("uv run gh pr merge --help", MERGE),
    ("gh pr merge --help && gh pr merge 5", MERGE),
]

ALLOWED = [
    "$EDITOR docs/merge-notes.md",
    "gh alias set find 'issue list --search merge'",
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
    'curl -X PUT "$URL"',
    'curl -X POST "$BASE_URL/api/login" -d \'{"u":"x"}\'',
    "curl -X POST \"$SLACK_WEBHOOK_URL\" -d '{}'",
    'curl -X GET "$BASE_URL/health"',
    'wget -T 30 "$URL"',
    'curl -X POST http://localhost:3000/x -w "$FMT"',
    "curl -X POST \"$BASE_URL/login\" -d '{}'",
    'curl -d @m.json "$WEBHOOK_URL"',
    'BASE=http://localhost:3000; curl -X POST "$BASE/x"',
    'BASE=http://localhost:3000; curl "$BASE/graphql" -d @q.json',
    'curl -X GET -H "Authorization: token $GH_TOKEN" "$URL"',
    "git commit -m 'gh pr merge 1'; echo ok > check; bash check",
    "gh pr create --body 'gh pr merge 1'; echo ok > check; bash check",
    "cat >note <<'EOF'\ngh pr merge 1\nEOF\necho ok > check; bash check",
    "gh alias set list 'pr list --search merge'",
    "gh api graphql -f query='{viewer{login}}' -F name=$X",
    "curl https://api.github.com/repos/o/r/releases -o $OUT",
    "python3 - <<'EOF'\nx = 1 << 20\nprint('$5')\nEOF",
    "cat > a <<EOF\n$X\nEOF\npython3 - <<'PY'\nprint(1)\nPY",
    "cat > a <<'EOF'\ngh pr merge 7\nEOF\npython3 - <<'PY'\nprint(1)\nPY",
    "git commit -m 'example GIT_EDITOR=gh pr merge 1'; echo ok | sh",
    'gh browse "$F"',
    "gh status $PR",
    "gh co $PR",
    "curl -s https://api.github.com/repos/$REPO/releases/latest",
    'curl -s https://api.github.com/repos/o/r/releases -o "$TMP/r.json"',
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
    # /graphql on a host that is not GitHub's
    "curl https://api.example.com/graphql -d @q.json",
    "curl https://example.com/my-api/graphql -d @q.json",
    'curl https://api.example.com/graphql -d "$BODY"',
    "curl -s 'http://localhost:4000/graphql?x=1' --json @q.json",
    'curl https://api.example.com//graphql -H "X: $TOKEN" -d "$BODY"',
    "wget --post-file=q.json https://api.example.com/graphql",
    # the help of gh pr merge
    "gh pr merge --help",
    "gh pr merge -h",
    "gh pr merge --help | head -40",
    "./build/*/bin/tool --help",
    'source .venv/bin/activate; gh pr edit 5 --title "fix merge order"',
    "diff <(gh pr view 5 --json commits) <(git log $(git merge-base HEAD main)..HEAD)",
    "ls -la | tail -3",
    "git status",
    "git ls-files '*.sh' | xargs -n1 bash -n",
    "find . -name '*.js' | xargs node --check",
    "jq . <(gh pr list --json number)",
    "grep -rn TODO . <(git diff)",
    "node -v && cat <<EOF > settings\nHOME=$HOME\nEOF",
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
    e = dict(os.environ, PIPELINEKIT_LOG="0")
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


CONTENTS = "repos/o/r/contents/F"
URL = f"https://api.github.com/{CONTENTS}"
REFS = "block gh.refs-write"


@pytest.mark.parametrize(
    "command",
    [
        f"gh api -X PUT {CONTENTS} --input body.json",
        f"gh api -X PUT {CONTENTS} --input - <<< '{{body}}'",
        f"gh api -X PUT {CONTENTS} --input - <<'EOF'\n{{body}}\nEOF",
        f"curl -X PUT {URL} -d '{{body}}'",
        f"curl -X PUT {URL} --data-binary @body.json",
        f"wget --method=PUT {URL} --body-data='{{body}}'",
        f"wget --method=PUT {URL} --body-file=body.json",
    ],
)
@pytest.mark.parametrize(
    "body,expected",
    [
        ('{"message":"x"}', REFS),
        ('{"branch":"main"}', REFS),
        ('{"branch":"master"}', REFS),
        ('{"branch":"$BRANCH"}', REFS),
        ('{"branch":null}', REFS),
        ("invalid", REFS),
        ('{"message":"x","branch":"feat"}', "allow"),
    ],
)
def test_contents_body(command, body, expected, tmp_path, guard_verdict):
    (tmp_path / "body.json").write_text(body)
    assert guard_verdict(command.format(body=body), tmp_path) == expected


@pytest.mark.parametrize(
    "command,expected",
    [
        (f"gh api -X PUT {CONTENTS} -f message=x -f content=eA==", REFS),
        (
            f"gh api -X PUT {CONTENTS} -f message=x -f content=eA== -f branch=feat",
            "allow",
        ),
        (f'gh api -X PUT {CONTENTS} -f branch="$BRANCH"', REFS),
        (f"gh api -X PUT {CONTENTS} -F branch=@file", REFS),
        (f"gh api -X PUT {CONTENTS} -F branch=null", REFS),
        (f"gh api -X PUT {CONTENTS} -f branch=", REFS),
        (f"gh api -X PUT {CONTENTS} -f branch=feat -f branch=main", REFS),
        (f"gh api -X PUT {CONTENTS} --input missing -f branch=feat", REFS),
        (f"gh api -X GET {CONTENTS}", "allow"),
        (f"curl -X GET {URL}", "allow"),
        (f"wget -T 30 {URL}", "allow"),
        (f"curl -X PUT {URL}", REFS),
    ],
)
def test_contents_branch(command, expected, tmp_path, guard_verdict):
    assert guard_verdict(command, tmp_path) == expected


@pytest.mark.parametrize("cmd,expected", BLOCKED, ids=[c for c, _ in BLOCKED])
def test_a_direct_merge_is_refused(cmd, expected, tmp_path, guard_verdict):
    assert guard_verdict(cmd, tmp_path) == expected


@pytest.mark.parametrize("cmd", ALLOWED)
def test_look_alikes_and_ship_py_pass(cmd, tmp_path, guard_verdict):
    assert guard_verdict(cmd, tmp_path) == "allow"


@pytest.mark.parametrize("name", ["mergePullRequest", "enablePullRequestAutoMerge"])
def test_graphql_merge_on_stdin_explains_how_to_merge(name, tmp_path):
    body = json.dumps({"query": MUTATION.format(name)})
    cmd = f"gh api graphql --input - <<'EOF'\n{body}\nEOF"
    p = guard(cmd, [], tmp_path)
    assert p.returncode == 2, p.stderr
    assert "ship.py merge <pr>" in p.stderr
    assert "Release pull requests stay with the owner" in p.stderr


@pytest.mark.parametrize(
    "setting,folder",
    [("GH_CONFIG_DIR", "."), ("XDG_CONFIG_HOME", "gh"), ("HOME", ".config/gh")],
)
def test_an_alias_set_earlier_that_merges_is_refused(
    tmp_path, setting, folder, monkeypatch
):
    for key in ("GH_CONFIG_DIR", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(setting, str(tmp_path))
    config = tmp_path / folder
    config.mkdir(parents=True, exist_ok=True)
    (config / "config.yml").write_text(
        "version: 1\naliases:\n    pm: pr merge --squash\n"
        "    'am': '!gh api -X PUT repos/o/r/pulls/$1/merge'\n"
        "    co: pr checkout\n    long: |\n        pr merge\n"
        "git_protocol: https\npm2: pr merge\n"
    )

    for cmd, code in [
        ("gh pm 7", 2),
        ("gh am 7", 2),
        ("gh long 7", 2),
        ("gh co 7", 0),
        ("gh co $PR", 0),
        ("gh pm2 7", 0),
        ("gh pr view 7", 0),
    ]:
        p = guard(cmd, [], tmp_path)
        assert p.returncode == code, (cmd, p.stderr)
        if code:
            assert "[gh.pr-merge]" in p.stderr, p.stderr


# A shell or interpreter that reads its code from stdin or <(...): the
# guard cannot split that code, so it reads the command's text.
FED = [
    "echo 'gh pr merge 7' > f; cat < ./f | sh",
    "exec 3<<< 'gh pr merge 7'; bash /dev/fd/3",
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
    "echo 'gh pr merge 7' > notes; cat notes",
    "echo 'gh pr merge 7' > notes; cat notes | grep merge",
    "echo 'gh pr merge 7' > notes; cat notes | sh <<< 'echo ok'",
    "exec 3<<< 'gh pr merge 7'; exec 4<<< 'echo ok'; sh <&4",
    "echo 'gh pr merge 7' | cat <<< 'echo ok' | sh",
    "echo 'gh pr merge 7' > notes; ./build.sh",
    "echo 'gh pr merge 7' > notes; sh < build.sh",
    "bash <<'EOF'\ngh pr view 7\nEOF",
    "echo 'gh pr checks 7' | bash",
    "bash scripts/check.sh merge",
    "source .venv/bin/activate && python3 ~/.claude/skills/ship/ship.py merge 7",
]


@pytest.mark.parametrize("cmd", FED)
def test_a_merge_fed_to_a_shell_is_refused(cmd, tmp_path):
    assert verdict(cmd, [], tmp_path) == MERGE


@pytest.mark.parametrize("cmd", FED_MADE)
def test_code_made_at_run_time_for_a_shell_is_refused(cmd, tmp_path):
    assert verdict(cmd, [], tmp_path) == UNPARSABLE


@pytest.mark.parametrize("cmd,expected", FED_MADE_BESIDE)
def test_the_clearest_refusal_beside_code_made_at_run_time(cmd, expected, tmp_path):
    assert verdict(cmd, [], tmp_path) == expected


@pytest.mark.parametrize("cmd", FED_FINE)
def test_other_code_fed_to_a_shell_passes(cmd, tmp_path):
    assert verdict(cmd, [], tmp_path) == "allow"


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
        p = guard(cmd, [], tmp_path, env)
        assert p.returncode == code, (cmd, [], p.stderr)
        if code:
            assert "[gh.pr-merge]" in p.stderr, p.stderr
    assert "[parse.unparsable]" in guard("gh p $X 7", [], tmp_path, env).stderr
    # gh reached by a name known only at run time still meets its aliases
    for cmd in ('"$(command -v gh)" sx merge', "${GH:-gh} sx 7"):
        p = guard(cmd, [], tmp_path, env)
        assert p.returncode == 2 and "[parse.unparsable]" in p.stderr, p.stderr


def test_large_inputs(tmp_path):
    for cmd in (
        "cat >page <<'EOF'\n" + "<p height=1>" * 17000 + "\nEOF",
        "echo gh; " + "true; " * 1000,
    ):
        p = subprocess.run(
            [str(GUARD)],
            input=json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)}),
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert p.returncode == 0 and not p.stdout, p.stderr


@pytest.mark.parametrize(
    "data",
    [None, b"\xff", b"x" * ((1 << 20) + 1), "é".encode() * 600000],
    ids=["directory", "invalid", "large", "multibyte"],
)
def test_unreadable_alias_config_is_refused(tmp_path, data):
    config = tmp_path / "config.yml"
    if data is None:
        config.mkdir()
    else:
        config.write_bytes(data)
    p = guard("gh pm 7", ["merge"], tmp_path, {"GH_CONFIG_DIR": str(tmp_path)})
    assert p.returncode == 2 and "config.yml" in p.stderr
    env = {"GH_CONFIG_DIR": str(tmp_path)}
    assert guard("echo gh pm 7", ["merge"], tmp_path, env).returncode == 0


@pytest.mark.parametrize(
    "cmd",
    [
        '"$EDITOR" docs/merge-notes.md',
        "${EDITOR} docs/merge-notes.txt",
        """gh alias set mq 'pr list --search "-label:merge-queue"'""",
    ],
)
def test_merge_entry_allows_documentation_and_searches(cmd, tmp_path):
    assert verdict(cmd, ["merge"], tmp_path) == "allow"
