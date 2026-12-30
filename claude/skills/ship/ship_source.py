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


def source_mask(hider, text, strict, names, source):
    """Reuse masked lines when only a few can change. A spaced name or a
    terminal string can span lines, so keep those texts together."""
    if (
        len(text) >= 65536
        and not hider.spaced
        and not re.search(r"[\r\x1b\x90-\x9f]", text)
    ):
        rows = text.split("\n")
        changed = [i for i, row in enumerate(rows) if source.search(row)]
        if (
            len(changed) <= 16
            and sum(len(rows[i]) for i in changed) < len(text) // 2
            and text.count("\n") == strict.count("\n")
        ):
            parts = strict.split("\n")
            for i in changed:
                # A line can depend on its neighbours, e.g. after GET.
                if hider.mask(rows[i], names)[0] != parts[i]:
                    break
                line, bad = hider.mask(rows[i], names, True)
                if bad is None:
                    break
                if not bad and not hider.check(line, sources=True)[0]:
                    parts[i] = line
            else:
                return "\n".join(parts), set()
    return hider.mask(text, names, True)
