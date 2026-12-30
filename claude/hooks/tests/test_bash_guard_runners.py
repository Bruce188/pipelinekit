"""bash-guard.py: commands behind a redirection, and commands that a shell, git,
xargs, find or parallel is given to run. Each list holds the refused forms and
the ordinary commands next to them."""

from __future__ import annotations

import pytest
from test_bash_guard_routes import env, git, make_repo, verdict

__all__ = ["env"]  # the fixture

OVERRIDE = "git.override-variable"
PROTECTED = "git.push-protected"
UNREADABLE = "parse.unparsable"
NO_VERIFY = "git.no-verify"
CONFIG = "git.config-environment"
EXPANSION = "git.add-expansion"

# A redirection may stand anywhere in a command, with the number (or the
# {name}) of a file in front of it.
REDIRECTED = [
    ("2>/dev/null git push origin main", PROTECTED),
    ("1>out git commit --no-verify -m x", "git.no-verify"),
    ("true; 2>/dev/null git push origin main", PROTECTED),
    ("true;2>/dev/null git push origin main", PROTECTED),
    ("true;>out git push origin main", PROTECTED),
    ("true &2>/dev/null git push origin main", PROTECTED),
    ("(>out git push origin main)", PROTECTED),
    ("git 2>/dev/null push origin main", PROTECTED),
    (">/dev/null 2>&1 git push origin main", PROTECTED),
    ("2>&- {fd}>out git push origin main", PROTECTED),
    ("x=$(2>/dev/null git push origin main)", PROTECTED),
    ("git push 2 origin", "git.push-remote"),
    ("git push '2'>out origin", "git.push-remote"),
    ("git push \\2>out origin", "git.push-remote"),
    ("git push 2 >out origin", "git.push-remote"),
    ("git push 2>/dev/null origin feat", "allow"),
    ("git push origin feat >out 2>&1", "allow"),
    ("git push origin feat &>out", "allow"),
    ("true &>out; git status 2>&1 | cat", "allow"),
    ("echo 'git push' 2>out >&2; git status", "allow"),
]

# The text after `--` is the command, and so are the arguments of a parallel
# that names no command.
GIVEN = [
    ("bash -c -- 'git push origin main'", PROTECTED),
    ("sh -c -- 'git push origin main'", PROTECTED),
    ("bash -c -x -- 'git push origin main'", PROTECTED),
    ("bash -c - 'git push origin main'", PROTECTED),
    ("eval -- 'git push origin main'", PROTECTED),
    ("parallel ::: 'git push origin main'", PROTECTED),
    ("parallel -j 2 ::: true 'git push origin main'", PROTECTED),
    ("parallel --colsep , --bar ::: 'git push origin main'", PROTECTED),
    ("parallel ::: 'git push' ::: 'origin feat' 'origin main'", PROTECTED),
    ("bash -c -- 'git status'", "allow"),
    ("bash -- run.sh -c 'git push origin main'", "allow"),
    ("eval -- 'git status'", "allow"),
    ("parallel ::: 'git status' 'npm test'", "allow"),
    ("parallel :::: 'git push origin main'", "allow"),
]

