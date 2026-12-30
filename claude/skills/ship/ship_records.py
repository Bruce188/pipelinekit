"""The records of a branch as a set of files that can travel, and what each proves.

A record set holds the ended judge loop of a branch, its acceptance test
record, or both, with a manifest that binds them to one repository, one branch
and one commit and names every file with its size and sha256. `pack` makes one
from a checkout, `unpack` reads one and refuses anything that does not fit,
`newer_loop` and `join_rounds` decide what it may replace. ship_transfer.py
moves a set to another machine.

The gates never read this module's word: an imported record is written where a
local one lies and ship_judged.py and ship_gates.py read it by the same rules.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import hashlib
import json
import re

from ship_base import *
from ship_judged import (
    COMMIT,
    FINISHED,
    MAX_STATE,
    MAX_TEXT_FILE,
    UNFINISHED,
    Unreadable,
    checked,
    is_int,
    read_plain,
    show_branch,
)
from ship_judged import clean as show

RECORDS = 1  # the schema of the manifest
MANIFEST = "manifest.json"
STATE, TESTED, COMBINED = "state.json", "uat.json", "combined.json"
# The loop's own notes the gates and `loop.py status` read, by their name in
# the export. The judges' answers, the diffs and the tester's report stay home.
NOTES = {
    "changes.md": "changes.md",
    "questions.md": "questions.md",
    "leftovers.md": "leftovers/all.md",
    "followups.md": "followups.md",
    "scorecard.md": "scorecard.md",
}
LIMITS = {MANIFEST: 64 * 1024, STATE: MAX_STATE, TESTED: MAX_TEXT_FILE}
NAMES = (MANIFEST, STATE, TESTED, COMBINED, *NOTES)
STAMP = "imported"
ORIGIN = "refs/remotes/origin/"
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?")
WHEN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
MADE_IN = ("a cloud session", "another machine")
HEX64 = re.compile(r"[0-9a-f]{64}")


class Refused(Exception):
    """A record that is not taken, or not sent; the text is the reason."""


def limit_of(name):
    return LIMITS.get(name, MAX_TEXT_FILE)


def dump(value):
    return (json.dumps(value, indent=1, sort_keys=True) + "\n").encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- one checkout


def loop_folder(repo):
    return repo.root / "docs" / "loops" / slug(repo.branch) / "build"


def parse(data, what):
    try:
        found = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused(f"{what} is not readable JSON") from None
    if not isinstance(found, dict):
        raise Refused(f"{what} is not a JSON object")
    return found


def read_file(path, limit, what):
    """The bytes of a record file here, None without one; a link or a file that
    is too large is refused."""
    data = read_plain(path, limit)
    if data is False:
        raise Refused(f"{what} is a link, not a regular file, or too large")
    return data


def local_loop(repo):
    """The state of the branch's build loop in this checkout, or None."""
    rel = f"docs/loops/{slug(repo.branch)}/build/state.json"
    data = read_file(loop_folder(repo) / STATE, MAX_STATE, rel)
    return None if data is None else parse(data, rel)


def local_rounds(repo):
    """The acceptance record of the branch in this checkout, or None."""
    rel = repo.record_file.relative_to(repo.root).as_posix()
    data = read_file(repo.record_file, MAX_TEXT_FILE, rel)
    return None if data is None else parse(data, rel)


# ---------------------------------------------------------------- the parts


def check_loop(st, branch):
    """An ended build loop of `branch`, whole; Refused with the reason."""
    try:
        good = checked(st)
    except (Unreadable, KeyError, TypeError, AttributeError):
        raise Refused("the judge loop's record is not complete") from None
    if good is None:
        raise Refused("the judge loop's record is from another version of the kit")
    if st["kind"] != "build":
        raise Refused("the judge loop's record is for a plan, not for a build")
    if st["branch"] != branch or st.get("name") != slug(branch):
        raise Refused(
            f"the judge loop's record is for {show_branch(show(st['branch']))}, "
            f"not for {show_branch(branch)}"
        )
    outcome = st["outcome"]
    if outcome not in FINISHED + UNFINISHED:
        raise Refused("the judge loop's record has no known outcome")
    if outcome in ("open", "stalled", "abandoned") or st["pending"]:
        raise Refused(f"the judge loop has not ended ({outcome}): end it first")
    if any(rnd.get("n") != n for n, rnd in enumerate(st["rounds"], 1)):
        raise Refused("the judge loop's record lacks a round")
    if outcome != "skip" and not st["rounds"]:
        raise Refused("the judge loop's record has no counted round")
    if not COMMIT.fullmatch(loop_commit(st)):
        raise Refused("the judge loop's record names no commit")
    last = st["rounds"][-1].get("commit") if st["rounds"] else ""
    if outcome in ("done", "budget", "accepted") and last != st["commit"]:
        raise Refused("the judge loop ended on a commit its last round did not judge")
    if outcome == "done":
        scores = st["rounds"][-1].get("scores")
        if not (isinstance(scores, dict) and scores) or set(scores.values()) != {10}:
            raise Refused("the judge loop ended as done without a 10 from each judge")


