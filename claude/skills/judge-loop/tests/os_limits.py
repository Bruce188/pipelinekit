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
