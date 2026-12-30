"""Regression cases for restart reports and Stop hook state."""

from test_fresh_session import call, transcript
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
