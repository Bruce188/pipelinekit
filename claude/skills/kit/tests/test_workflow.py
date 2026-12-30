"""Every skill's tests folder runs in CI."""

import re
import shlex
import subprocess
from collections import Counter
from fnmatch import fnmatch
from itertools import product
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"


def runner_lines(text=None):
    """The lines that run pytest or bash, with YAML comments taken off."""
    if text is None:
        text = WORKFLOW.read_text(encoding="utf-8")
    code = (re.sub(r"(^|\s)#.*", "", line).rstrip() for line in text.splitlines())
    runs = (line for line in code if not re.match(r"\s*(-\s*)?name:", line))
    return [line for line in runs if re.search(r"\b(pytest|bash)\b", line)]


def test_a_comment_does_not_count_as_a_run():
    text = (
        "      # python -m pytest claude/skills/judge-loop/tests\n"
        "      - run: python -m pytest -q claude/skills/kit/tests  # the kit\n"
        "      - name: pytest of claude/skills/ship/tests\n"
        "        name: bash claude/skills/ship/tests\n"
    )
    assert runner_lines(text) == [
        "      - run: python -m pytest -q claude/skills/kit/tests"
    ]


def triggers(text=None):
    """The `on:` block of the workflow: each event with its inline value and
    its indented lines."""
    if text is None:
        text = WORKFLOW.read_text(encoding="utf-8")
    block = re.search(r"^on:\n((?:[ #].*\n|\n)*)", text, re.M)
    assert block, "ci.yml has no on: block"
    events, name = {}, None
    for line in block.group(1).splitlines():
        line = re.sub(r"(^|\s)#.*", "", line).rstrip()
        if re.match(r"  \w", line):
            name, _, inline = line.strip().partition(":")
            events[name] = [inline.strip()] if inline.strip() else []
        elif line.strip() and name:
            events[name].append(line.strip())
    return events


def test_ci_runs_on_every_pull_request_whatever_its_base():
    events = triggers()
    assert "pull_request" in events, "ci.yml does not run on pull requests"
    pr = " ".join(events["pull_request"])
    for word in ("branches", "branches-ignore", "paths", "paths-ignore"):
        assert word not in pr, f"pull_request is filtered by {word}: {pr}"


def test_ci_keeps_push_to_main_the_schedule_and_the_manual_run():
    events = triggers()
    assert events.get("push") == ["branches:", "- main"]
    assert any(line.startswith("- cron:") for line in events.get("schedule", []))
    assert "workflow_dispatch" in events


def test_a_filtered_pull_request_trigger_is_found():
    text = (
        "on:\n  push:\n    branches:\n      - main\n"
        "  pull_request:\n    branches:\n      - main  # only main\n"
        "  workflow_dispatch:\n\njobs:\n  lint:\n"
    )
    events = triggers(text)
    assert events["pull_request"] == ["branches:", "- main"]
    assert events["workflow_dispatch"] == []
    assert "lint" not in events
    # A filter written on the event's own line counts too.
    inline = triggers("on:\n  pull_request: {branches: [main]}  # main\n  push:\n")
    assert inline["pull_request"] == ["{branches: [main]}"]
    assert inline["push"] == []


def test_the_lint_job_the_agents_point_at_exists():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^  lint:\n(    .*\n)*?    name: lint$", text, re.M)


def test_every_skill_tests_folder_runs_in_ci():
    folders = sorted((REPO / "claude" / "skills").glob("*/tests"))
    assert folders, "no claude/skills/*/tests folder found"
    lines = runner_lines()
    missing = []
    for folder in folders:
        rel = folder.relative_to(REPO).as_posix()
        pattern = re.compile(r"(?<![\w./-])" + re.escape(rel) + r"(?=/|\s|$)")
        if not any(pattern.search(line) for line in lines):
            missing.append(rel)
    assert not missing, (
        "tests folders no line of .github/workflows/ci.yml runs with pytest "
        f"or bash: {missing}"
    )


