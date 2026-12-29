"""Compare the git guard with argv actually received from local Bash."""

import itertools
import re
import runpy
import shlex
import shutil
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


def examples():
    yield from SPLIT_CALLS
    yield from ALIAS_CALLS
    yield from CONFIG_CALLS
    yield from override_examples()
    for command in COMMANDS:
        for context in CONTEXTS:
            yield wrap(context, command)
    for i, (outer, inner) in enumerate(itertools.product(CONTEXTS, repeat=2)):
        yield wrap(outer, wrap(inner, COMMANDS[i % len(COMMANDS)]))
    # Try every boundary, including the interiors of operators and quotes.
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


@pytest.fixture
def verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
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
    expected.append(b"override\0")
    expected.append(b"config\0commit\0-m\0x\0")

    def run(item):
        i, line = item
        cwd = tmp_path / str(i)
        cwd.mkdir()
        log = tmp_path / f"{i}.log"
        # Capture a separate descriptor so process substitutions finish before
        # reading the log, even when the parent shell has already exited.
        subprocess.run(
            ["bash", "-c", "exec 9>&1 >/dev/null\n" + line],
            cwd=cwd,
            env={"HOME": str(tmp_path), "PATH": str(tools), "LOG": str(log)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return log.exists() and any(args in log.read_bytes() for args in expected)

    lines = list(dict.fromkeys(examples()))
    with ThreadPoolExecutor(4) as pool:
        executed = [
            lines[i] for i, ran in enumerate(pool.map(run, enumerate(lines))) if ran
        ]
    assert set(COMMANDS) <= set(executed)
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