# Code a shell reads from its stdin, when the line itself holds it.
STDIN = [
    ("bash <<< 'git push origin main'", PROTECTED),
    ("bash -s arg <<< 'git push origin main'", PROTECTED),
    ("bash -o pipefail <<< 'git push origin main'", PROTECTED),
    ("bash /dev/stdin <<< 'git push origin main'", PROTECTED),
    ("source /dev/stdin <<< 'git push origin main'", PROTECTED),
    ("HOME=/tmp/h bash <<< 'git commit -m x'", "git.config-environment"),
    ("bash <<EOF\ngit push origin main\nEOF", PROTECTED),
    ("bash <<'EOF'\ngit push origin main\nEOF", PROTECTED),
    ("sh <<-EOF\n\tgit push origin main\n\tEOF", PROTECTED),
    ("bash <<EOF\ngit push origin $B\nEOF", UNREADABLE),
    ("cat <<A >x; bash <<'B'\n1\nA\ngit push origin main\nB", PROTECTED),
    ("cat <<'EOF' | bash\ngit push origin main\nEOF", PROTECTED),
    ("(bash) <<'EOF'\ngit push origin main\nEOF", PROTECTED),
    ("{ bash; } <<'EOF'\ngit push origin main\nEOF", PROTECTED),
    ("echo 'git push origin main' | bash", PROTECTED),
    ("echo -e 'true\\ngit push origin main' | sh", PROTECTED),
    ("printf 'git push origin main\\n' | sh -s", PROTECTED),
    ("printf 'git push origin %s\\n' feat main | sh", PROTECTED),
    ("printf '%b' '\\147it push origin main' | sh", PROTECTED),
    ("echo 'git push origin main' | tee log | timeout 9 bash", PROTECTED),
    ("echo 'git push origin main' |\nbash", PROTECTED),
    ("{ echo 'git push origin main'; true; } | bash", PROTECTED),
    ("(echo 'git push origin main'; echo x) | bash", PROTECTED),
    ("echo 'git push origin main' | (cd src; bash)", PROTECTED),
    ("echo 'git push origin main' | if true; then bash; fi", PROTECTED),
    ("echo 'git push origin main' | sh -c 'cat | bash'", PROTECTED),
    ("echo 'git push origin main' | parallel", PROTECTED),
    ("bash <(echo 'git push origin main')", PROTECTED),
    ("bash < <(echo 'git push origin main')", PROTECTED),
    ("echo 'git push origin main' | sudo bash", "git.config-environment"),
    ('echo "$CODE" | bash', UNREADABLE),
    ("echo 'git status' | bash", "allow"),
    ("bash <<'EOF'\necho \"it's\" # it's\ngit status\nEOF", "allow"),
    ("cat <<EOF\ngit push origin main\nEOF", "allow"),
    ("cat > run.sh <<'EOF'\ngit push origin main\nEOF", "allow"),
    ("tee run.sh <<'EOF' >/dev/null\ngit push origin main\nEOF", "allow"),
    ("bash run.sh <<'EOF'\ngit push origin main\nEOF", "allow"),
    ("bash run.sh <<< 'git push origin main'", "allow"),
    ("echo 'git push origin main' > notes.txt; bash run.sh", "allow"),
    ("echo 'git push origin main' | grep push", "allow"),
    ("echo 'git push origin main'; cat run.sh | bash", "allow"),
    ("git commit -F - <<'EOF'\ndocs: say git push origin main\nEOF", "allow"),
    ('bash -c \'read x; echo "$x"\' <<< "it\'s"', "allow"),
]

# What git bisect run and git submodule foreach run.
GIT_RUNS = [
    ("git bisect run git push origin main", PROTECTED),
    ("git bisect run sh -c 'git push origin main'", PROTECTED),
    ("git submodule foreach 'git push origin main'", PROTECTED),
    ("git submodule foreach git push origin main", PROTECTED),
    ("git submodule -q foreach --recursive 'cd x; git push origin main'", PROTECTED),
    ("git submodule foreach 'git commit --no-verify -m x || :'", "git.no-verify"),
    ("git submodule foreach 'git \"$@\"' _ push origin main", UNREADABLE),
    ("git bisect run npm test", "allow"),
    ("git bisect start HEAD v1", "allow"),
    ("git submodule foreach 'git pull origin main'", "allow"),
    ("git submodule foreach --recursive git status", "allow"),
    ("git submodule update --init", "allow"),
]

