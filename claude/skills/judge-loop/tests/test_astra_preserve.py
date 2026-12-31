"""Recovery from unusual checkout layouts."""

import json

from test_astra import box, build  # noqa: F401


def test_pipe_refusal_logged(box):  # noqa: F811
    code, out = build(box, FAKE_SCRIPT='os.mkfifo(".gitignore")')
    assert code == 5 and "astra.hold-back" in out
    events = (box["tmp"] / "state" / "events.jsonl").read_text()
    assert json.loads(events.splitlines()[-1])["rule"] == "astra.hold-back"
    assert ".gitignore" not in events
