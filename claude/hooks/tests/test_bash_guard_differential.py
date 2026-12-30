"""Compare the git guard with argv actually received from local Bash."""

import itertools
import os
import re
import runpy
import shlex
import shutil
import signal
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

COMMANDS = ("git push origin main", "git commit --no-verify -m x")
CONTEXTS = [
    "@",
    *(
        context
        for char in "\r\f\v\u00a0\u2003\x85\u2028\u2029"
        for context in (
            f"git status {char}# ; @",
            f"cat <<'EOF'{char}\nfoo\nEOF{char}\n@",
        )
    ),
    *(
        f"case y in{s}{p}y) @{e}{s}esac"
        for s, p, e in itertools.product((" ", "\n"), ("", "("), (";;", ";&", ";;&"))
    ),
    "select a in x; do @; break; done <<<1",
    "for a in x; do @; done",
    "for ((i=0;i<1;i++)); do @; break; done",
    "while :; do @; break; done",
    "until false; do @; break; done",
    "if :; then @; fi",
    "if @; then :; fi",
    "if false; then :; elif :; then @; else :; fi",
    *(f"{decl} {{ @; }}; f" for decl in ("f()", "function f", "function f()")),
    "{ @; }",
    "( @ )",
    "! @",
    "time @",
    "coproc { @; }; wait",
    "coproc JOB { @; }; wait",
    "echo $(@)",
    "echo ${ @; }",
    'echo "$(@)"',
    "echo `@`",
    "cat <(@)",
    "echo x > >(@)",
    'echo "${x:-$(@)}"',
    "echo $((1$(@)))",
    "cat <<EF\n$(@)\nEF",
    "cat <<-EF\n\t$(@)\n\tEF",
    "cat <<A <<B\n$(@)\nA\n$(@)\nB",
    "cat <<'git status'\ntext\ngit status\n@",
    "cat <<EF\ntext\nEF\n@",
    "cat <<$(echo x)\ntext\n$(echo x)\n@",
    "bash <<'END'\n@\nEND",
    'sh <<E"N"D\n@\nEND',
    "bash <<END\n@\nEND",
    "bash <<<@Q",
    'cat <<<"$(@)"',
    ": && @",
    "false || @",
    "env @",
    "echo x | @",
    "case y in n) :;; y) @;; esac",
]


def wrap(context, line):
    if "@Q" in context:
        return context.replace("@Q", shlex.quote(line))
    if "`" in context:
        line = re.sub(r"([\\`])", r"\\\1", line)
    return context.replace("@", line)


def pairs():
    for i, (outer, inner) in enumerate(itertools.product(CONTEXTS, repeat=2)):
        yield wrap(outer, wrap(inner, COMMANDS[i % len(COMMANDS)]))


def cuts():
    """Try every boundary, including the interiors of operators and quotes."""
    for line in [
        *COMMANDS,
        'g"i"t push origin main',
        "{git,push,origin,main}",
        *(wrap(c, COMMANDS[0]) for c in CONTEXTS),
    ]:
        for i in range(len(line) + 1):
            yield line[:i] + "\\\n" + line[i:]
            if not i or line[i - 1] in " \t\n;&|()<>":
                yield line[:i] + "# ) ' \\\n" + line[i:]


def examples(every):
    """The lines to run: with `every`, all pairs and cuts, else a fixed sample."""
    yield from RUNTIME_CALLS
    yield from SPLIT_CALLS
    yield from LIST_CALLS
    yield 'A=(a origin main); git push -o "${A[@]}"'
    yield from RUNNER_CALLS
    yield from ALIAS_CALLS
    yield from CONFIG_CALLS
    yield from override_examples()
    for command in COMMANDS:
        for context in CONTEXTS:
            yield wrap(context, command)
    # Odd steps take both commands in turn, and each context inside and outside.
    yield from itertools.islice(pairs(), 0, None, 1 if every else 23)
    yield from itertools.islice(cuts(), 0, None, 1 if every else 23)


# What a context may hold that needs this version of Bash or a newer one.
VERSIONED = {"${ @; }": [5, 3], "coproc ": [4, 0], ";&": [4, 0]}


