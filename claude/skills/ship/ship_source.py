"""Checks before restoring a line withheld for a regex boundary."""

import re

HOME_LEFT = re.compile(
    r"[\\/](?:home|users|documents and settings)[\\/]+[^\\/\s]", re.I
)


def safe_regex(line, shown, scan):
    """Check the visible spelling too. Invisible characters can split a path."""
    if HOME_LEFT.search(line):
        return False
    return shown == line or not (
        HOME_LEFT.search(shown) or any(scan(shown, sources=True))
    )