def loop_commit(st):
    """The commit a loop stands for: where it ended, else its last round's."""
    if st.get("commit"):
        return st["commit"]
    last = st["rounds"][-1] if st["rounds"] else {}
    found = last.get("commit")
    return found if isinstance(found, str) else ""


def check_rounds(data, branch):
    """The rounds of an acceptance record of `branch`; Refused with the reason."""
    rounds = data.get("rounds")
    if data.get("schema") != SCHEMA:
        raise Refused("the test record is from another version of the kit")
    if data.get("branch") != branch:
        raise Refused(
            f"the test record is for {show_branch(show(data.get('branch')))}, "
            f"not for {show_branch(branch)}"
        )
    if not isinstance(rounds, list) or not rounds:
        raise Refused("the test record has no round")
    for n, rnd in enumerate(rounds, 1):
        if not (
            isinstance(rnd, dict)
            and rnd.get("round") == n
            and isinstance(rnd.get("commit"), str)
            and COMMIT.fullmatch(rnd["commit"])
            and rnd.get("result") in ("pass", "fail")
            and rnd.get("tester") in ("agent", "session")
            and isinstance(rnd.get("open"), list)
            and all(isinstance(i, str) for i in rnd["open"])
            and isinstance(rnd.get("notes"), str)
            and rnd.get("release") in ("", "yes", "no")
            and isinstance(rnd.get("at"), str)
            and isinstance(rnd.get("criteria", []), list)
            and all(isinstance(c, str) for c in rnd.get("criteria", []))
        ):
            raise Refused(f"round {n} of the test record is missing or not complete")
        if rnd["result"] == "pass" and (rnd["open"] or not rnd["release"]):
            raise Refused(f"round {n} of the test record is a pass that cannot be")
    return rounds


def check_combined(data, commit):
    """A passed `ship.py combined` that covered this very commit."""
    prs = data.get("prs")
    good = (
        data.get("schema") == SCHEMA
        and isinstance(data.get("release"), str)
        and data["release"]
        and data.get("result") == "pass"
        and isinstance(prs, list)
        and all(isinstance(p, dict) for p in prs)
        and isinstance(data.get("checks"), list)
        and data["checks"]
    )
    if not good:
        raise Refused("the combined test's record is not complete")
    if commit not in {data.get("release_sha"), *(p.get("sha") for p in prs)}:
        raise Refused(f"the combined test did not run on {short(commit)}")


def local_combined(repo, commit):
    """The passed combined record of this checkout that covers `commit`, or None."""
    for path in sorted((repo.root / "docs" / "uat").glob("combined-*.json")):
        data = read_plain(path, MAX_TEXT_FILE)
        if not data:
            continue
        try:
            found = parse(data, path.name)
            check_combined(found, commit)
        except Refused:
            continue
        return found
    return None


# ---------------------------------------------------------------- pack


def fixed_texts(repo, st, combined=None):
    """What a record names that is public on GitHub and must stay letter by letter."""
    found = {repo.branch, slug(repo.branch), *texts_kept(st or {})}
    if combined:
        found |= {combined["release"], *(p.get("head") for p in combined["prs"])}
    return found


def outward(st, hider, fixed):
    """A loop state as it may leave this computer. The name of a remote and that of
    a plan loop are this computer's own. One that says something private is
    replaced by a plain one, since loop.py refuses a name with marks in it."""
    kept = {k: v for k, v in st.items() if k != STAMP}
    ref, plan = st.get("base_ref"), st.get("plan_loop")
    if isinstance(ref, str) and ref not in fixed and hider.hide(ref) != ref:
        kept["base_ref"] = f"{ORIGIN}{st.get('base')}"
    name = plan.get("name") if isinstance(plan, dict) else None
    if isinstance(name, str) and name not in fixed and hider.hide(name) != name:
        kept["plan_loop"] = {**plan, "name": "plan"}
    return hider.walk(kept, fixed, path=STATE)


