"""Rule documentation, history, garden report and ship merge guidance."""

import json
import os
import re
import runpy
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
ANCHOR = "rule-ids-and-the-event-log"


def test_the_components_page_names_the_newer_rules_and_links_to_the_list():
    text = (REPO / "docs-source" / "components.md").read_text(encoding="utf-8")
    (line,) = [ln for ln in text.splitlines() if f"hooks.html#{ANCHOR}" in ln]
    assert "`git.force-push`" in line and "`git.config-indirect`" in line
    rules = (REPO / "docs-source" / "hooks.md").read_text(encoding="utf-8")
    assert "| `git.force-push` |" in rules and "| `git.config-indirect` |" in rules


def test_the_link_leads_to_the_heading_on_the_rendered_page():
    pages = REPO / "documentation"
    assert f'hooks.html#{ANCHOR}"' in (pages / "components.html").read_text("utf-8")
    assert f'id="{ANCHOR}"' in (pages / "hooks.html").read_text("utf-8")


REPORT = REPO / "claude/skills/kit/rules.py"


def test_rule_history_covers_hook_literals_and_documented_ids(tmp_path):
    hooks = REPO / "claude/hooks"
    sources = [*hooks.glob("*.py"), *(hooks.parent / "git-hooks").glob("*")]
    literals = set()
    # Python literals, bracketed warnings and the shell hooks' kitlog arguments.
    rule = r"([a-z-]+\.[a-z0-9-]+)"
    for path in sources:
        source = path.read_text("utf-8")
        literals.update(re.findall(r"""["']""" + rule + r"""["']""", source))
        literals.update(re.findall(r"\[" + rule + r"\]", source))
        literals.update(re.findall(r"(?:kitlog \w+ |id=)" + rule, source))
    docs = (REPO / "docs-source/hooks.md").read_text("utf-8")
    ids = set(re.findall(r"^\| `([a-z-]+\.[a-z0-9-]+)` \| `", docs, re.M))
    other = {
        "core.hookspath",
        "core.ignorecase",
        "github.com",
        "go.sum",
        "push.default",
        "remote.pushdefault",
    }
    ids.update(
        x
        for x in literals - other
        if not x.endswith((".py", ".md", ".json", ".jsonl", ".yml", ".exe", ".txt"))
    )
    rows = re.findall(
        r"^([a-z-]+\.[a-z0-9-]+) (\S+) (\S+) (.+)$", REPORT.read_text("utf-8"), re.M
    )
    assert {row[0] for row in rows} == ids
    assert len(rows) == len(ids)
    result = report(tmp_path)
    assert result.returncode == 0
    output = result.stdout.splitlines()[2:]
    assert len(output) == len(rows)
    for rule_id, added, policy, reason in rows:
        assert any(
            row.startswith(f"{rule_id} {added} ") and row.endswith(reason)
            for row in output
        )
        assert date.fromisoformat(added).isoformat() == added
        assert (
            policy in ("keep", "review", "keep/unlogged", "review/unlogged")
            and reason.strip()
        )


def report(tmp_path):
    return subprocess.run(
        [sys.executable, str(REPORT)],
        capture_output=True,
        text=True,
        env=dict(os.environ, PIPELINEKIT_STATE_DIR=str(tmp_path)),
    )


def event(day, call="", hook="bash-guard", rule="git.no-verify"):
    return (
        json.dumps(
            dict(
                ts=f"2026-12-{day:02}T00:00:00Z",
                hook=hook,
                kind="block",
                rule=rule,
                tool_use_id=call,
                reason="PRIVATE",
                command="PRIVATE",
            )
        )
        + "\n"
    )


def test_rules_across_hooks_and_rotation(tmp_path):
    (tmp_path / "events.jsonl.1").write_text(event(3, "a") + event(1))
    (tmp_path / "events.jsonl").write_text(
        event(4, "a", "other") + event(2) + event(2, "a", rule="git.push-protected")
    )
    result = report(tmp_path)
    assert result.returncode == 0 and "PRIVATE" not in result.stdout
    lines = result.stdout.splitlines()
    assert "2026-12-01T00:00:00Z to 2026-12-04T00:00:00Z" in lines[0]
    rows = {line.split()[0]: line for line in lines[2:]}
    assert "3 2026-12-04T00:00:00Z frequent" in rows["git.no-verify"]
    assert "1 2026-12-02T00:00:00Z" in rows["git.push-protected"]
    for rule in (
        "git.push-protected",
        "pre-push.protected-branch",
        "sql.destructive",
        "pre-commit.secret",
        "git.never-stage",
    ):
        assert "kept" in rows[rule]
    assert "never" in rows["sql.destructive"]
    assert "unlogged" in rows["pre-commit.file-size-over"]
    assert "2026-11-10" in rows["git.no-verify"]
    assert "Bypassing hooks" in rows["git.no-verify"]
    assert "never" in rows["git.bulk-staging"]


