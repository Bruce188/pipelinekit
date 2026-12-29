"""Follow the steps printed by the loop, in a real checkout with a local origin."""

from loop_fixtures import BRANCH
from test_loop_messages import fake_gh, pr


def advice(run):
    assert "Next: " in run.last, run
    return run.last.split("Next: ")[1]


def test_finish_deleted_branch(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    fake_gh(sb, prs=[dict(pr(7, "MERGED"), headRefOid=sb.head())])
    sb.git("switch", "main")
    sb.git("branch", "-D", BRANCH)
    assert sb.run("abandon", "--note", "merged", "--kind", "build").code == 2
    step = advice(sb.run("finish"))
    restore, checkout = step.rstrip(".").split(", then ")
    sb.git(*restore.split()[1:])
    sb.git("switch", checkout.split()[-1])
    assert sb.run("finish").code == 0
