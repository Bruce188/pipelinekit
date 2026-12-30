"""Regression cases for restart reports and Stop hook state."""

from test_fresh_session import call, run, transcript
from test_fresh_session import home as home
from test_restart_size import boundary, kit_lines, summary


def test_no_parts_without_both_sizes(tmp_path):
    folder = tmp_path / "projects/project"
    folder.mkdir(parents=True)
    for start, end in (
        (boundary(compactMetadata=None), call(80_000)),
        (boundary(), {"type": "assistant"}),
    ):
        transcript(folder, start, summary(), end)
        assert kit_lines(tmp_path) == []


def test_date_without_time_cannot_establish_a_half_hour_gap(home, tmp_path):
    rows = [boundary(at="2026-01-05"), call(40_000)] * 2
    assert run(home, transcript(tmp_path, *rows)) is None


def test_sdk_entrypoint_before_tail(home, tmp_path):
    path = transcript(
        tmp_path,
        boundary(),
        call(150_000, entrypoint="sdk-cli"),
        {"type": "progress", "data": "x" * 4_300_000},
    )
    assert run(home, path) is None


def test_background_launch_with_json_whitespace(home, tmp_path):
    from test_fresh_session import background, prompt

    path = transcript(
        tmp_path, prompt("p"), call(20_000), call(120_000, background("job"))
    )
    path.write_bytes(path.read_bytes().replace(b'":true', b'":\ttrue'))
    assert run(home, path) is None
