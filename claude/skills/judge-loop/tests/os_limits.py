"""Check whether the file system can host a test case."""

import errno
import os

import pytest


def need_non_utf8_names(folder):
    probe = os.path.join(os.fsencode(folder), b"probe-\xff")
    try:
        with open(probe, "xb"):
            pass
    except OSError as exc:
        if exc.errno == errno.EILSEQ:
            pytest.skip(
                "this file system refuses file names that are not UTF-8 (EILSEQ)"
            )
        raise
    os.unlink(probe)


def need_path_length(folder, length):
    """Skip when a folder path of `length` bytes is too long below `folder`."""
    # PC_PATH_MAX counts the closing NUL. Git adds "/.gitignore" to the deepest
    # folder, so 16 bytes stay free for it.
    limit = os.pathconf(folder, "PC_PATH_MAX")
    if length + 16 + 1 > limit:
        pytest.skip(
            f"a folder path of {length} bytes does not fit in the longest path "
            f"here, {limit} bytes (PC_PATH_MAX)"
        )