def pack(repo, hider, identity, base, account, now, cloud):
    """({name: bytes}, manifest) of the records of this checkout.

    `identity`: {"id", "name"} of the repository on GitHub.
    """
    st, tests = local_loop(repo), local_rounds(repo)
    files = {}
    if st is not None:
        check_loop(st, repo.branch)
        fixed = fixed_texts(repo, st)
        files[STATE] = dump(outward(st, hider, fixed))
        check_loop(parse(files[STATE], "the judge loop's record"), repo.branch)
        folder = loop_folder(repo)
        for name, rel in NOTES.items():
            data = read_file(folder / rel, MAX_TEXT_FILE, f"the loop's {rel}")
            if data:
                text = data.decode("utf-8", "replace").replace("\r\n", "\n")
                files[name] = hider.hide(text, field=name).encode("utf-8")
    if tests is not None:
        check_rounds(tests, repo.branch)
        kept = {k: v for k, v in tests.items() if k in ("schema", "branch", "rounds")}
        # Never upgrade an old import by hashing its already hidden criteria.
        if not tests.get(STAMP):
            kept["rounds"] = [
                {**r, "criteria_sha256": criteria_digest(r["criteria"])}
                if "criteria" in r
                else r
                for r in tests["rounds"]
            ]
        hidden = hider.walk(kept, {repo.branch}, path=TESTED)
        for n, own in enumerate(tests["rounds"]):
            # check_rounds limits this role to agent or session, even on a
            # machine whose login happens to be the same word.
            hidden["rounds"][n]["tester"] = own["tester"]
        files[TESTED] = dump(hidden)
        check_rounds(parse(files[TESTED], "the test record"), repo.branch)
    combined = local_combined(repo, repo.head)
    if combined is not None:
        kept = {k: v for k, v in combined.items() if k != STAMP}
        files[COMBINED] = dump(
            hider.walk(kept, fixed_texts(repo, st, combined), path=COMBINED)
        )
    if not (STATE in files or TESTED in files):
        raise Refused(
            "there is no judge loop and no test record of this branch here: run "
            "/judge-loop and the acceptance test first"
        )
    manifest = {
        "schema": RECORDS,
        "repository": identity,
        "branch": repo.branch,
        "base": base,
        "commit": repo.head,
        "account": account,
        "exported_at": now,
        "made_in": MADE_IN[0] if cloud else MADE_IN[1],
        "files": {
            name: {"sha256": digest(data), "size": len(data)}
            for name, data in sorted(files.items())
        },
    }
    files[MANIFEST] = dump(manifest)
    return files, manifest


# ---------------------------------------------------------------- unpack


def check_manifest(m):
    named = m.get("repository")
    listed = m.get("files")
    if m.get("schema") != RECORDS:
        raise Refused("it was made by another version of the kit")
    good = (
        isinstance(named, dict)
        and is_int(named.get("id"))
        and isinstance(named.get("name"), str)
        and all(isinstance(m.get(k), str) and m[k] for k in ("branch", "base"))
        and isinstance(m.get("commit"), str)
        and COMMIT.fullmatch(m["commit"])
        and isinstance(m.get("account"), str)
        and LOGIN.fullmatch(m["account"])
        and isinstance(m.get("exported_at"), str)
        and WHEN.fullmatch(m["exported_at"])
        and m.get("made_in") in MADE_IN
        and isinstance(listed, dict)
        and all(
            name in NAMES
            and name != MANIFEST
            and isinstance(entry, dict)
            and is_int(entry.get("size"))
            and isinstance(entry.get("sha256"), str)
            and HEX64.fullmatch(entry["sha256"])
            for name, entry in listed.items()
        )
    )
    if not good:
        raise Refused(f"its {MANIFEST} is not complete")
    return m


def unpack(files, identity, branch):
    """(manifest, state, test record, combined record) of a set of files; Refused
    unless it is whole, unchanged, and of this repository and branch."""
    if MANIFEST not in files:
        raise Refused(f"it is not complete: {MANIFEST} is missing")
    m = check_manifest(parse(files[MANIFEST], f"its {MANIFEST}"))
    listed = m["files"]
    for name in sorted(set(listed) - set(files)):
        raise Refused(f"it is not complete: {name} is missing")
    for name in sorted(set(files) - set(listed) - {MANIFEST}):
        raise Refused(f"it holds a file its {MANIFEST} does not name: {name}")
    for name, entry in sorted(listed.items()):
        data = files[name]
        if len(data) < entry["size"]:
            raise Refused(f"it was cut short: {name}")
        if len(data) != entry["size"] or digest(data) != entry["sha256"]:
            raise Refused(f"it was changed after the export: {name}")
    if m["repository"]["id"] != identity["id"]:
        raise Refused(
            f"it is for another repository ({show(m['repository']['name'], 100)}), "
            f"not for {identity['name']}"
        )
    if m["branch"] != branch:
        raise Refused(
            f"it is for {show_branch(show(m['branch']))}, not for {show_branch(branch)}"
        )
    st = parse(files[STATE], STATE) if STATE in files else None
    tests = parse(files[TESTED], TESTED) if TESTED in files else None
    combined = parse(files[COMBINED], COMBINED) if COMBINED in files else None
    if st is None and tests is None:
        raise Refused("it is not complete: no judge loop and no test record in it")
    if st is None and set(NOTES) & set(files):
        raise Refused(f"it is not complete: {STATE} is missing")
    if st is not None:
        check_loop(st, branch)
        if STAMP in st:
            raise Refused(f"it holds a field of its own import: {STAMP}")
        if st["base"] != m["base"]:
            raise Refused("its judge loop was made against another base than it names")
    if tests is not None:
        check_rounds(tests, branch)
    if combined is not None:
        check_combined(combined, m["commit"])
    return m, st, tests, combined


