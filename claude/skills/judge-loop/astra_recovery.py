"""Preserve displaced Git data and detect pipes before Git reads them."""

import errno
import os
import shutil
import stat
import sys
import tempfile


def preserve(path, roots):
    """Keep the replacement outside the worktree and the next run's scratch."""
    common = os.path.dirname(roots[1])
    folder = tempfile.mkdtemp(prefix="astra-saved-", dir=common)
    dest = os.path.join(folder, os.path.basename(path))
    if os.path.isdir(path):
        try:
            os.rename(path, dest)
        except OSError as exc:
            os.rmdir(folder)
            if exc.errno != errno.EXDEV:
                raise
            # A linked worktree may live on a different filesystem. Keep
            # the move atomic there, including links and special files.
            parent = os.path.dirname(os.path.dirname(path))
            folder = tempfile.mkdtemp(prefix="astra-saved-", dir=parent)
            dest = os.path.join(folder, os.path.basename(path))
            os.rename(path, dest)
    else:
        # A hard link shares its mode with the original. Copy before unlinking.
        shutil.copyfile(path, dest)
        os.unlink(path)
    from astra_git import emit

    emit(f"astra: kept {path} in {dest}", file=sys.stderr)


def git_pipes(wt):
    """Git opens these files during status and staging, even in subfolders."""
    todo = [wt]
    while todo:
        folder = todo.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name == ".git" or entry.path == os.path.join(
                        wt, ".astra", "tmp"
                    ):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        todo.append(entry.path)
                    elif entry.name in (
                        ".gitignore",
                        ".gitattributes",
                    ) and stat.S_ISFIFO(entry.stat(follow_symlinks=False).st_mode):
                        yield os.path.relpath(entry.path, wt)
        except OSError:
            continue  # The normal scan reports inaccessible directories.
