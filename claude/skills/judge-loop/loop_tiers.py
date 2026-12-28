"""loop.py: the T3 decision. After a round is counted, the strongest model joins
the panel when the judges disagree, a judge scores the risk medium or high, the
work touches a high-risk path, or the branch makes a release PR."""
# ruff: noqa: F403, F405

from __future__ import annotations

import fnmatch
import importlib
import json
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


def round_base(st):
    """The base of the round before (in round 1 the one of start)."""
    return st["rounds"][-1]["base_sha"] if st["rounds"] else st["base_sha"]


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


def counted_result(loop, rnd, role):
    """Read the result the round counted, including a skipped judge's earlier read."""
    m = rnd.get("skipped", {}).get(role, rnd["n"])
    rel = f"judge/r{m}_{role}.json"
    data = loop.read(rel, MAX_RESULT + 1)
    if data and sha256(data) == rnd["results"][role]:
        try:
            result = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError):
            result = None
        if isinstance(result, dict):
            return result
    raise Exit(
        2,
        f"Error: {show_path(loop.rel + '/' + rel)} is not the result that was "
        "counted. Next: tell the user; loop.py abandon, then loop.py start again.",
    )


def tier3_reasons(loop, results):
    """The T3 cases of the round just counted, as helper text."""
    # the judges of the round just counted: combined ones in a middle round
    rnd = loop.st["rounds"][-1]
    panel = [r for r in rnd["scores"] if r != "strongest"]
    readers = [r for r in panel if r in results]
    data = {r: results[r][1] for r in readers}
    reasons = []
    blocks = [r for r in readers if data[r]["blocking"]]
    if blocks:
        for role in panel:
            result = data[role] if role in data else counted_result(loop, rnd, role)
            if result.get("verdict") == "APPROVE":
                reasons.append(
                    f"disagreement: {role} approves while {blocks[0]} names a blocker"
                )
                break
    steps = [STEP[data[r]["risk"]] for r in readers]
    if steps and max(steps) - min(steps) > 1:
        reasons.append("disagreement: risk scores L and H, more than one step apart")
    raised = [f"{r} {data[r]['risk']}" for r in readers if data[r]["risk"] != "L"]
    if raised:
        reasons.append(f"medium or high risk: {', '.join(raised)}")
    if loop.kind != "build":
        return reasons
    return reasons + work_reasons(loop, rnd["base_sha"], rnd["commit"])


def work_reasons(loop, base_sha, commit):
    """The T3 cases of the work base_sha..commit: a high-risk path, a release PR."""
    rows, _ = changed_rows(loop.ctx, base_sha, commit, "..")
    paths = [path for path, _, _ in rows]
    reasons = []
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
    reasons = tier3_reasons(loop, results)
    st["rounds"][-1]["t3"] = reasons
    if t3:
        why = "; ".join(t3["reasons"])
        return f"T3: on the panel since round {t3['round']} ({why}).", False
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


def judge_model(loop, role, mode):
    """(model, why) of a briefed judge: the strongest judge runs on Opus only for
    a re-check of fixes when no round since its last read shows a T3 case."""
    if role == "codex":
        return "codex", "second model family"
    if role != "strongest":
        return "opus", "T2 judge"
    st = loop.st
    m = last_counted(st, role)
    if not m:
        t3 = st.get("tier3") or {}
        if t3:
            why = clean("; ".join(t3["reasons"]))
            return "fable", f"T3 called after round {t3['round']}: {why}"
        return "fable", "T3 reads the whole work"
    pending = st["pending"]
    if loop.kind == "build" and pending["base_sha"] != round_base(st):
        return "fable", "base moved"
    if st.get("final"):
        return "fable", "final full read"
    if mode != "changes":
        return "fable", "T3 reads the whole work"
    if loop.kind == "build":
        reasons = work_reasons(loop, pending["base_sha"], pending["commit"])
        if reasons:
            return "fable", f"T3 case in the work: {clean('; '.join(reasons))}"
    for rnd in st["rounds"][m - 1 :]:
        if "t3" not in rnd:
            return "fable", f"round {rnd['n']} has no T3 record"
        if rnd["t3"]:
            return (
                "fable",
                f"T3 case in round {rnd['n']}: {clean('; '.join(rnd['t3']))}",
            )
    last = len(st["rounds"])
    if m == last:
        return "opus", f"re-checks the fixes of round {m}; no T3 case in it"
    return (
        "opus",
        f"re-checks the fixes since round {m}; no T3 case in rounds {m} to {last}",
    )
