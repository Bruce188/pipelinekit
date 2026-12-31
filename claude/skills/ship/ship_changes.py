"""Net work after a build result, including edits made during merges."""

import re

from ship_base import count, git_said, short

# Copied from loop_text and loop_start.Size. test_ship_changes checks parity.
EXEMPT_LINES = 10
DOC_EXTENSIONS = (".md", ".mdx", ".rst", ".adoc")
SENSITIVE_WORDS = frozenset(
    (
        "auth",
        "authn",
        "authz",
        "security",
        "payment",
        "payments",
        "billing",
        "migration",
        "migrations",
        "hook",
        "hooks",
        "deploy",
        "deployment",
        "install",
        "installer",
        "secrets",
        "credentials",
        "permissions",
    )
)
STEERING_FILES = frozenset(
    ("claude.md", "claude.local.md", "agents.md", "skill.md", ".mcp.json")
)
STEERING_FOLDERS = frozenset((".claude", "agents", "skills", "commands", "roles"))


def is_sensitive(path):
    low = path.lower()
    if low.startswith(".github/workflows/"):
        return True
    parts = low.split("/")
    if parts[-1] in STEERING_FILES or any(p in STEERING_FOLDERS for p in parts[:-1]):
        return True
    words = [word for part in parts for word in re.split(r"[._-]", part)]
    return any(word in SENSITIVE_WORDS for word in words)


def is_doc(path):
    return path.lower().endswith(DOC_EXTENSIONS) and not is_sensitive(path)


def exempt(rows, subs):
    if subs or any(a is None or is_sensitive(p) for p, a, _ in rows):
        return False
    return (len(rows) == 1 and rows[0][1] + rows[0][2] <= EXEMPT_LINES) or all(
        is_doc(p) for p, _, _ in rows
    )


def measure(repo, sha, head, base):
    """Return commit count, size and exemption. Raise ValueError on git errors."""

    def git(*args):
        rc, out, err = repo.try_git(*args)
        if rc:
            raise ValueError(git_said(err or out, rc))
        return out

    span = [f"{sha}..{head}"]
    if base:
        ref = f"refs/remotes/{repo.remote}/{base}"
        span.append(f"^{ref}")
    total = git("rev-list", "--count", *span)
    if not total.isdigit():
        raise ValueError("git rev-list gave no count")
    before = int(total)
    flags = (
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--ignore-submodules=none",
    )
    merges = git("log", "--merges", "-1", "--format=%H", "--no-show-signature", *span)
    conflicts = set()
    left = sha
    if base and merges:
        # Reconstruct the judged tree with just the base changes actually
        # merged in. Conflict markers make even a one-sided resolution count.
        common = git("merge-base", head, ref)
        rc, out, err = repo.try_git(
            "merge-tree",
            "--write-tree",
            "--name-only",
            "-z",
            "--no-messages",
            sha,
            common,
        )
        left, _, paths = out.partition("\0")
        if rc == 1:
            conflicts = set(paths.split("\0")) - {""}
            if not conflicts:
                raise ValueError("git merge-tree gave no paths for conflicts")
        if rc not in (0, 1) or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", left):
            raise ValueError(git_said(err or out, rc))

    diff = git("diff", "--raw", "--numstat", "-z", *flags, left, head, "--")
    rows, subs = diff_rows(diff)
    # Binary and modify/delete conflicts can keep our blob unchanged.
    # A missing diff for a conflicted path gives no reliable line count.
    missing = conflicts.difference(p for p, _, _ in rows)
    rows.extend((path, None, None) for path in missing)
    lines = sum((a or 0) + (d or 0) for _, a, d in rows)
    measured = count(lines, "line")
    if missing:
        measured = "no line count for conflict resolutions"
    elif any(a is None for _, a, _ in rows):
        measured = "no line count for binary files"
    size = f"{count(len(rows), 'file')}, {measured} since"
    return before, size, exempt(rows, subs)


def diff_rows(diff):
    """Match raw modes to numstat paths, including tabs and newlines in names."""
    fields = iter(diff.split("\0"))
    paths, rows, subs = [], [], []
    for field in fields:
        if field.startswith(":"):
            path = next(fields, "")
            paths.append(path)
            if "160000" in field[1:].split()[:2]:
                subs.append(path)
        elif field:
            try:
                a, d, path = field.split("\t", 2)
                if a == d == "-":
                    rows.append((path, None, None))
                else:
                    rows.append((path, int(a), int(d)))
            except ValueError as exc:
                raise ValueError("git diff gave an unreadable line count") from exc
    if paths != [path for path, _, _ in rows]:
        raise ValueError("git diff gave incomplete file counts")
    return rows, subs


def changes_since(repo, sha, head, base):
    """(commit count, size, reason to refuse) for either ship gate."""
    if sha == head:
        return 0, "", ""
    try:
        before, size, small = measure(repo, sha, head, base)
    except ValueError as exc:
        return 0, "", f"git could not measure the commits since {short(sha)}: {exc}"
    if not small:
        return (
            before,
            size,
            f"{size} judged commit {short(sha)}: judge again with /judge-loop "
            "(loop.py start build)",
        )
    return before, size, ""