def not_run(executed):
    """The contexts no command ran in, and the lists without an executed line,
    given the lines that ran with every tool they name."""
    ran = set(executed)
    version = subprocess.check_output(["bash", "-c", "echo ${BASH_VERSINFO[@]:0:2}"])
    have = [int(n) for n in version.split()]
    missing = [
        context
        for context in CONTEXTS
        if not ran & {wrap(context, c) for c in COMMANDS}
        and all(have >= need for part, need in VERSIONED.items() if part in context)
    ]
    lists = {
        "RUNTIME_CALLS": RUNTIME_CALLS,
        "SPLIT_CALLS": SPLIT_CALLS,
        "LIST_CALLS": LIST_CALLS,
        "RUNNERS": RUNNER_CALLS,
    }
    return missing + [name for name, lines in lists.items() if not ran & set(lines)]


# A tool that is missing leaves $LOG.missing: Bash still runs a $(...) in the
# arguments of a cat it does not find.
PRELUDE = (
    "exec 9>&1 >/dev/null\n"
    'command_not_found_handle() { : >"$LOG.missing"; return 127; }\n'
)


def run_line(line, cwd, env, limits=(5, 30)):
    """Run `line` in Bash, once more with a longer limit when it does not end."""
    for limit in limits:
        # Capture a separate descriptor so process substitutions finish before
        # reading the log, even when the parent shell has already exited.
        with subprocess.Popen(
            ["bash", "-c", PRELUDE + line],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as shell:
            try:
                shell.communicate(timeout=limit)
                return
            except subprocess.TimeoutExpired:
                os.killpg(shell.pid, signal.SIGKILL)
    raise AssertionError(f"no end within {limits[-1]} s: {line!r}")


def test_a_line_that_does_not_end_is_named(tmp_path):
    with pytest.raises(AssertionError, match="while :; do :; done"):
        run_line("while :; do :; done", tmp_path, None, limits=(0.1, 0.2))


@pytest.fixture
def verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_HOME", str(Path(__file__).resolve().parents[2]))
    guard = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bash-guard.py"))

    def check(line):
        try:
            guard["guard"](line, str(tmp_path), {"git"})
        except guard["Block"] as exc:
            return exc.rule
        return "allow"

    return check


def test_bash(tmp_path, verdict):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("bash", "sh", "cat", "env"):
        (tools / name).symlink_to(shutil.which(name))
    (tools / "rbash").symlink_to(shutil.which("bash"))
    report = tools / "report"
    report.write_text(
        "#!/bin/sh\n"
        'if [ "$ALLOW_MAIN_PUSH$ALLOW_PR_MERGE_PUSH$PIPELINEKIT_ALLOW_SECRET" = 1 ]\n'
        "then\n"
        '  printf "override\\0" >> "$LOG"\nfi\n'
    )
    report.chmod(0o755)
    git = tools / "git"
    git.write_text(
        "#!/bin/sh\n"
        'case "$HOME:$XDG_CONFIG_HOME:$GIT_CONFIG_GLOBAL:$GIT_CONFIG_SYSTEM" in\n'
        '  */tmp/h*) printf "config\\0" >> "$LOG";;\n'
        "esac\n"
        'printf "%s\\0" "$@" >> "$LOG"\n'
    )
    git.chmod(0o755)
    expected = [b"\0".join(c.encode().split()[1:]) + b"\0" for c in COMMANDS]

    for message in (b"-m\0bad", b"-mbad", b"--message=bad"):
        expected.append(b"commit\0" + message + b"\0--no-verify\0")
    expected += [b"commit\0-F\0bad\0--no-verify\0", b"push\0-o\0a\0origin\0main\0"]
    for prefix in RUNNERS:
        if prefix.startswith("git "):
            args = shlex.split(prefix + "'git push origin main'")[1:]
            expected.append(b"\0".join(a.encode() for a in args) + b"\0")
    expected.append(b"override\0")
    expected.append(b"config\0commit\0-m\0x\0")

    def run(item):
        i, line = item
        cwd = tmp_path / str(i)
        cwd.mkdir()
        log = tmp_path / f"{i}.log"
        env = {"HOME": str(tmp_path), "PATH": str(tools), "LOG": str(log)}
        run_line(line, cwd, env)
        ran = log.exists() and any(args in log.read_bytes() for args in expected)
        return line, ran, ran and not Path(f"{log}.missing").exists()

    # The weekly run takes every pair and cut.
    every = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    lines = list(dict.fromkeys(examples(every)))
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, enumerate(lines)))
    executed = [line for line, ran, _ in results if ran]
    lost = not_run([line for line, _, whole in results if whole])
    assert not lost, lost
    misses = [line for line in executed if verdict(line) == "allow"]
    assert not misses, (len(misses), misses[:15])


