"""Checks for file system probes used by the Astra tests."""

import errno
import os

import pytest
from os_limits import need_non_utf8_names


@pytest.mark.parametrize("error", [errno.EILSEQ, errno.EACCES])
def test_name_error(tmp_path, monkeypatch, error):
    def refuse(path, mode):
        raise OSError(error, os.strerror(error))

    monkeypatch.setattr("os_limits.open", refuse, raising=False)
    if error == errno.EILSEQ:
        with pytest.raises(pytest.skip.Exception, match="EILSEQ"):
            need_non_utf8_names(tmp_path)
    else:
        with pytest.raises(PermissionError) as caught:
            need_non_utf8_names(tmp_path)
        assert caught.value.errno == errno.EACCES


def test_name_probe(tmp_path):
    try:
        need_non_utf8_names(tmp_path)
    except pytest.skip.Exception:
        # Confirm the refusal independently on restrictive file systems.
        other = os.fsencode(tmp_path) + b"/other-\xff"
        with pytest.raises(OSError) as caught, open(other, "xb"):
            pass
        assert caught.value.errno == errno.EILSEQ
    assert not list(tmp_path.iterdir())
