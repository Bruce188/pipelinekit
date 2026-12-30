#!/usr/bin/env python3
"""What pre-commit and pre-merge-commit ask about a scan or a merge.

  mergecheck.py rules HOOK FOLDER [HEAD...]
      write the scan rules of a merge to FOLDER, where gitleaks runs:
      .gitleaks.toml, the files it extends by a relative path, and
      .gitleaksignore. Each comes from HEAD, or from the merge when it takes
      the file unchanged from a base branch on origin. HEAD... are the commits
      merged. Exit 1, with the reason, when a rules file cannot be had.
  mergecheck.py hidden HOOK --staged | --log-opts=OPTIONS
      warn about text files that a git attribute hides from the gitleaks scan
      with that option: staged ones, or those of the commits git log lists

bash-guard.py calls beyond_base() for the never-stage list. Stdlib only.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

try:
    import tomllib
except ImportError:  # Python 3.9 and 3.10
    tomllib = None

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import filesize as fs  # noqa: E402

EXTENDS = 2  # gitleaks follows this many [extend] steps
# The path of an [extend] table, for a Python without tomllib.
EXTEND_PATH = re.compile(
    r"^[ \t]*\[[ \t]*extend[ \t]*\][^\n]*\n(?:(?![ \t]*\[)[^\n]*\n)*?"
    r"""[ \t]*path[ \t]*=[ \t]*(?:"([^"\n]*)"|'([^'\n]*)')""",
    re.I | re.M,
)


# ---------------------------------------------------------------- scan rules


def key(table: object, name: str) -> object:
    """A value of a TOML table; gitleaks reads its keys in any case."""
    items = table.items() if isinstance(table, dict) else ()
    return next((v for k, v in items if k.lower() == name), None)


def extended(config: bytes) -> str:
    """The file a gitleaks config extends, or ""."""
    text = config.decode("utf-8", "replace")
    if tomllib is None:
        m = EXTEND_PATH.search(text)
        return (m[1] or m[2] or "") if m else ""
    try:
        path = key(key(tomllib.loads(text), "extend"), "path")
    except ValueError:
        return ""  # gitleaks refuses the file and says why
    return path if isinstance(path, str) else ""


def trusted(name: str, heads: list[str]) -> bytes | None:
    """A file of the repository as HEAD has it, or as the merge has it when
    that is unchanged from an origin base. None when neither has the file."""
    blob = fs.parent_blobs(fs.base(), [name]).get(name)
    env = dict(os.environ, GIT_LITERAL_PATHSPECS="1")
    for entry in fs.git("ls-files", "-s", "-z", "--", name, env=env).split(b"\0"):
        head, _, path = entry.partition(b"\t")
        if path == fs.encoded(name) and head.split()[0].decode() in fs.REGULAR:
            staged = {name: head.split()[1].decode()}
            if fs.from_base(
                staged, {h: fs.parent_blobs(h, [name]) for h in heads}, origin_only=True
            ):
                blob = staged[name]
    return fs.git("cat-file", "blob", blob) if blob else None


