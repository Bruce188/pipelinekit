"""Check the exact entries that a held patch may replace."""

import hashlib
import os
import stat
import tempfile

from astra_commit import secret
from astra_git import git


def candidates(wt, pin, files):
    """Stop at the first obstruction. Never give Git a directory pathspec."""
    tree = git(wt, "ls-tree", "-rt", "-z", "HEAD", pin=pin)
    if tree.returncode:
        if not git(wt, "symbolic-ref", "-q", "HEAD", pin=pin).stdout or not git(
            wt, "rev-parse", "--verify", "-q", "HEAD", pin=pin
        ).returncode:
            raise OSError("cannot read HEAD")
        pin["unborn"] = True
    head = {
        row.partition("\t")[2]: row.split(" ", 1)[0]
        for row in tree.stdout.split("\0")
        if row
    }
    blocked = pin["blocked"] = {}
    safe = []
    for name in files:
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            rel = "/".join(parts[:i])
            path = os.path.join(wt, rel)
            if rel in blocked:
                break
            try:
                mode = os.lstat(path).st_mode
            except FileNotFoundError:
                mode = 0
            except OSError:
                blocked[rel] = ""
                break
            if rel != name:
                if not mode or (
                    stat.S_ISDIR(mode)
                    and not os.path.lexists(os.path.join(path, ".git"))
                ):
                    continue
            elif (
                head.get(rel) in (None, "100644", "100755", "120000")
                and not secret(rel)
                and (
                    not mode
                    or (stat.S_ISREG(mode) and os.access(path, os.R_OK))
                    or (stat.S_ISLNK(mode) and head.get(rel) in (None, "120000"))
                )
            ):
                safe.append(rel)
                break
            blocked[rel] = ""
            break
    return safe, head


def isolate(wt, side):
    """Discard even unreachable blobs when the proposed patch is unsafe."""
    env = side["env"]
    result = git(
        wt,
        "rev-parse",
        "--path-format=absolute",
        "--git-path",
        "objects",
        pin=side,
        text=False,
    )
    if result.returncode:
        raise OSError("cannot locate Git objects")
    objects = result.stdout.removesuffix(b"\n")
    temp = os.path.join(os.path.dirname(env["GIT_INDEX_FILE"]), "objects")
    os.mkdir(temp)
    # Let Git resolve relative stores and quote unusual names. Listing the
    # stores directly keeps the deepest one reachable from the side index.
    entries = []
    if os.path.isfile(os.path.join(objects, b"info/alternates")):
        report = git(
            wt,
            "count-objects",
            "-v",
            pin={**side, "env": dict(env, LC_ALL="C")},
            text=False,
        )
        for line in report.stdout.split(b"\n"):
            if line.startswith(b"alternate: "):
                path = line.removeprefix(b"alternate: ")
                entries.append(
                    os.fsdecode(path) if path.startswith(b'"') else quoted(path)
                )
    entries.append(quoted(objects))
    if inherited := env.get("GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        entries.append(inherited)
    env["GIT_OBJECT_DIRECTORY"] = temp
    env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = os.pathsep.join(entries)


def quoted(path):
    """Quote an object directory so colons stay part of the name."""
    escaped = path.replace(b"\\", b"\\\\").replace(b'"', b'\\"').replace(b"\n", b"\\n")
    return os.fsdecode(b'"' + escaped + b'"')


def matches(wt, side, name, blob, changes):
    from astra_git import saved

    path = os.path.join(wt, name)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return not blob.strip("0")
    if saved(path, blob, mode):
        return True
    if not stat.S_ISREG(mode):
        return False
    # Applying the patch starts without the attributes being held back.
    # Do not rely on those rules to reconstruct normalized bytes.
    parent = os.path.dirname(name)
    while True:
        if os.path.join(parent, ".gitattributes") in changes:
            return False
        if not parent:
            break
        parent = os.path.dirname(parent)
    checkout = git(
        wt, "cat-file", "--filters", "--path=" + name, blob, pin=side, text=False
    )
    with open(path, "rb") as stream:
        return checkout.returncode == 0 and checkout.stdout == stream.read()


def verify(wt, side, files, raw):
    cells = raw.split("\0")
    blobs = {
        p: m.split()[3] for m, p in zip(cells[0::2], cells[1::2], strict=False) if m
    }
    if set(blobs) != set(files):
        return {}
    if not all(matches(wt, side, p, blob, blobs) for p, blob in blobs.items()):
        return {}
    return blobs


def remember_filtered(wt, pin, before):
    """Keep the original checkout bytes without ever invoking a smudge filter."""
    if not pin["filters"]:
        return
    tracked = git(wt, "ls-files", "-z", "--", ".claude", pin=pin, text=False)
    if not tracked.stdout:
        return
    attrs = git(
        wt, "check-attr", "-z", "--stdin", "filter", pin=pin, input=tracked.stdout
    ).stdout.split("\0")
    for name, driver in zip(attrs[::3], attrs[2::3], strict=False):
        if driver not in pin["filters"] or secret(name):
            continue
        path = os.path.join(wt, name)
        try:
            if os.path.realpath(path) != path:
                continue
            mode = os.lstat(path).st_mode
            if stat.S_ISREG(mode):
                with open(path, "rb") as stream:
                    data = stream.read()
                pin.setdefault("filtered", {})[name] = (data, mode)
                # A fresh index may hide the smudged bytes from git status.
                # Record the same fingerprint as on_disk for active_settings.
                before.setdefault(name, [mode, hashlib.sha256(data).hexdigest()])
        except OSError:
            continue  # Retain the usual protection for pre-existing edits.


def restore_filtered(wt, name, original):
    """Replace the edited entry without writing through a link."""
    path = os.path.join(wt, name)
    data, mode = original
    with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fchmod(tmp.fileno(), mode & 0o777)
            os.replace(tmp.name, path)
        except OSError:
            os.unlink(tmp.name)
            raise