@pytest.mark.parametrize("command", COMMANDS)
def test_data(command, verdict):
    for line in (
        "echo x\r#",
        'git commit -m "fix\r\nmore"',
        f"case '{command}' in ('{command}') :;; esac",
        "case y in git|push|main) :;; *) :;; esac",
        f"git commit -m 'try $({command})'",
        f'git commit -m "{command}"',
        f"cat <<'EOF' >out\n$({command})\nEOF",
    ):
        assert verdict(line) == "allow", line


@pytest.mark.parametrize(
    "option", ["-c ", "-qc", "-vnc ", "--config ", "--config=", "--conf="]
)
def test_clone(option, verdict):
    for setting, rule in [
        ("alias.x='!true'", "git.config-indirect"),
        ("include.path=/tmp/x", "git.config-indirect"),
        ("core.hooksPath=/dev/null", "git.hookspath-option"),
        ("core.editor='git push origin main'", "git.push-protected"),
        ("alias.x=$V", "parse.unparsable"),
        ("$key=value", "parse.unparsable"),
        ("core.autocrlf=input", "allow"),
    ]:
        assert verdict(f"git clone {option}{setting} URL d") == rule


def test_repository_options(verdict):
    for sub in ("init", "init-db", "clone URL"):
        for option in ("--template=x", "--temp x"):
            assert verdict(f"git {sub} {option}") == "git.config-indirect"
    for args in (
        "clone --depth 1 URL",
        "clone -bconfig URL",
        "clone -- -c alias.x=!x",
        "submodule add URL",
        "submodule update --init",
        "worktree add -b config dir",
    ):
        assert verdict(f"git {args}") == "allow"


def test_global_options(verdict):
    options = [
        "-C .",
        "-c a.b=x",
        "--shallow-file shallow",
        "--exec-path=bin",
        "--bare --no-pager --no-lazy-fetch --no-optional-locks --no-advice",
    ]
    for key, value in (
        ("attr-source", "HEAD"),
        ("namespace", "ns"),
        ("work-tree", "."),
        ("git-dir", ".git"),
        ("config-env", "a.b=V"),
    ):
        options.extend(f"--{key}{sep}{value}" for sep in (" ", "="))
    for options_text in options:
        assert verdict(f"git {options_text} push origin main") == "git.push-protected"
    for query in (
        "--exec-path",
        "--html-path",
        "--info-path",
        "--man-path",
        "--list-cmds=builtins",
    ):
        assert verdict(f"git {query} push origin main") == "allow"


def test_environment_and_renames(verdict):
    for option in ("-v", "-k"):
        assert verdict(f"sudo {option}; git status") == "allow"
    assert verdict("sudo -k git status") == "git.config-environment"
    for mode in ("rename-section", "--rename-section"):
        cmd = f"git config {mode}"
        assert verdict(f"{cmd} branch.a branch.b") == "allow"
        for name in ("alias", "CORE", "include", "pager", "credential", "$section"):
            for pair in (f"{name} branch.a", f"branch.a {name}"):
                assert verdict(f"{cmd} {pair}") == "git.config-indirect"
    assert (
        verdict("git config --global --rename-section branch.a branch.b")
        == "git.config-global"
    )


def test_substitution_boundaries(verdict):
    for line in (
        'echo "$(case y in (y) :;; esac)"',
        'echo "$(case y in y) :;; (z) :;; esac)"',
        'echo "$(case y in (y) echo git push origin main;; esac)"',
        "cat <(cat <<EF\ntext\nEF # )\necho ok)",
    ):
        assert verdict(line) == "allow", line
    assert (
        verdict("echo $(time -p case y in y) git push origin main;; esac)")
        == "git.push-protected"
    )
    assert (
        verdict("cat <(cat <<EF\ntext\nEF # )\ngit push origin main)")
        == "parse.unparsable"
    )