def rules(folder: str, heads: list[str]) -> None:
    ignored = trusted(".gitleaksignore", heads)
    if ignored is not None:
        Path(folder, ".gitleaksignore").write_bytes(ignored)
    own = os.environ.get("GITLEAKS_CONFIG")
    if own:
        config = Path(own).read_bytes() if os.path.isfile(own) else None
    else:
        config = trusted(".gitleaks.toml", heads)
        if config is not None:
            Path(folder, ".gitleaks.toml").write_bytes(config)
    # gitleaks reads each relative path from the folder it runs in.
    for _ in range(EXTENDS):
        name = extended(config or b"")
        if not name or os.path.isabs(name):
            return
        path = PurePosixPath(name)
        config = None if ".." in path.parts else trusted(str(path), heads)
        if config is None:
            raise RuntimeError(
                f"the gitleaks rules extend {name}, which the current commit "
                "does not have as a file"
            )
        target = Path(folder, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(config)


# ---------------------------------------------------------------- attributes


def hidden(what: str) -> list[str]:
    """The text files whose diff git keeps from the scan of `what`, by the
    attributes that hold in this environment: marked binary, or read through a
    diff driver that is binary or converts the text."""
    command = ["diff", "--cached"]
    if what != "--staged":
        options = what[len("--log-opts=") :].split()
        command = ["log", "--format=", "--no-show-signature", *options]
    # Before the options: --not and --remotes hold for the commits after them.
    command[1:1] = ["--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=d"]
    blobs: dict[bytes, set[str]] = {}
    fields = iter(fs.git(*command).split(b"\0"))
    for head in fields:
        if head[:1] != b":":  # git log also ends each commit
            continue
        path = next(fields)
        _, mode, _, sha, _ = head.decode().split()
        if mode in fs.REGULAR:
            blobs.setdefault(path, set()).add(sha)
    if not blobs:
        return []
    data = b"".join(path + b"\0" for path in blobs)
    found = fs.git("check-attr", "-z", "--stdin", "diff", data=data).split(b"\0")
    marked = {
        path: value.decode("utf-8", "replace")
        for path, value in fs.paired(found[:-1:3], found[2::3])
        if value not in (b"unspecified", b"set")
    }
    if not marked:
        return []
    drivers = set()
    for name in set(marked.values()) - {"unset"}:
        for option in (
            ["--type=bool", f"diff.{name}.binary"],
            [f"diff.{name}.textconv"],
        ):
            p = subprocess.run(
                ["git", "config", *option], capture_output=True, timeout=fs.TIMEOUT
            )
            if p.stdout.strip() not in (b"", b"false"):
                drivers.add(name)
    paths = [p for p, value in marked.items() if value == "unset" or value in drivers]
    # What is binary by its content is never scanned, whatever the attributes.
    found = [(p, sha) for p in paths for sha in blobs[p]]
    sizes = fs.sizes([sha for _, sha in found])
    text = {p for (p, _), size in fs.paired(found, sizes) if size and size[1]}
    return [fs.decoded(p) for p in paths if p in text]


def warn_hidden(what: str) -> None:
    paths = hidden(what)
    files = "staged files" if what == "--staged" else "files of the incoming commits"
    if paths:
        names = ", ".join(fs.shown(p) for p in paths[:5])
        more = f" and {len(paths) - 5:,} more" if len(paths) > 5 else ""
        fs.warn(
            f"a git attribute hides these {files} from the secret scan, so "
            f"they were NOT scanned: {names}{more}"
        )


# ---------------------------------------------------------------- never-stage


def base_commits(heads: list[str]) -> list[tuple[str, str]]:
    """(commit, tip) for each remote base the merge brings in: the newest
    commit of that base in what is merged, when HEAD does not have it yet."""
    out = []
    for tip in sorted(fs.base_tips()):
        for head in heads:
            p = subprocess.run(
                ["git", "merge-base", "--all", head, tip],
                capture_output=True,
                timeout=fs.TIMEOUT,
            )
            if p.returncode not in (0, 1):
                raise RuntimeError(f"git merge-base failed (exit {p.returncode})")
            for commit in p.stdout.decode().split():
                if fs.git("rev-list", "-1", commit, "--not", "HEAD"):
                    out.append((commit, tip))
    return out


def beyond_base(hits: list[tuple[str, str]], hook: str) -> list[tuple[str, str]]:
    """The (path, pattern) pairs a merge has to answer for. Left out, with a
    warning: a path exactly as on a remote base branch that this merge
    brings in. The same file on a branch without that base does not count."""
    fs.HOOK = hook
    left = hits
    for pair in base_commits(fs.merge_heads()):
        changed = set()
        for commit in set(pair):
            raw = fs.git(
                "diff", "--cached", "--name-only", "-z", "--no-renames",
                "--ignore-submodules=none", commit,
            )  # fmt: skip
            changed |= {os.fsdecode(p) for p in raw.split(b"\0")}
        left = [hit for hit in left if hit[0] in changed]
    for path, pattern in hits:
        if (path, pattern) not in left:
            fs.warn(
                f"{fs.shown(path)} is on the never-stage list (pattern "
                f"'{pattern}'). It comes unchanged from a remote base branch, "
                "so the merge goes on. [pre-commit.never-stage-base]"
            )
    return left


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in fs.HOOK_NAMES:
        print(__doc__, file=sys.stderr)
        return 2
    fs.HOOK = argv[1]
    sys.stderr.reconfigure(errors="backslashreplace")
    try:
        if argv[0] == "hidden" and len(argv) == 3:
            warn_hidden(argv[2])
        elif argv[0] == "rules" and len(argv) > 2:
            rules(argv[2], argv[3:])
        else:
            return 2
    except Exception as e:
        print(f"{fs.HOOK}: {fs.shown(str(e))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