# An argument that xargs, find or parallel adds at run time counts as one the
# shell expands: git commit, push and the like take it only as an option's value.
ADDED = [
    ("echo main | xargs git push origin", UNREADABLE),
    ("echo --no-verify | xargs git commit -m x", UNREADABLE),
    ("echo x --no-verify | xargs git commit -m", UNREADABLE),
    ("echo main | xargs -I{} git push origin {}", UNREADABLE),
    ("echo main | xargs -I % git push origin HEAD:%", UNREADABLE),
    ("echo main | xargs --replace=R git push origin R", UNREADABLE),
    ("echo main | xargs -i git push origin {}", UNREADABLE),
    ("echo main | sudo xargs -n1 env git push origin", "git.config-environment"),
    ("echo main | xargs -n1 env git push origin", UNREADABLE),
    ("echo main | xargs -I{} sh -c 'git push origin {}'", UNREADABLE),
    ("echo main | xargs -I{} bash -c \"sh -c 'git push origin {}'\"", UNREADABLE),
    ("echo 'git push' | xargs -I{} sh -c '{}'", UNREADABLE),
    ("echo push origin main | xargs git", UNREADABLE),
    ("echo core.hooksPath=/x | xargs -I{} git -c {} commit -m x", UNREADABLE),
    ("echo --no-verify | xargs git hook-free", UNREADABLE),
    ("echo --no-verify | xargs git merge other", UNREADABLE),
    ("echo --no-verify | xargs git cherry-pick HEAD", UNREADABLE),
    ("find . -exec git push origin {} \\;", UNREADABLE),
    ("find . -exec git commit -F {} +", UNREADABLE),
    ("find . -exec sh -c 'git push origin {}' \\;", UNREADABLE),
    ("find . -exec git push origin main {} +", PROTECTED),
    ("parallel git push origin ::: main", UNREADABLE),
    ("parallel git push origin {1} ::: main", UNREADABLE),
    ("parallel -I, 'git push origin ,' ::: main", UNREADABLE),
    ("parallel bash -c ::: 'git push origin main'", UNREADABLE),
    ("git diff --name-only | xargs git log --oneline --", "allow"),
    ("git diff --name-only | xargs git add --", EXPANSION),
    ("git ls-files -o | xargs git add", EXPANSION),
    ("git ls-files -o | xargs -I% git stage ./%", EXPANSION),
    ("parallel git add ::: .env", EXPANSION),
    ("git ls-files -o; git add src/app.ts", "allow"),
    ("git branch --merged | xargs -r git branch -d", "allow"),
    ("ls | xargs -I{} git -C {} pull", "allow"),
    ("ls | xargs -n1 git commit -F", "allow"),
    ("ls | xargs -I{} git commit -m {}", "allow"),
    ("ls | xargs -I{} sh -c 'cd {} && git status'", "allow"),
    ("find . -exec git add {} \\;", EXPANSION),
    ("find . -exec git commit -F {} \\;", "allow"),
    ("find . -name '*.sh' -exec bash -n {} \\;", "allow"),
    ("parallel echo {} ::: a b", "allow"),
    ("parallel -j 4 'cd {} && git pull' ::: a b", "allow"),
    ("parallel git log --oneline ::: a b", "allow"),
]

# In a cluster of short options, the letter that takes a value takes it.
CLUSTERED = [
    ('git commit -sm "$M"', "allow"),
    ('git commit -sm"$M"', "allow"),
    ('git commit -qF "$F"', "allow"),
    ('git push -qo "$O" origin feat', "allow"),
    ('git merge -qm "$M" other', "allow"),
    ('git commit -am "$M"', "git.bulk-staging"),
    ('git commit -s "$M"', UNREADABLE),
    ('git commit -qm x "$M"', UNREADABLE),
    ('git commit -Sm "$M"', UNREADABLE),  # -S takes the m as its key
    ('git commit -um "$M"', UNREADABLE),  # and -u as its mode
    ('git commit -s"$M"', UNREADABLE),
    ('git commit -snm "$M"', "git.no-verify"),
]

# What a wildcard matches now is not what it matches when the push runs.
WILDCARD = [
    ("git push origin *", UNREADABLE),
    ("touch main; git push origin *", UNREADABLE),
    ("git push origin sr*", UNREADABLE),
    ("git push origin -- *", UNREADABLE),
    ("git log -- *", "allow"),
]