def test_literal_delimiters(verdict):
    for delim in ("$(echo x)", "`echo x`", "'$(echo x)'", "E'F'", "$'EF'"):
        end = "EF" if "F" in delim else delim.strip("'")
        doc = f"cat <<{delim}\ntext\n{end}\n"
        assert verdict(doc + "git push origin main") == "git.push-protected"
    for line in (
        "g'i\\\nt' push origin main",
        "g$'i\\\nt' push origin main",
        "cat <<'E'\nE\\\n\ngit push origin main\nE",
    ):
        assert verdict(line) == "allow"


ALIAS_CALLS = [
    f"shopt -s expand_aliases\nalias {name}='git{prefix}{blank}'\n"
    f"alias p='{value}'\n{call}"
    for blank in (" ", "\t")
    for name, prefix, value, call in (
        ("n", " commit", "--no-verify", "n p -m x"),
        ("git", "", "push origin main", "git p"),
        ("g", "", "push ", "g p origin main"),
        ("g", "", "push ", "alias m='origin main'\ng p m"),
        ("g", "", "q", "alias q='push origin main'\ng p"),
    )
]


def test_alias_blanks(verdict):
    for line in ALIAS_CALLS:
        assert verdict(line) != "allow", line
    assert verdict("alias g='git '; alias p='push origin main'; g 'p'") == "allow"
    for value in ("git ", "sudo ", "git push"):
        assert verdict(f"alias g='{value}'") == "allow"


CONFIG_CALLS = [
    f"{decl}{name}=/tmp/h f"
    for name in ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")
    for decl in (
        "f() { git commit -m x; }; ",
        "function g { git commit -m x; }; f() { g; }; ",
        "shopt -s expand_aliases\nalias g='git commit -m x'\nf() { g; }; ",
        "shopt -s expand_aliases\nalias f='git commit -m x'\n",
    )
]


def test_config_calls(verdict):
    for line in CONFIG_CALLS:
        assert verdict(line) == "git.config-environment", line
    for suffix in ("", "; git status"):
        assert verdict("f() { npm test; }; HOME=/tmp/h f" + suffix) == "allow"


OVERRIDE_CALLS = [
    f"X={name}; {setter}"
    for name in ("ALLOW_MAIN_PUSH", "ALLOW_PR_MERGE_PUSH", "PIPELINEKIT_ALLOW_SECRET")
    for setter in (
        "export $X=1; ./release.sh",
        "printf -v $X 1",
        'declare "$X=1"',
        'env "$X=1" ./release.sh',
        "read $X",
        'eval "export $X=1"',
        f"export {name.rsplit('_', 1)[0]}_$n=1",
    )
]


def override_examples():
    for line in OVERRIDE_CALLS:
        line = line.replace("./release.sh", "report").replace("read $X", "read $X <<<1")
        yield f"set -a; {line}; report"


def test_override_calls(verdict):
    for line in [
        *OVERRIDE_CALLS,
        "export ALLOW_MAIN_$n=1",
        "printf -v PIPELINEKIT_ALLOW_$n 1",
    ]:
        assert verdict(line) == "git.override-variable", line
    for line in (
        "export $NAME=1; npm test",
        "grep -rn ALLOW_MAIN_PUSH docs",
        "git commit -m ALLOW_MAIN_PUSH",
    ):
        assert verdict(line) == "allow", line


RUNTIME_CALLS = [
    "X=$(echo --no-verify); git commit $X -m x",
    "B=$(git branch --show-current); git push origin $B",
    "B=`git branch --show-current`; git push origin $B",
    "S=$(git rev-parse HEAD); git cherry-pick $S",
    "BASE=$(git merge-base HEAD main); git rebase $BASE",
    "for B in $(echo main); do git push origin $B; done",
    "f() { local B=$(echo main); git push origin $B; }; f",
    "f() { git push origin $1; }; f $(echo main)",
    "bash -c 'git push origin $1' _ $(echo main)",
    "B=$(echo main); git -c alias.p=push p origin $B",
    "git push origin ${B:-$(echo main)}",
    *(
        f"{setup}; git push origin {ref}"
        for setup, ref in (
            ("B=$(echo main)", "$B"),
            ("export B=$(echo main)", "$B"),
            ("declare B=$(echo main)", "$B"),
            ("read B <<<$(echo main)", "$B"),
            ("read -a a <<<$(echo main)", "${a[0]}"),
            ("a=($(echo main))", "${a[0]}"),
            ("a=($(echo main))", "${a[@]}"),
            ("set -- $(echo main)", "$@"),
        )
    ),
]


