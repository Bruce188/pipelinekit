"""loop.py: the T3 decision. After a round is counted, the strongest model joins
the panel when the judges disagree, a judge scores the risk medium or high, the
work touches a high-risk path, or the branch makes a release PR."""
# ruff: noqa: F403, F405

from __future__ import annotations

import fnmatch
import importlib
import sys

from loop_modes import *

STEP = {"L": 0, "M": 1, "H": 2}
NO_IMPORT = (
    "the release check could not run (the ship skill is not installed next to "
    "judge-loop)"
)


def high_risk_patterns(st):
    for entry in st["switches"]:
        if entry.get("key") == "High risk":
            return entry["value"]
    return []


def path_listed(patterns, path):
    """`dir/` is everything below that folder, anything else a glob on the whole
    lowercased path (`*` also crosses `/`)."""
    low = path.lower()
    return any(
        low.startswith(p) if p.endswith("/") else fnmatch.fnmatchcase(low, p)
        for p in patterns
    )


def ship_gates():
    """The ship skill's release rules, or None when they cannot be imported."""
    folder = str(skill_dir().parent / "ship")
    if folder not in sys.path:
        sys.path.append(folder)
    try:
        return importlib.import_module("ship_gates")
    except Exception:  # noqa: BLE001 - any failure fails closed: T3 runs
        return None


def default_branch(ctx):
    head = f"refs/remotes/{ctx.remote}/HEAD"
    target = ctx.git.out("symbolic-ref", "-q", head, ok=(0, 1, 128))
    prefix = f"refs/remotes/{ctx.remote}/"
    return target[len(prefix) :] if target.startswith(prefix) else ""


def round_paths(loop):
    rnd = loop.st["rounds"][-1]
    rows, _ = changed_rows(loop.ctx, rnd["base_sha"], rnd["commit"], "..")
    return [path for path, _, _ in rows]


def base_texts(loop):
    ref = loop.st["base_ref"]
    texts = []
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md") if ref else ():
        proc = loop.ctx.git.run("cat-file", "blob", f"{ref}:{rel}", ok=(0, 128))
        if proc.returncode == 0 and len(proc.stdout) <= MAX_TEXT_FILE:
            texts.append(proc.stdout.decode("utf-8", "replace"))
    return texts


def release_reason(loop, paths):
    """Why the work branch makes a release PR; '' when it does not."""
    gates = ship_gates()
    if gates is None:
        return NO_IMPORT
    st = loop.st
    branch, base = st["branch"], st["base"]
    why = gates.release_branches(branch, base, default_branch(loop.ctx)) if base else ""
    if why:
        return clean(why)
    files, branches = gates.project_lines(base_texts(loop))
    for name in (branch, base):
        if name and gates.listed(branches, name):
            return f"{show_branch(name)} is a release branch of this project"
    for path in paths:
        if gates.listed(files, path, names=True):
            return f"{show_path(path)} is a release file of this project"
    return ""


def tier3_reasons(loop, results):
    """The T3 cases of the round just counted, as helper text."""
    # the judges of the round just counted: combined ones in a middle round
    panel = [r for r in loop.st["rounds"][-1]["scores"] if r != "strongest"]
    readers = [r for r in panel if r in results]
    data = {r: results[r][1] for r in readers}
    reasons = []
    # the round's scores hold the 10 of a judge skipped on its earlier 10
    scores = loop.st["rounds"][-1]["scores"]
    approves = [r for r in panel if scores.get(r) == 10]
    blocks = [r for r in readers if data[r]["blocking"]]
    if approves and blocks:
        reasons.append(
            f"disagreement: {approves[0]} approves while {blocks[0]} names a blocker"
        )
    steps = [STEP[data[r]["risk"]] for r in readers]
    if steps and max(steps) - min(steps) > 1:
        reasons.append("disagreement: risk scores L and H, more than one step apart")
    raised = [f"{r} {data[r]['risk']}" for r in readers if data[r]["risk"] != "L"]
    if raised:
        reasons.append(f"medium or high risk: {', '.join(raised)}")
    if loop.kind != "build":
        return reasons
    paths = round_paths(loop)
    patterns = high_risk_patterns(loop.st)
    hits = [p for p in paths if path_listed(patterns, p)]
    if hits:
        more = f" and {len(hits) - 1} more" if len(hits) > 1 else ""
        reasons.append(f"high-risk path: {show_path(hits[0])}{more}")
    why = release_reason(loop, paths)
    if why:
        reasons.append(f"release PR: {why}")
    return reasons


def tier3_step(loop, results):
    """Apply the T3 decision to the state: (the T3: line, escalated)."""
    st = loop.st
    n = st["rounds"][-1]["n"]
    t3 = st.get("tier3") or {}
    if t3:
        why = "; ".join(t3["reasons"])
        return f"T3: on the panel since round {t3['round']} ({why}).", False
    reasons = tier3_reasons(loop, results)
    if not reasons:
        if st["outcome"] not in ("done", "budget"):
            return "T3: no case in this round.", False
        cases = "no disagreement, no medium or high risk"
        if loop.kind == "build":
            cases += ", no high-risk path, not a release PR"
        return f"T3: no case ({cases}); the loop ends without T3.", False
    st["tier3"] = {"round": n, "reasons": reasons}
    st["panel"].append("strongest")
    why = "; ".join(reasons)
    line = f"T3: runs in round {n + 1}: {why}."
    at_ten = st["outcome"] == "done" or (st["outcome"] == "open" and st["final"])
    # a budget end leaves items open: one more round, so T3 still runs
    if not at_ten and st["outcome"] != "budget":
        return line, False
    st["outcome"] = "open"
    if n >= st["budget"]:
        st["budget"] = n + 1
        note = {"round": n, "action": "t3", "text": "one more round for T3"}
        st["notes"].append(note)
    return line, at_ten


def escalated_line(st):
    t3 = st["tier3"]
    return (
        f"Escalated: every judge is at 10; T3 runs in round {t3['round'] + 1} "
        f"({'; '.join(t3['reasons'])}). Next: loop.py brief; the strongest judge "
        "reads the whole work."
    )