def test_unknown_ids_are_bounded_and_set_the_period(tmp_path):
    assert "no events" in report(tmp_path).stdout
    log = tmp_path / "events.jsonl"
    log.write_text(
        "".join(event(1, rule=f"old.r{i}") for i in range(12)) + event(5, rule="old.r0")
    )
    result = report(tmp_path)
    assert result.returncode == 0 and not result.stderr
    lines = result.stdout.splitlines()
    assert "2026-12-01T00:00:00Z to 2026-12-05T00:00:00Z" in lines[0]
    assert "13 events" in lines[-1] and "unknown" in lines[-1]
    assert len(set(re.findall(r"old\.r\d+", lines[-1]))) == 10
    assert "PRIVATE" not in result.stdout


def test_bad_lines_are_skipped_per_file(tmp_path):
    (tmp_path / "events.jsonl.1").write_bytes(
        b'{"cut":\n{}\n'
        + event(1).replace("PRIVATE", "x" * 2048).encode()
        + event(2).encode()
    )
    (tmp_path / "events.jsonl").write_bytes(
        event(3).encode().replace(b"PRIVATE", b"\xff")
        + event(4, rule="bad.id\n").encode()
        + event(5, rule="PRIVATE text").encode()
        + event(6).encode()
    )
    result = report(tmp_path)
    assert result.returncode == 0 and not result.stderr
    assert "events.jsonl.1 skipped 3" in result.stdout
    assert "events.jsonl skipped 3" in result.stdout
    assert "2026-12-02T00:00:00Z to 2026-12-06T00:00:00Z" in result.stdout
    assert "2 2026-12-06T00:00:00Z" in result.stdout
    assert "PRIVATE" not in result.stdout


def test_bad_file_does_not_hide_the_other_log(tmp_path):
    old = tmp_path / "events.jsonl.1"
    old.mkdir()
    (tmp_path / "events.jsonl").write_text(event(4))
    result = report(tmp_path)
    assert result.returncode == 0 and not result.stderr
    assert "events.jsonl.1 is not a regular file" in result.stdout
    assert "1 2026-12-04T00:00:00Z" in result.stdout
    old.rmdir()
    old.write_text(event(1) + "x" * 4_000_000 + "\n" + event(2))
    result = report(tmp_path)
    assert result.returncode == 0 and not result.stderr
    assert "events.jsonl.1 exceeds" in result.stdout
    assert "2026-12-02T00:00:00Z to 2026-12-04T00:00:00Z" in result.stdout
    assert "2 2026-12-04T00:00:00Z" in result.stdout


def test_unreadable_log_does_not_stop_garden(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path))
    monkeypatch.syspath_prepend(str(REPORT.parent))
    old = tmp_path / "events.jsonl.1"
    old.touch()
    (tmp_path / "events.jsonl").write_text(event(4))
    original = Path.open

    def denied(path, *args, **kwargs):
        if path == old:
            raise PermissionError("PRIVATE")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied)
    runpy.run_path(str(REPORT), run_name="__main__")
    out, err = capsys.readouterr()
    assert "cannot read events.jsonl.1" in out and "PermissionError" in out
    assert "1 2026-12-04T00:00:00Z" in out
    assert not err and "PRIVATE" not in out


def test_garden_loads_the_rule_report():
    skill = (REPO / "claude/skills/garden/SKILL.md").read_text("utf-8")
    command = 'python3 "${CLAUDE_SKILL_DIR}/../kit/rules.py"'
    assert f"!`{command}`" in skill
    assert f"Bash({command})" in skill.split("---")[1]


@pytest.mark.parametrize(
    "page,sentence",
    [
        ("claude/skills/ship/SKILL.md", "Merge only with `ship.py merge`"),
        ("claude/CLAUDE.md.template", "then merge with `ship.py merge` once CI is"),
        ("docs-source/hooks.md", "merges only through `ship.py merge`"),
        ("docs-source/shipping.md", "Claude merges only with `ship.py merge`"),
        ("docs-source/upgrading.md", "## Merges only through ship.py merge"),
    ],
)
def test_the_pages_say_that_only_ship_py_merges(page, sentence):
    assert sentence in (REPO / page).read_text(encoding="utf-8")


def test_the_merge_rule_leads_to_its_section_on_the_rendered_pages():
    pages = REPO / "documentation"
    hooks = (pages / "hooks.html").read_text("utf-8")
    assert 'id="merges-and-github-writes"' in hooks
    assert hooks.count('href="#merges-and-github-writes"') >= 2
    for page in ("shipping.html", "upgrading.html"):
        text = (pages / page).read_text("utf-8")
        assert "hooks.html#merges-and-github-writes" in text, page


def test_unknown_rule_counts_one_refusal_across_hooks(tmp_path):
    (tmp_path / "events.jsonl").write_text(
        event(1, "same", rule="old.rule") + event(2, "same", "other", "old.rule")
    )
    assert "1 event with rule" in report(tmp_path).stdout


def test_report_loads_its_helpers_with_safe_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    assert "stop.quick-check" in report(tmp_path).stdout