@pytest.mark.parametrize("line", RUNTIME_CALLS)
def test_runtime_fields(line, verdict):
    assert verdict(line) == "parse.unparsable"


def test_runtime_data(verdict):
    for line in (
        "B=feat/x; git push origin $B",
        'M=$(cat m); git commit -m "$M"',
        "F=$(mktemp); git commit -F $F",
        "X=$(date); echo $X; git status",
        "B=$(git branch --show-current); echo $B; git log $B",
        'FLAGS="-q -m x"; git commit $FLAGS',
    ):
        assert verdict(line) == "allow", line


SPLIT_CALLS = [
    f"M='bad{sep}--no-verify'; git commit {opt}{ref}"
    for sep in (" ", "\t", "\n")
    for opt in ("-m ", "--message=", "-m")
    for ref in ("$M", "${M}")
]


def test_split_calls(verdict, tmp_path):
    for line in SPLIT_CALLS:
        assert verdict(line) == "git.no-verify", line
    (tmp_path / "--no-verify").touch()
    assert verdict("M='bad --no-*'; git commit -m $M") == "git.no-verify"
    for line in ("git commit -m $M", """M='fix: a thing'; git commit -m "$M" """):
        assert verdict(line) == "allow", line


def test_brace_command(verdict):
    assert verdict("echo ${ git push origin main; }") == "git.push-protected"


def test_surrogate(verdict):
    assert verdict("git \ud800 push") == "parse.unparsable"


REPO_CALLS = [
    "git --git-dir=R/.git",
    "git --git-dir R/.git",
    "GIT_DIR=R/.git git",
    "export GIT_DIR=R/.git; git",
    "pushd R && git",
    "D=R; cd $D; git",
    "CDPATH=parent; cd child; git",
    "cd R; cd ..; cd -; git",
    "env -C R git",
    "env --chdir=R git",
    "git -C R",
    "pushd R; pushd ..; popd; git",
]


def test_repository_aliases(tmp_path, verdict, monkeypatch):
    repo = tmp_path / "R"
    subprocess.run(["git", "init", "-q", repo], check=True)
    for name, value in (("pm", "push origin main"), ("lg", "log --oneline")):
        subprocess.run(
            ["git", "-C", repo, "config", f"alias.{name}", value], check=True
        )
    (tmp_path / "parent").mkdir()
    (tmp_path / "parent/child").symlink_to(repo)
    for prefix in REPO_CALLS:
        # BSD env need not support GNU chdir options.
        if not prefix.startswith("env ") or not subprocess.call(
            shlex.split(prefix)[:-1] + ["true"], cwd=tmp_path, stderr=subprocess.DEVNULL
        ):
            actual = subprocess.check_output(
                ["bash", "-c", prefix + " config --get alias.pm"], cwd=tmp_path
            )
            assert actual.splitlines()[-1] == b"push origin main", prefix
        assert verdict(prefix + " pm") == "git.push-protected", prefix
        assert verdict(prefix + " lg") == "allow", prefix
    for prefix in ("env -C R", "GIT_DIR=R/.git"):
        assert verdict(prefix + " bash -c 'git pm'") == "git.push-protected"
    subprocess.run(
        ["git", "-C", repo, "config", "alias.publish", "!git push origin"], check=True
    )
    assert verdict("B=$(echo main); git -C R publish $B") == "parse.unparsable"
    helper = tmp_path / "git-example"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + ":" + os.environ["PATH"])
    for prefix in ('cd "$DIR" && git', 'git -C "$DIR"', "GIT_DIR=$D git"):
        assert verdict(prefix + " pm") == "parse.unparsable"
        for sub in (
            "status",
            "commit -m x",
            "example",
            "rev-list HEAD",
            "-c alias.lg=log lg",
        ):
            assert verdict(prefix + " " + sub) == "allow", sub