def trigger_block(name, text=None):
    """The lines nested under one trigger of the workflow's `on:` block."""
    if text is None:
        text = WORKFLOW.read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"  {name}:", line))
    block = []
    for line in lines[start + 1 :]:
        if line.strip() and not line.startswith("    "):
            break
        block.append(line)
    return block


def test_a_branch_filter_under_pull_request_is_seen():
    text = "on:\n  pull_request:\n    branches:\n      - main\n  schedule:\n"
    assert any("branches" in line for line in trigger_block("pull_request", text))


def test_pull_requests_to_any_base_run_ci():
    block = trigger_block("pull_request")
    assert not any(re.match(r"\s*branches(-ignore)?:", line) for line in block), (
        "a branch filter under pull_request skips stacked pull requests (#453)"
    )
    assert any(re.match(r"\s*- main$", line) for line in trigger_block("push"))


# ------------------------------------------------- runners, groups and the gate


def jobs():
    """{job id: its lines} of the workflow, comments taken off."""
    text = WORKFLOW.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    text = re.sub(r"(^|\s)#.*", r"\1", text)
    parts = re.split(r"^  ([\w-]+):$", text, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def evaluate(expression, *, results=(), **contexts):
    """The value of one `${{ }}` expression with these contexts.

    Knows what the workflow uses: names, strings, ==, !=, &&, ||, ! and
    startsWith, failure and contains on needs.*.result. A missing name is
    empty, as in Actions.
    """

    def name(match):
        if match.group(1) is not None:
            return match.group(0)  # a string
        value = contexts
        for key in match.group(0).split("."):
            value = value.get(key, "") if isinstance(value, dict) else ""
        return repr(value)

    code = re.sub(r"!(?!=)", " not ", expression.strip())
    code = code.replace("&&", " and ").replace("||", " or ")
    code = re.sub(r"('[^']*')|\b(?:github|vars)(?:\.\w+)+", name, code)
    code = code.replace("needs.*.result", "results")
    functions = {
        "startsWith": lambda text, lead: text.startswith(lead),
        "failure": lambda: "failure" in results,
        "contains": lambda values, value: value in values,
    }
    return eval(code, {"__builtins__": {}, "results": results, **functions})


def runners(github, **variables):
    """{job id: [the label of each of its runners]}."""
    found = {}
    for job, text in jobs().items():
        found[job] = []
        for label in re.findall(r"runs-on: (.*)$", text, re.M):
            expression = re.fullmatch(r"\$\{\{ (.*) \}\}", label)
            if not expression:
                found[job].append(label)
            elif expression.group(1) != "matrix.runs-on":
                value = evaluate(expression.group(1), github=github, vars=variables)
                found[job].append(value)
        assert found[job], f"{job} names no runner"
    return found


HERE = "o/r"
SET = {"CI_RUNNER": "small", "CI_RUNNER_LARGE": "large", "CI_RUNNER_MACOS": "mac"}
ON_GITHUB = {
    "lint": ["ubuntu-24.04"],
    "tests": ["ubuntu-24.04"] * 8 + ["macos-latest"],
    "hooks-python39": ["ubuntu-24.04"],  # no variable: it needs this image
    "report": ["ubuntu-24.04"],
}


def event(name, ref="feat/x", run=1, **more):
    return {
        "event_name": name,
        "repository": HERE,
        "workflow": "CI",
        "ref": f"refs/heads/{ref}",
        "ref_name": ref,
        "run_id": run,
        "event": {"repository": {"default_branch": "main"}, **more},
    }


def pull_request(number=7, head=HERE, run=1):
    pr = {"number": number, "head": {"repo": {"full_name": head} if head else ""}}
    return event("pull_request", f"{number}/merge", run, pull_request=pr)


OURS = [pull_request(), *(event(n) for n in ("push", "schedule", "workflow_dispatch"))]


@pytest.mark.parametrize("github", OURS, ids=lambda g: g["event_name"])
def test_the_variables_pick_the_runners_and_github_is_the_fallback(github):
    assert runners(github) == ON_GITHUB
    assert runners(github, **SET) == {
        "lint": ["small"],
        "tests": ["large"] * 5 + ["small"] * 3 + ["mac"],
        "hooks-python39": ["ubuntu-24.04"],
        "report": ["small"],
    }
    one = runners(github, CI_RUNNER_LARGE="large")
    tests = ON_GITHUB["tests"]
    assert one == {**ON_GITHUB, "tests": ["large"] * 5 + tests[5:]}


def matrix_rows(text):
    for entry in re.split(r"^          - name: ", text, flags=re.M)[1:]:
        name = entry.splitlines()[0]
        system = "macos" if "'macos-latest'" in entry else "ubuntu"
        assert name.endswith(f", {system}")
        yield name, re.findall(r"^            ([\w-]+): true$", entry, re.M)


def test_each_suite_runs_once_on_linux_and_once_on_macos():
    text = jobs()["tests"]
    assert list(jobs())[0] == "tests"
    assert list(matrix_rows(text)) == [
        ("ship and garden, ubuntu", ["ship"]),
        ("self-check, ubuntu", ["self-check"]),
        ("judge loop, ubuntu", ["judge"]),
        ("kit, ubuntu", ["kit"]),
        ("hooks, ubuntu", ["hooks"]),
        ("installer updates, ubuntu", ["updates"]),
        ("installer, ubuntu", ["installer"]),
        ("docs-writer, ubuntu", ["docs-writer"]),
        ("all, macos", ["all", "docs-writer"]),
    ]
    steps = re.findall(r"^        if: matrix\.([\w-]+) && !cancelled\(\)$", text, re.M)
    assert steps.count("docs-writer") == 4  # packages, cache, browser and tests
    assert sorted([step for step in steps if step != "docs-writer"]) == sorted(
        ["ship", "self-check", "judge", "kit", "hooks", "installer", "updates", "all"]
    )
    side = "bash tests/side-by-side.sh"
    installer = f"{side} claude/hooks/tests/test_*.sh tests/test_*.sh"
    # Compare each Linux script with the Mac globs, including future files.
    linux = re.findall(r"^        run: bash tests/side-by-side.sh (.*)$", text, re.M)

    def scripts(patterns):
        return Counter(
            path for pattern in patterns.split() for path in REPO.glob(pattern)
        )

    assert sum(map(scripts, linux), Counter()) == scripts(
        "claude/hooks/tests/test_*.sh tests/test_*.sh "
        "claude/skills/docs-writer/tests/test_*.sh"
    )
    assert text.count(installer) == 1
    assert installer + " &" in text
    assert 'wait "$shell_pid" || rc=1' in text
    assert f"{side} claude/skills/docs-writer/tests/test_*.sh" in text
    assert "Self-check reports a removed hook" in jobs()["lint"]


def pytest_files(command):
    """Expand the shell's paths, then apply pytest's --ignore-glob."""
    args = shlex.split(command)
    assert args[-3:] == ["--numprocesses=logical", "--dist=worksteal", "--durations=40"]
    ignores = [
        REPO / arg.removeprefix("--ignore-glob=")
        for arg in args
        if arg.startswith("--ignore-glob=")
    ]
    for arg in args[:-3]:
        if arg.startswith("--ignore-glob="):
            continue
        assert not arg.startswith("-"), arg
        for path in REPO.glob(arg):
            files = path.rglob("test_*.py") if path.is_dir() else [path]
            for file in files:
                if not any(fnmatch(file, pattern) for pattern in ignores):
                    yield file


def test_each_kit_and_judge_loop_file_runs_once_per_system():
    text = jobs()["tests"]
    commands = dict(
        re.findall(
            r"^        if: matrix\.([\w-]+) && !cancelled\(\)\n"
            r"        run: python -m pytest -q (.*)$",
            text,
            re.M,
        )
    )
    mac = text.split("if: matrix.all && !cancelled()", 1)[1]
    commands["all"] = re.search(r"python -m pytest -q (.*) \|\| rc=1", mac).group(1)
    pattern = "claude/skills/kit/tests/test_check*.py"
    assert set(commands) == {"ship", "self-check", "judge", "hooks", "kit", "all"}
    assert commands["self-check"].startswith(pattern + " ")
    assert f"--ignore-glob={pattern}" in shlex.split(commands["kit"])
    expected = {
        file
        for skill in ("kit", "judge-loop", "ship", "garden")
        for file in (REPO / "claude/skills" / skill / "tests").rglob("test_*.py")
    }
    expected.update((REPO / "claude/hooks/tests").rglob("test_*.py"))
    for system in ("ubuntu", "macos"):
        counts = Counter(
            file
            for name, suites in matrix_rows(text)
            if name.endswith(f", {system}")
            for suite in suites
            if suite in commands
            for file in pytest_files(commands[suite])
        )
        assert counts == Counter(expected), system


def test_every_job_has_a_time_limit():
    for job, text in jobs().items():
        limits = re.findall(r"^    timeout-minutes: (\d+)$", text, re.M)
        assert len(limits) == 1, f"{job}: a job that hangs would run for six hours"
        assert int(limits[0]) <= 30, job


@pytest.mark.parametrize("head", ["someone/r", ""], ids=["a fork", "a deleted fork"])
def test_a_pull_request_from_a_fork_runs_on_github_whatever_the_variables_say(head):
    assert runners(pull_request(head=head), **SET) == ON_GITHUB


def group(github):
    text = WORKFLOW.read_text(encoding="utf-8")
    block = re.search(r"^concurrency:\n((?:  .*\n)+)", text, re.M).group(1)
    assert "cancel-in-progress: true\n" in block
    line = " ".join(block.split("cancel-in-progress")[0].split())
    parts = re.split(r"\$\{\{(.*?)\}\}", line.removeprefix("group: >- "))
    return "".join(
        str(evaluate(p, github=github)) if i % 2 else p for i, p in enumerate(parts)
    )


def by_hand(ref, run):
    return event("workflow_dispatch", ref, run)


def test_a_newer_run_cancels_the_older_one_of_the_same_branch_only():
    assert group(by_hand("feat/x", 1)) == group(by_hand("feat/x", 2))
    assert group(by_hand("feat/x", 1)) != group(by_hand("feat/y", 2))
    assert group(pull_request(7, run=1)) == group(pull_request(7, run=2))
    assert group(pull_request(7, run=1)) != group(pull_request(8, run=2))
    # A cancelled check on the commit under review blocks its merge.
    assert group(pull_request(7, run=1)) != group(by_hand("feat/x", 2))


@pytest.mark.parametrize("name", ["push", "schedule", "workflow_dispatch"])
@pytest.mark.parametrize("ref", ["main", "release/v0.1.0"])
def test_nothing_cancels_a_run_on_a_base_branch(name, ref):
    others = [event(n, ref, 2) for n in ("push", "schedule", "workflow_dispatch")]
    others += [pull_request(7), by_hand("feat/x", 2)]
    assert group(event(name, ref, 1)) not in [group(o) for o in others]


def test_every_job_is_there_from_the_start_and_counts():
    """The merge gate reads the checks a pull request has. A job that waits for
    another shows no check until that one is done, and a job that may fail
    reads as passed: neither may happen to a job that tests something."""
    found = jobs()
    waiting = {
        job for job, text in found.items() if re.search(r"^    needs:", text, re.M)
    }
    assert waiting == {"report"}
    assert "continue-on-error" not in "".join(found.values())
    needs = re.search(r"^    needs: \[(.*)\]$", found["report"], re.M).group(1)
    assert sorted(needs.split(", ")) == sorted(set(found) - {"report"})
    # Without a status function Actions adds an implicit success() check.
    assert re.search(r"^    if: .*\bfailure\(\)", found["report"], re.M)
    assert "issues: write" in found["report"]


@pytest.mark.parametrize("github", OURS, ids=lambda g: g["event_name"])
def test_report_runs_only_for_failed_or_cancelled_scheduled_jobs(github):
    found = jobs()
    condition = re.search(r"^    if: \$\{\{ (.*) \}\}$", found["report"], re.M).group(1)
    outcomes = ("success", "failure", "cancelled", "skipped")
    for results in product(outcomes, repeat=len(found) - 1):
        expected = github["event_name"] == "schedule" and any(
            result in ("failure", "cancelled") for result in results
        )
        assert evaluate(condition, github=github, results=results) is expected, results


def test_a_run_takes_two_macos_jobs_at_most():
    assert str(ON_GITHUB).count("macos-latest") == 1
    text = jobs()["tests"]
    assert text.index("if: matrix.all && !cancelled()") < text.index(
        "pip install --user -r tests/requirements.txt"
    )
    assert "uses: actions/cache@" in text
    # Run the actual shell block with stand-ins for a three-core Mac and
    # both suites. Neither failure may be lost, even under Actions' bash -e.
    step = text.split("if: matrix.all && !cancelled()\n        run: |\n")[1]
    step = step.split("\n      - name:", 1)[0]
    for shell, python in product((0, 1), repeat=2):
        stubs = f"""
        git() {{ :; }}
        sysctl() {{ echo 3; }}
        bash() {{ echo shell; return {shell}; }}
        python() {{ echo "python $PYTEST_XDIST_AUTO_NUM_WORKERS"; return {python}; }}
        """
        done = subprocess.run(
            ["bash", "-e", "-c", stubs + step], text=True, capture_output=True
        )
        assert sorted(done.stdout.splitlines()) == ["python 6", "shell"], done
        assert done.returncode == (shell or python), done


def test_the_python_tests_start_one_worker_per_core():
    lines = [x for x in runner_lines() if "-m pytest" in x]
    assert lines
    for line in lines:
        assert "--numprocesses=logical" in line and "--maxprocesses" not in line


def side_by_side(*tests):
    return subprocess.run(
        ["bash", str(REPO / "tests" / "side-by-side.sh"), *map(str, tests)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_shell_tests_run_at_the_same_time_and_one_failure_fails_the_run(tmp_path):
    # Each waits for the other: one after another, both would give up.
    for me, other, code in (("a", "b", 0), ("b", "a", 3)):
        (tmp_path / f"{me}.sh").write_text(
            f"touch '{tmp_path}/{me}'\n"
            f"for _ in $(seq 100); do [ -e '{tmp_path}/{other}' ] && break; "
            "sleep 0.1; done\n"
            f"[ -e '{tmp_path}/{other}' ] || exit 9\necho 'out of {me}'\nexit {code}\n"
        )
    a, b = tmp_path / "a.sh", tmp_path / "b.sh"
    done = side_by_side(a, b)
    assert done.returncode == 1, done
    assert f"=== {a}: exit 0" in done.stdout and "out of a" in done.stdout
    assert f"=== {b}: exit 3" in done.stdout and "out of b" in done.stdout
    assert done.stderr == f"FAILED: {b}\n"
    b.write_text("exit 0\n")
    done = side_by_side(a, b)
    assert (done.returncode, done.stderr) == (0, ""), done
    assert done.stdout.endswith("2 shell tests passed\n")


def test_side_by_side_refuses_a_missing_test_and_an_empty_list(tmp_path):
    assert side_by_side().returncode == 2
    done = side_by_side(tmp_path / "gone.sh")
    assert done.returncode == 2 and "no such test" in done.stderr
