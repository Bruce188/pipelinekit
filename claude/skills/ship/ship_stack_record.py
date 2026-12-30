"""Locate the build record for a lower pull request in a finished stack."""

from ship_base import slug
from ship_judged import COMMIT, linked
from ship_stack import JUDGED, find_stack, stack_states


def lower_record(repo, number):
    """Use a finished stack's last head for a lower PR without its own record."""
    states, _ = stack_states(repo)
    found = find_stack(states, number)
    if not found:
        return None
    path, st = found
    entries = st["stack"]["prs"]
    top = entries[-1]
    if (
        st.get("outcome") not in JUDGED
        or not isinstance(st.get("branch"), str)
        or not isinstance(st.get("commit"), str)
        or not COMMIT.fullmatch(st["commit"])
        or st.get("branch") != top.get("branch")
        or st.get("base") != st["stack"].get("base")
        or not any(
            e.get("pr") == number and e.get("branch") == repo.branch
            for e in entries[:-1]
        )
    ):
        return None
    root = path.parents[4]
    name = slug(st["branch"])
    if path != root / "docs" / "loops" / name / "build" / "state.json" or linked(
        root, name
    ):
        return None
    rounds = st.get("rounds")
    if not isinstance(rounds, list) or not rounds or not isinstance(rounds[-1], dict):
        return None
    heads = rounds[-1].get("heads")
    if not isinstance(heads, dict) or heads.get(str(top.get("pr"))) != st.get("commit"):
        return None
    return (
        root,
        f"docs/loops/{name}/build",
        dict(st, commit=heads.get(str(number)), branch=repo.branch),
    )
