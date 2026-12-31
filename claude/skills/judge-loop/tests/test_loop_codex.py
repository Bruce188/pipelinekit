"""Project Codex policy at loop start."""

import pytest


@pytest.mark.parametrize(("setting", "used"), [("wait", "wait"), ("later", "opus")])
def test_start_records_and_reports_codex_at_limit(sb, setting, used):
    sb.on_base("CLAUDE.md", f"Codex at limit: {setting}\n")
    run = sb.start_build()
    assert f"switch used: Codex at limit: {used} (CLAUDE.md:1 on main)" in run.lines
    assert [(s["key"], s["value"]) for s in sb.state()["switches"]] == [
        ("Codex at limit", used)
    ]
    if setting != used:
        note = "unknown Codex at limit value 'later', using opus"
        assert note in "\n".join(run.lines)