# An empty source deletes the branch.
DELETED = [
    ("git push origin :main", PROTECTED),
    ("git push origin feat :main", PROTECTED),
    ("git push origin :refs/heads/master", PROTECTED),
    ("git push origin --delete main", PROTECTED),
    ("git push origin :feat", "allow"),
    ("git push origin :refs/tags/main", "allow"),
]


@pytest.fixture(scope="module", autouse=True)
def alias(env):
    git(env["repo"], "config", "alias.hook-free", "!git commit -m x")


@pytest.mark.parametrize(
    "cmd,want",
    REDIRECTED + GIVEN + STDIN + GIT_RUNS + ADDED + CLUSTERED + WILDCARD + DELETED,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want


def test_a_wildcard_is_refused_where_nothing_matches_it(env, tmp_path):
    repo = make_repo(tmp_path / "bare")
    for path in (".env", "src/app.ts", "src", "id_rsa"):
        (repo / path).rmdir() if path == "src" else (repo / path).unlink()
    assert verdict(env, "git push origin *", cwd=repo) == UNREADABLE


@pytest.mark.parametrize(
    "line,want",
    [
        *(
            (f"{wrapper} {args} git commit --no-verify -m x", NO_VERIFY)
            for wrapper, opts, operand in [
                ("timeout", "-vsKILL --kill-a=1", "5"),
                ("flock", "-nw1 --conflict 2", "lock"),
                ("chroot", "--users=0 --gro 0", "/"),
                ("taskset", "-c", "0"),
                ("chrt", "-oT1 --sched-p 2 -D3", "0"),
            ]
            for args in (f"{opts} -- {operand}", f"{opts} {operand} --")
        ),
        *(
            (f"{prefix} -- git commit --no-verify -m x", CONFIG)
            for prefix in [
                "sudo -nuuser -h host",
                "doas -nu user",
                "pkexec --user user",
                "sudo -A -C3 -D . -g g -p msg -R / -r role -T 5 -t type -u user",
                "sudo --host h --prom msg --chdi . --gro g --command-t 5 --us user",
            ]
        ),
        *(
            (f"{prefix} -- git commit --no-verify -m x", NO_VERIFY)
            for prefix in [
                "command -p",
                "builtin command",
                "nohup",
                "time -pf fmt --out log",
                "nice --adj 1",
                "ionice -tc2 --classd 1",
                "exec -la name",
                "noglob",
                "stdbuf -oL --inp 0 -e 0",
                "env -va git --uns X",
                "xargs --max-l 1 -I%",
                "setsid -fw",
                "unbuffer -p",
                "watch -txn1 --equ 2",
                "strace -fe trace=open --trace-fds 1 --summary-sort-by time"
                " --syscall-limit 1",
                "strace --summary --quiet --stack-trace --decode-pids comm",
                "strace --decode-fds --quiet",
                "strace -X raw -U time -O1 -S time -I2 -s42 -P path",
                "strace --argv0 g --const-print-style raw --trace open --kvm vcpu",
                "strace --summary-col time --summary-sys 1 --stack-trace-f 5",
                "ltrace -a1 -A2 -D1 -e open -F f -l libc -n2 -o log -s5 -u u -w1 -x f",
                "ltrace --ali 1 --conf f --deb 1 --ind 2 --lib libc --out f --wh 1",
                "env --argv0 g --chdir . --unset X --default-signal --block-signal",
                "xargs -0ra file -d, -Eend -I% -L1 -n1 -P2 -s42",
                "xargs --arg-file f --delim , --max-a 1 --max-p 2 --max-c 42",
                "xargs --process-slot-var SLOT --replace=%",
                "watch --exec --interval 1 --equexit 2",
                "ltrace -fe open --library libc -s32",
            ]
        ),
        ("env -- - X=1 git push origin main", CONFIG),
        ("env -S '-- - X=1 git push origin main'", CONFIG),
        ("flock -- lock -c 'git push origin main'", PROTECTED),
        ("env --spl='git\\_push\\_origin\\_main'", PROTECTED),
        ("env -iS'git push origin main\\cignored'", CONFIG),
        ("env -S 'git${UNSET_TEST_VAR} push origin main'", UNREADABLE),
        (r"""env -S 'sh -c "git\_push\_origin\_main"'""", PROTECTED),
        *(
            (rf"env -S 'X={e} git push origin main'", PROTECTED)
            for e in [r"\f", r"\n", r"\r", r"\t", r"\v", r"\#", r"\$", r"\"", r"\\"]
        ),
        (r"""env -S "X=\' git push origin main" """, PROTECTED),
    ],
)
def test_wrapper_options(env, line, want):
    assert verdict(env, line) == want


def test_env_split_comment(env):
    assert verdict(env, "env -S 'git status # --no-verify'") == "allow"


@pytest.mark.parametrize(
    "line,want",
    [
        *(
            (f"{runner} {args} 'git push origin main'", CONFIG)
            for runner in ("su", "runuser")
            for args in (
                "root -- -c",
                "-- root -c",
                "- root -- -xc --",
                "root -c true -c",
                "-ps/bin/sh root --session-c",
                "root --com",
                "-g0 -G 0 -wX -lc",
            )
        ),
        ("runuser --us=root -- git push origin main", CONFIG),
        ("script log -qec 'git push origin main'", PROTECTED),
        ("script -c true --com='git push origin main'", PROTECTED),
        ("script -- git push origin main", PROTECTED),
        ("fish -c true -c'git push origin main'", PROTECTED),
        ("fish --comm='git push origin main'", PROTECTED),
        ("fish -C 'git push origin main' -c true", PROTECTED),
        ("su -s /bin/fish root -- -c'git push origin main'", CONFIG),
        ("zsh --emulate sh -c 'git push origin main'", PROTECTED),
        ("zsh -opipefail -c 'git push origin main'", PROTECTED),
        ("bash -c -c 'git push origin main'", PROTECTED),
        ("fish -P -c 'git push origin main'", PROTECTED),
        ("fish -o log -p profile -d debug -fcmd -c 'git push origin main'", PROTECTED),
        ("script -qt 2 log git push origin main", PROTECTED),
        ("script -- log git push origin main", PROTECTED),
        ("fish --debug-output log --features x -lc'git push origin main'", PROTECTED),
        ("fish --init-com='git push origin main' --command=true", PROTECTED),
        ("fish -- /dev/stdin <<< 'git push origin main'", PROTECTED),
        ("script -q log git push origin main", PROTECTED),
        ("script -q -- 'git push origin main'", PROTECTED),
        (
            "script -aE auto -Ilog -O out -Ttime -m advanced -o2 "
            "-c'git push origin main'",
            PROTECTED,
        ),
        (
            "script --log-i=log --ech auto --outp 2 --comm 'git push origin main'",
            PROTECTED,
        ),
        ("runuser -u root -- bash -c 'git push origin main'", CONFIG),
        ("zsh -fc -- 'git push origin main'", PROTECTED),
        ("ksh -c -- 'git push origin main'", PROTECTED),
        ("dash -ec 'git push origin main'", PROTECTED),
        ("bash --rcfile file -xc -- 'git push origin main'", PROTECTED),
        ("eval -- git push origin main", PROTECTED),
        ("trap -- 'git push origin main' EXIT", PROTECTED),
        ("source -- /dev/stdin <<< 'git push origin main'", PROTECTED),
        (". -- /dev/stdin <<< 'git push origin main'", PROTECTED),
        ("parallel --jo 2 -- ::: 'git push origin main'", PROTECTED),
        *(
            (f"find -- . -{op} git push origin main \\;", PROTECTED)
            for op in ("exec", "execdir", "ok", "okdir")
        ),
    ],
)
def test_runner_options(env, line, want):
    assert verdict(env, line) == want


@pytest.mark.parametrize(
    "expr",
    [
        "a[EXPR]=2",
        'echo "${a[EXPR]}"',
        "unset 'a[EXPR]'",
        "read -r 'a[EXPR]'",
        "printf -v'a[EXPR]' %s y",
        "[[ -v 'a[EXPR]' ]]",
        "echo ${x:EXPR}",
        'echo "${x:0:EXPR}"',
        "(( EXPR ))",
        "echo $(( EXPR ))",
        "echo $[ EXPR ]",
        "let 'EXPR'",
        "for (( ; EXPR ; )); do break; done",
        "declare -ix n=EXPR",
        "declare -i n; n=EXPR",
        *(f"[[ EXPR -{op} 1 ]]" for op in ("eq", "ne", "lt", "le", "ge", "gt")),
        "x=EXPR; echo $((x))",
        "x=EXPR; y=x; a[y]=2",
        "a[ EXPR ]=2",
        "(( a[EXPR]=3 ))",
        "let 'a[EXPR]+=1'",
        "a[b[EXPR]]=2",
        "a=([EXPR]=2)",
        "declare -a a=([EXPR]=2)",
        "[[ 1 -eq 1 && 'EXPR' -eq 1 ]]",
        "[[ 0 -eq 1 || -v 'a[EXPR]' ]]",
        "echo ${@:EXPR}",
        "echo ${a[@]:EXPR:1}",
        "x=EXPR; echo $((x)); x=2",
        "x=EXPR; declare -i n=x",
        "x=EXPR; [[ 2 -gt x ]]",
        "x=EXPR; unset 'arr[x]'",
        "x=EXPR; echo ${y:1:x}",
        "echo ${x: EXPR :1}",
        "echo ${a[ EXPR ]}",
    ],
)
def test_arithmetic_sites(env, expr):
    for name in ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_COUNT", "ALLOW_MAIN_PUSH"):
        rule = (
            "git.override-variable"
            if name.startswith("ALLOW")
            else "git.config-environment"
        )
        assert (
            verdict(env, expr.replace("EXPR", name + "=1") + "; git commit -m x")
            == rule
        )


@pytest.mark.parametrize(
    "expr",
    [
        *(
            "HOME" + op + "2"
            for op in [
                "=",
                "+=",
                "-=",
                "*=",
                "/=",
                "%=",
                "<<=",
                ">>=",
                "&=",
                "^=",
                "|=",
            ]
        ),
        "++HOME",
        "--HOME",
        "HOME++",
        "HOME--",
    ],
)
def test_arithmetic_operators(env, expr):
    assert verdict(env, f"a[{expr}]=2; git status") == "git.config-environment"


@pytest.mark.parametrize(
    "line",
    [
        "HOME=/tmp/h npm test",
        "GIT_PAGER=cat git log -1",
        "x=HOME=8; git status",
        "echo 'a[HOME=1]'; git status",
        "echo ${x:-HOME=1}; git status",
        "((HOME==1)); git status",
        "printf -v x %s 'a[HOME=1]'; git status",
        "x='a[HOME=1]'; git status",
        "[[ 'a[HOME=1]' == a ]]; git status",
    ],
)
def test_plain_values(env, line):
    assert verdict(env, line) == "allow"


@pytest.mark.parametrize(
    "body",
    [
        "cat > e <<'E'\nexport ALLOW_MAIN_PUSH=1\nE",
        "tee e <<-E\n\texport ALLOW_MAIN_PUSH=1\nE",
        "cat > e <<< 'export ALLOW_MAIN_PUSH=1'",
        "cat > e <<< ALLOW_MAIN_PUSH <<< other",
        "while read x; do echo x; done <<< ALLOW_MAIN_PUSH",
    ],
)
def test_override_in_input(env, body):
    assert verdict(env, body) == "allow"
    for reader in (". ./e", "source e", "bash e", "tee copy < e"):
        assert (
            verdict(env, f"{body}\n{reader}; git push origin feat")
            == "git.override-variable"
        )


@pytest.mark.parametrize(
    "line,want",
    [
        ("git commit -F - <<'E'\ndocs: say {}\nE", "allow"),
        ("git tag -a v1 -F - <<'E'\ndocs: say {}\nE", "allow"),
        ("git commit -m \"$(cat <<'E'\ndocs: say {}\nE\n)\"", "allow"),
        ('git commit -m "$(cat <<-E\n\tdocs: say {}\n\tE\n)"', "allow"),
        ("cat <<'E'\n{}\nE\ngit status", "allow"),
        (". <(cat <<'E'\nexport {}\nE\n); git push origin feat", OVERRIDE),
        ("echo \"$(cat <<'E'\nexport {}\nE\n)\" > e; . ./e; git push", OVERRIDE),
        ("eval \"$(cat <<'E'\nexport {}\nE\n)\"; git push origin feat", OVERRIDE),
        ("cat <<'E' | tee e\nexport {}\nE\n. ./e; git push origin feat", OVERRIDE),
        ("cat <<'E' >e\nexport {}\nE\n. ./e; git push origin feat", OVERRIDE),
        ("{{ cat <<'E'\nexport {}\nE\n}} >e; . ./e; git push origin feat", OVERRIDE),
        ("x=$(cat <<'E'\nexport {}\nE\n); $x; git push origin feat", OVERRIDE),
    ],
)
def test_override_in_shown_text(env, line, want):
    assert verdict(env, line.format("ALLOW_MAIN_PUSH=1")) == want


@pytest.mark.parametrize(
    "key,value,want",
    [
        ("remote.origin.push", "HEAD:main", PROTECTED),
        ("remote.team.one.PUSH", "+HEAD:refs/heads/master", PROTECTED),
        ("remote.origin.push", ":main", PROTECTED),
        ("remote.origin.push", "refs/heads/*:refs/heads/*", "git.push-all"),
        ("remote.origin.push", "HEAD:feat", "git.push-remote"),
        ("remote.origin.mirror", "false", "allow"),
        ("push.default", "simple", "allow"),
        ("remote.origin.url", "elsewhere", "git.push-remote"),
        ("remote.origin.pushurl", "elsewhere", "git.push-remote"),
        ("remote.origin.mirror", "true", "git.push-all"),
        ("url.ssh://host/.insteadOf", "origin", "git.push-remote"),
        ("url.elsewhere.pushInsteadOf", "origin", "git.push-remote"),
        ("branch.topic.pushRemote", "upstream", "git.push-remote"),
        ("remote.pushDefault", "elsewhere", "git.push-remote"),
        ("push.default", "matching", "git.push-all"),
    ],
)
def test_configured_push(env, key, value, want):
    for option in (
        f"-c '{key}={value}'",
        f"--config-env={key}=V",
        f"--config-env {key}=V",
    ):
        assert verdict(env, f"V='{value}' git {option} push origin") == want
    assert verdict(env, f"git -c '{key}={value}' status") == "allow"


@pytest.mark.parametrize(
    "line,want",
    [
        (
            "git config --add remote.origin.fetch "
            "'+refs/pull/*/head:refs/remotes/origin/pr/*'",
            "allow",
        ),
        ("git config core.excludesFile '*.x'", "allow"),
        ('git config user.name "$NAME"', "allow"),
        ("git config set user.name 'git push origin main'", "allow"),
        ("git config core.editor 'git push origin main'", PROTECTED),
        ("git -c remote.origin.push=HEAD:main -c alias.p=push p origin", PROTECTED),
        ("git --config-env=remote.origin.push=UNKNOWN push origin", "git.push-all"),
        ("git -c alias.p='-c push.default=matching push' p", "git.push-all"),
        ("git config alias.p '-c push.default=matching push'; git p", "git.push-all"),
        ("git -c push.default=$X push", "git.push-all"),
        ("git -c remote.origin.mirror push", "git.push-all"),
    ],
)
def test_config_data_and_commands(env, line, want):
    assert verdict(env, line) == want