# ---------------------------------------------------------------- old and new


def bare(st, hider):
    """A local state as its export would hold it, to compare the two."""
    return outward(st, hider, set(texts_kept(st)))


def texts_kept(st):
    for key in ("branch", "name", "base"):
        if isinstance(st.get(key), str):
            yield st[key]
    if isinstance(st.get("base"), str):
        yield from (f"refs/heads/{st['base']}", f"{ORIGIN}{st['base']}")
    for entry in (st.get("stack") or {}).get("prs") or []:
        if isinstance(entry, dict) and isinstance(entry.get("branch"), str):
            yield entry["branch"]


def newer_loop(old, new, hider, before):
    """'same', 'newer', or Refused: may the loop state `new` stand where `old` is?

    It may when it goes on from the old one: the old rounds are its first ones
    and it has more, or the same and it ended while the old one had not. It may
    also when an ended old loop judged an earlier commit. `before(a, b)`: commit
    a is a real ancestor of b.
    """
    if not isinstance(old.get("rounds"), list) or "outcome" not in old:
        raise Refused("the judge record there cannot be read, so it is not replaced")
    a, b = bare(old, hider), bare(new, hider)
    if a == b:
        return "same"
    mine, theirs = a["rounds"], b["rounds"]
    ended = a["outcome"] in FINISHED
    if theirs[: len(mine)] == mine and mine:
        if len(theirs) > len(mine):
            return "newer"
        if not ended and not a.get("pending") and b["outcome"] in FINISHED:
            return "newer"
    # An ended loop on an earlier commit, a skip among them, is history.
    if ended and before(loop_commit(old), loop_commit(new)):
        return "newer"
    raise Refused(
        f"the judge record there is newer or not the same work "
        f"({count(len(mine), 'round')}, {show(a['outcome'], 20)}, on "
        f"{short(loop_commit(old))}; this one: {count(len(theirs), 'round')}, "
        f"{b['outcome']}, on {short(loop_commit(new))})"
    )


def plain_round(rnd, hider):
    """A round without its number, which changes when two records are joined."""
    kept = {k: v for k, v in rnd.items() if k != "round"}
    if "criteria" in kept:
        items = kept.pop("criteria")
        kept.setdefault("criteria_sha256", criteria_digest(items))
    return hider.walk(kept)


def join_rounds(old, new, hider, before):
    """The rounds of both test records, the old ones first, or Refused.

    No local round is dropped: the stop after repeated failures and the word
    that a commit is a release stand on them. The new record has to go on where
    the old one ends, or come from a later commit.
    """
    if not all(isinstance(r, dict) for r in old):
        raise Refused("the test record there cannot be read, so it is not replaced")
    a = [plain_round(r, hider) for r in old]
    b = [plain_round(r, hider) for r in new]
    for k in range(min(len(a), len(b)), 0, -1):
        if a[-k:] == b[:k]:
            break
    else:
        k = 0
    if not k and a:
        inside = any(a[i : i + len(b)] == b for i in range(len(a)))
        if inside or not before(old[-1].get("commit") or "", new[0]["commit"]):
            raise Refused(
                f"the test record there is newer or not the same work "
                f"({count(len(a), 'round')}, the last on "
                f"{short(old[-1].get('commit'))}; this one: "
                f"{count(len(b), 'round')}, the last on {short(new[-1]['commit'])})"
            )
    joined = [*old, *new[k:]]
    return [{**r, "round": n} for n, r in enumerate(joined, 1)]


# ---------------------------------------------------------------- the stamp


def stamp_of(m, sha, now):
    """Where an imported record came from, kept in it."""
    return {
        "account": m["account"],
        "made_in": m["made_in"],
        "exported_at": m["exported_at"],
        "commit": m["commit"],
        "record": sha,
        "at": now,
    }
