"""A draft with a green base may still be waiting for its own CI run."""

from ship_fixtures import check


def test_skipped_draft_does_not_report_the_base_as_a_full_run(sb):
    sb.workflow()
    sb.passed()
    sb.state(pr=sb.pr(statusCheckRollup=[check("lint", "SKIPPED")]))
    done = sb.ship("merge", "--dry-run")
    assert done.returncode == 0, done.stdout
    assert "Full test run: CI starts once the draft is ready" in done.stdout
    assert "nothing to run on this machine" not in done.stdout
