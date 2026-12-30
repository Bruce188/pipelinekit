"""Acceptance and merge checks for partial work."""

import pytest
from ship_fixtures import ref, ship
from test_ship_accept import acceptance_gate, record_pass


def test_follow_up_on_closed_issue_beside_partial_issue(sb):
    pr = sb.pr(
        body="Part of #1\nCovers: one\nCloses #2", closingIssuesReferences=[ref(2)]
    )
    bodies = {"1": "- [ ] one\n- [ ] later", "2": "- [ ] check"}
    sb.state(pr=pr, bodies=bodies)
    assert record_pass(sb).returncode == 0
    bodies["2"] += " #12"
    sb.state(pr=pr, bodies=bodies, issues={"12": "OPEN"})
    result = acceptance_gate(sb)
    assert result["state"] == "pass", result
    assert "1 left for later" in result["detail"]


def test_interrupted_watch_restores_draft(sb, monkeypatch):
    sb.passed()
    monkeypatch.chdir(sb.work)
    for key in ("PATH", "FAKE_GH", "HOME", "SHIP_POLL_SECONDS"):
        monkeypatch.setenv(key, sb.env[key])

    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(ship, "watch", interrupt)
    with pytest.raises(KeyboardInterrupt):
        ship.main(["merge", "--stay"])
    assert sb.calls("pr ready") == [
        ["pr", "ready", "7"],
        ["pr", "ready", "7", "--undo"],
    ]
    assert not sb.calls("pr merge")


def test_standalone_list_item_starts_coverage(sb):
    pr = sb.pr(
        body="Part of #1\n- Notes\n- Covers: one",
        bodyHTML="<p>Part of #1</p><ul><li>Notes</li><li>Covers: one</li></ul>",
        closingIssuesReferences=[],
    )
    sb.state(pr=pr, bodies={"1": "- [ ] one\n- [ ] later"})
    done = record_pass(sb)
    assert done.returncode == 0, done.stderr
    assert "1 left for later" in acceptance_gate(sb)["detail"]


@pytest.mark.parametrize("line", ["Closes #4", "Part of #1", "Covers: one"])
def test_empty_rendering_after_open_comment(line):
    from ship_links import declarations

    found, error = declarations("<!-- note\n\n" + line, "", "o/r")
    assert found is None
    assert "line 3" in error and "close the comment" in error
    assert "Run the command again" not in error


@pytest.mark.parametrize(
    ("body", "html"),
    [
        ("**Closes** #4", "<strong>Closes</strong> #4"),
        ("Closes [#4](url)", 'Closes <a href="url">#4</a>'),
        (
            "Closes <https://github.com/o/r/issues/4>",
            "Closes https://github.com/o/r/issues/4",
        ),
        (
            "Closes https://github.com/o/r/pull/4",
            'Closes <a class="issue-link" href="https://github.com/o/r/pull/4">#4</a>',
        ),
    ],
)
def test_unconfirmed_reference_suggests_plain_text(body, html):
    from ship_links import declarations

    found, error = declarations(body, f"<p>{html}</p>", "o/r")
    assert found is None
    assert "plain text" in error and "Closes #N" in error


def test_shipping_guide_distinguishes_follow_ups_from_partial_names():
    from test_skill_text import SHIPPING

    guide = SHIPPING.read_text(encoding="utf-8")
    assert "A number written on a criterion line does not change" not in guide
    assert "unique" in guide and "trailing follow-up" in guide