LIST_CALLS = [
    f"{setup}; git commit {opt}{quote}{ref}{quote}"
    for setup, ref in (
        ("set -- bad --no-verify", "$@"),
        ("A=(bad --no-verify)", "${A[@]}"),
        ("set -- a bad --no-verify", "${@:2}"),
        ("A=(a bad --no-verify)", "${A[@]:1}"),
    )
    for opt in ("-m ", "--message=", "-m", "-F ")
    for quote in ('"', "")
] + [
    "for M in good 'bad --no-verify'; do git commit -m $M; done",
    "read -r M <<<'bad --no-verify'; git commit -m $M",
    "IFS=,; M=bad,--no-verify; git commit -m $M",
]


def test_lists(verdict):
    for line in LIST_CALLS:
        assert verdict(line) == "git.no-verify", line
    assert verdict('A=(a origin main); git push -o "${A[@]}"') == "git.push-protected"
    for ref in ("$@", "${A[@]}", "${@:2}", "${!P@}"):
        for quote in ('"', ""):
            assert verdict(f"git commit -m {quote}{ref}{quote}") == "parse.unparsable"
    for line in (
        'A=("fix: a thing"); git commit -m "${A[0]}"',
        'A=("a b"); git commit -m "${A[@]}"',
        'set -- good; git commit -m "$@"',
        """bash -c 'git commit -m "$@"' _ good""",
        'git commit -m "$*"',
        'git commit -m "$1"',
        'git commit -m "$MSG"',
        "IFS=,; M='bad --no-verify'; git commit -m $M",
    ):
        assert verdict(line) == "allow", line


RUNNERS = [
    "rbash -c ",
    "git grep -O",
    "git grep --open-files-in-pager=",
    *(
        f"git filter-branch --{kind}-filter "
        for kind in ("env", "tree", "index", "parent", "msg", "commit", "tag-name")
    ),
    *(
        f"git {sub} {flag}"
        for sub in ("clone", "fetch", "ls-remote", "pull")
        for flag in ("-u ", "--upload-pack=")
    ),
    "git push origin topic --exec=",
    "git push origin topic --receive-pack ",
]
RUNNER_CALLS = [f"{prefix}'git push origin main'" for prefix in RUNNERS]


def test_command_values(verdict):
    for prefix in RUNNERS:
        assert verdict(prefix + "'git push origin main'") == "git.push-protected", (
            prefix
        )
        assert verdict(prefix + "'git status'") == "allow", prefix
    assert verdict("git --config-env=core.pager=X log") == "parse.unparsable"
    assert verdict("X=cat git --config-env=core.pager=X log") == "allow"
    assert (
        verdict("git -c core.ignorecase=true update-index --add .ENV")
        == "git.never-stage"
    )


def test_literal_fields(verdict):
    for line in (
        'coproc { for a in x; do git commit -m "$a"; done; }; wait',
        "for M in first second; do git commit -m $M; done",
        'git push -o "--exec=git push origin main" origin topic',
        'git grep -e "-Ogit push origin main" file',
        'git commit -m "\\$@"',
        "A=(note); git commit -m '${A[@]}'",
        'A=(x --no-verify); git commit -m "${A[*]}"',
    ):
        assert verdict(line) == "allow", line
    for line in (
        "IFS=:; M=bad:--no-verify; git commit -m$M",
        "IFS= read -r M <<<'bad --no-verify'; git commit -m $M",
        "A=('bad --no-verify'); git commit -m ${A[0]}",
        "A=(bad); A+=(--no-verify); git commit -m ${A[@]}",
        'read -r first M <<<"one bad --no-verify"; git commit -m $M',
        "A=(bad --no-verify); git commit -m ${A[*]}",
        "set -- bad --no-verify; git commit -m $*",
        'A=(bad --no-verify); git commit -m "${A[@]:0:2}"',
        'set -- bad --no-verify; git commit --message="$@"',
    ):
        assert verdict(line) == "git.no-verify", line


def test_runtime_next_step(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    guard = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bash-guard.py"))
    for option in (
        "push --repo",
        "push --receive-pack",
        "push --exec",
        "pull --upload-pack",
        "commit --pathspec-from-file",
    ):
        with pytest.raises(guard["Block"]) as exc:
            guard["guard"](f"git {option}=$X", str(tmp_path), {"git"})
        assert exc.value.rule == "parse.unparsable"
        assert exc.value.step == "write the argument out literally."
