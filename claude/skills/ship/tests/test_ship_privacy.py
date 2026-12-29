"""Export privacy checks with synthetic machine identifiers."""

import html
import random
import re
import unicodedata

import pytest
import ship_private


def check(value, expected, login="sample.code"):
    hider = ship_private.Hider(names=[login])
    assert ship_private.left("note", value.encode(), hider=hider)
    assert hider.hide(value) == expected
    assert not ship_private.left("note", expected.encode(), hider=hider)


def test_partial_escapes(monkeypatch):
    monkeypatch.setenv("HOME", "/home/fixture")
    check("sample&#46%3Bcode", "***")
    check(r"sample\0%356code", "***")
    check("&#47%3Bhome&#47%3Bfixture", "~")
    check(r"sample&#4\x36%3bcode", "***")


def test_reading_budget():
    text = "prefix " + "%41" * 100 + " suffix"
    assert ship_private.Hider(names=[]).hide(text) == text


def encode(rng, char):
    number = ord(char)
    return rng.choice(
        [
            f"%{number:02x}",
            rf"\x{number:02x}",
            rf"\{number:03o}",
            rf"\u{number:04x}",
            f"&#{number};",
            f"&#x{number:x};",
        ]
    )


def nested(rng, char):
    value = rng.choice(
        [
            f"&#{ord(char)};",
            f"&#x{ord(char):x};",
            rf"\{ord(char):03o}",
            rf"\u{ord(char):04x}",
        ]
    )
    for _ in range(rng.randint(1, 4)):
        index = rng.randrange(len(value))
        value = value[:index] + encode(rng, value[index]) + value[index + 1 :]
    return value


@pytest.mark.parametrize(
    "seed,sep", [(518001, "."), (518002, "-"), (518003, "ë"), (518004, "/")]
)
def test_mixed_readings(seed, sep, monkeypatch):
    rng = random.Random(seed)
    home = sep == "/"
    monkeypatch.setenv("HOME", "/home/fixture")
    hide = ship_private.Hider(names=["sample" + sep + "code"]).hide
    for _ in range(3000):
        part = nested(rng, sep)
        if home:
            value = part + "home" + nested(rng, sep) + "fixture"
            assert hide(value) in ("~", "***"), value
        else:
            value = "sample" + part + "code"
            assert hide(value) == "***", value


@pytest.mark.parametrize("escape", ["\x1b", r"\x1b", r"\u001b", r"\033", "&#27;"])
def test_colour(escape):
    prefix = escape + "[32m"
    check(prefix + "sample@box", prefix + "***@box", "sample")
    check("sam" + prefix + "ple", "***", "sample")


def test_repository_paths(monkeypatch):
    monkeypatch.setenv("HOME", "/home/fixture")
    hide = ship_private.Hider(names=[]).hide
    assert hide("src/home/fixture/x") == "src~/x"
    rng = random.Random(518005)
    for _ in range(3000):
        base = rng.choice(
            [
                "src",
                "app",
                "./lib",
                "GET ",
                "https://example.test",
                "host:3000",
                "/users/x",
                "docs/sub-dir",
            ]
        )
        folder = rng.choice(["home", "Users"])
        leaf = rng.choice(["index.tsx", "page.tsx", "list.py", "docs/readme"])
        text = f"see {base}/{folder}/{leaf} and docs/guide now"
        assert hide(text) == text


@pytest.mark.parametrize(
    "value",
    [r"sam\303\253ple", r"sam\xc3\xabple", r"sam%C3\253ple", r"sam\xc3%25ABple"],
)
def test_utf8_bytes(value):
    check(value, "***", "samëple")


def test_mixed_escapes_across_words(monkeypatch):
    monkeypatch.setenv("HOME", "/home/sample team")
    check("s&#97%3Bmple t&#101%3Bam", "***", "sample team")
    check("/home/sample t&#101%3Bam/docs", "~/docs")


@pytest.mark.parametrize("mark", ["**", "_", "~~", "`", "***"])
def test_marked_method(mark):
    hider = ship_private.Hider(names=["zorbel.vim"])
    prefix = f"{mark}GET{mark} "
    for route in ["/home/list", "/home/list/docs", "%2Fhome%2Flist"]:
        text = prefix + route
        assert hider.hide(text) == text
        assert not ship_private.left("note", text.encode(), hider=hider)
    assert hider.hide(prefix + "/home/zorbel.vim") == prefix + "~"


ESCAPES = [
    "\x1b",
    r"\e",
    r"\E",
    "^[",
    r"\x1b",
    r"\033",
    r"\u001b",
    "&#27;",
    "&#x1b;",
    "",
    "unknown",
]
SEPARATORS = [" ", "  ", "\n", "\t", "&nbsp;", "+", "%20", "\u2003"]
LOGINS = ["zorbel.vim", "zorbel-vim", "Nadia van Zorbel", "zoëbel", "zoe\u0308bel"]


@pytest.mark.parametrize("esc", ESCAPES)
def test_colour_boundary(esc):
    prefix = esc + "[31m"
    check(prefix + LOGINS[0], prefix + "***", LOGINS[0])


@pytest.mark.parametrize("sep", SEPARATORS)
def test_word_spacing(sep):
    check(sep.join(LOGINS[2].split()), "***", LOGINS[2])


def test_canonical_letters():
    check(LOGINS[3], "***", LOGINS[4])
    check(LOGINS[4], "***", LOGINS[3])
    check("zoe\u200d\u0308bel", "***", LOGINS[3])
    assert ship_private.Hider(names=["file"]).hide("ﬁle") == "ﬁle"


@pytest.mark.parametrize("seed", range(518005, 518009))
def test_comparable_names(seed):
    rng = random.Random(seed)
    hiders = {name: ship_private.Hider(names=[name]) for name in LOGINS}

    def colour():
        return rng.choice(ESCAPES) + rng.choice(["[0m", "[31m", "[1;34m"])

    for _ in range(3000):
        name = rng.choice(LOGINS)
        value = rng.choice(LOGINS[3:]) if name in LOGINS[3:] else name
        value = rng.choice(SEPARATORS).join(value.split())
        index = rng.choice(
            [i for i, c in enumerate(value) if c.isascii() and c.isalpha()]
        )
        part = value[index]
        for _ in range(rng.randint(1, 3)):
            part = encode(rng, part[0]) + part[1:]
        value = value[:index] + part + value[index + 1 :]
        before, after = colour(), colour().replace("unknown", "")
        text = before + value + after
        hider = hiders[name]
        assert ship_private.left("note", text.encode(), hider=hider), text
        hidden = hider.hide(text)
        assert hidden in ("***", before + "***" + after), text
        assert hider.hide(hidden) == hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)


def test_ordinary_notes():
    rng = random.Random(518009)
    hider = ship_private.Hider(names=LOGINS)
    for _ in range(3000):
        mark = rng.choice(["", "*", "**", "_", "~~", "`"])
        method = rng.choice(["GET", "POST", "DELETE"])
        route = f"{mark}{method}{mark} /home/list"
        text = " ".join(
            rng.choices(
                [
                    route,
                    "src/home/index.tsx",
                    "app/Users/list.py",
                    "/users/x/home",
                    "host:3000/home/list",
                    "https://example.test/home/list",
                    "one + two  words",
                    "a &amp; b &lt;c&gt;",
                    r"\e[31mred\e[0m",
                ],
                k=3,
            )
        )
        assert hider.hide(text) == text
        assert not ship_private.left("note", text.encode(), hider=hider)


@pytest.mark.parametrize(
    "value",
    [
        f"{esc}[01;31m{esc}[Kzorbel.vim{esc}[m{esc}[K"
        for esc in ("", "?", "\ufffd", "\u241b")
    ],
)
def test_grep_codes(value):
    check(value, value.replace("zorbel.vim", "***"), "zorbel.vim")


@pytest.mark.parametrize(
    "value", [r"zo\0303\0253bel", r"zo\u00c3\u00abbel", "zo&#195;&#171;bel", "zoÃ«bel"]
)
def test_mixed_utf8(value):
    check(value, "***", "zoëbel")


# Restricted to the generator's vocabulary. This does not use any of the
# product's parsing, normalization, or name-matching machinery.
def decode_one(piece):
    if re.fullmatch(r"%[\da-fA-F]{2}", piece):
        return chr(int(piece[1:], 16))
    if re.fullmatch(r"\\(?:x[\da-fA-F]{2}|u[\da-fA-F]{4}|U[\da-fA-F]{8})", piece):
        return chr(min(0x10FFFF, int(piece[2:], 16)))
    if re.fullmatch(r"\\[0-7]{1,4}", piece):
        return chr(int(piece[1:], 8))
    if re.fullmatch(
        r"&(?:#(?:x[\da-fA-F]+|\d+)|nbsp|period|amp|percnt|bsol|sol);?", piece
    ):
        if piece[1] != "#":
            return html.unescape(piece.rstrip(";") + ";")
        digits = piece[2:].rstrip(";")
        return chr(
            min(0x10FFFF, int("0" + digits, 16 if digits.startswith("x") else 10))
        )
    if piece in (r"\/", r"\"", r"\'"):
        return piece[1]
    if piece == "^[":
        return "\x1b"
    if len(piece) == 2 and piece[0] == "\\":
        return dict(zip("nrtbfvaeE\\", "\n\r\t\b\f\v\a\x1b\x1b\\", strict=True)).get(
            piece[1]
        )


def readings(text):
    """Exhaust every order and prefix of substitutions on short inputs."""
    pending = [text]
    seen = {text}
    while pending:
        view = pending.pop()
        yield view
        for lead in re.finditer(r"[\xc2-\xf4]", view):
            start = lead.start()
            for width in (2, 3, 4):
                try:
                    decoded = (
                        view[start : start + width].encode("latin1").decode("utf8")
                    )
                except UnicodeError:
                    continue
                step = view[:start] + decoded + view[start + width :]
                if step not in seen:
                    seen.add(step)
                    pending.append(step)
        for marker in re.finditer(r"[%&\\^]", view):
            start = marker.start()
            for end in range(start + 2, len(view) + 1):
                word = decode_one(view[start:end])
                if word is not None:
                    step = view[:start] + word + view[end:]
                    if step not in seen:
                        seen.add(step)
                        pending.append(step)


@pytest.mark.parametrize("seed", range(518009, 518013))
def test_oracle(seed):
    rng = random.Random(seed)
    logins = LOGINS + [c + "orbel" for c in "nrtbfvae"]
    hiders = {n: ship_private.Hider(names=[n]) for n in logins}
    for _ in range(3000):
        name = rng.choice(logins)
        index = rng.randrange(len(name))
        while not name[index].isascii() or name[index].isspace():
            index = rng.randrange(len(name))
        value = "".join(
            nested(rng, c)
            if j == index or (j and c.isascii() and rng.random() < 0.2)
            else c
            for j, c in enumerate(name)
        )
        value = rng.choice(SEPARATORS).join(value.split(" "))
        code = rng.choice(ESCAPES) + rng.choice(["[31m", "[01;31m[K", "[K"])
        if name.endswith("orbel") and index and name[0] in "nrtbfvae":
            code += "\\"
        text = code + value
        hider = hiders[name]
        assert ship_private.left("note", text.encode(), hider=hider), text
        hidden = hider.hide(text)
        assert "***" in hidden and len(hidden) <= len(text), text
        assert hider.hide(hidden) == hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)
        for view in readings(hidden):
            plain = re.sub(r"\s+", " ", view.replace("+", " "))
            assert unicodedata.normalize("NFC", name) not in unicodedata.normalize(
                "NFC", plain
            )


def test_ordinary_lines():
    rng = random.Random(518013)
    hider = ship_private.Hider(names=LOGINS)
    choices = [
        r"{\"word\":\"a\nb\",\"ok\":true}",
        r"{\\\"word\\\":\\\"a\\nb\\\"}",
        r"C:\new\tools\bin",
        r"^\w+\s+\d+$",
        "**POST** `/home/list`",
        "src/home/index.tsx",
        "word &amp; word &lt;word&gt;",
        "one two three",
    ]
    lines = [rng.choice(choices) + f" {i}" for i in range(3000)]
    value = "\n".join(lines)
    assert hider.hide(value) == value
    assert not ship_private.left("note", value.encode(), hider=hider)
    lines.insert(1000, "zorbel&#46%3Bvim")
    expected = lines.copy()
    expected[1000] = "***"
    assert hider.hide("\n".join(lines)) == "\n".join(expected)


@pytest.mark.parametrize("value", [r"z\561vim", "z&#461vim", r"z\0561vim"])
def test_digit_after_escape(value):
    check(value, "***", "z.1vim")


def test_invalid_reference_withheld(capsys):
    hider = ship_private.Hider(names=["zorbel.vim"])
    value = "unchanged\n&#99999999; zorbel.vim\nunchanged"
    assert ship_private.left("note", value.encode(), hider=hider)
    assert hider.hide(value) == "unchanged\n[withheld]\nunchanged"
    assert capsys.readouterr().out == "text line 2: invalid character reference\n"


@pytest.mark.parametrize(
    "value,login",
    [
        (r"\nor%61+van+Zorbel", "nora van Zorbel"),
        (r"\noe\u0308bel", "noëbel"),
        (r"[Kz\561vim", "z.1vim"),
    ],
)
def test_local_choices_in_comparable_text(value, login):
    check(value, "[K***" if value.startswith("[K") else "***", login)


F1 = [r"\01%351", r"\015%31", r"\0%3151", r"\01&#53;1", r"\01\x351", r"\01\u00351"]
PRIVATE = [
    "quen.tavrik",
    "quen-tavrik",
    "quen van tavrik",
    "quën.tavrik",
    "nuen.tavrik",
]


@pytest.mark.parametrize("login", PRIVATE)
@pytest.mark.parametrize("piece", F1)
def test_encoded_octal_digit(login, piece):
    check(login.replace("i", piece), "***", login)


def forms(char):
    n = ord(char)
    yield "percent", "".join(f"%{b:02x}" for b in char.encode())
    yield "byte", rf"\x{n:02x}"
    yield "unicode", rf"\u{n:04x}"
    yield "long", rf"\U{n:08x}"
    for width in range(len(f"{n:o}"), 5):
        yield f"octal{width}", "\\" + format(n, f"0{width}o")
    for ending in ("", ";"):
        yield "decimal" + ending, f"&#00{n}" + ending
        yield "hex" + ending, f"&#x00{n:x}" + ending
    if char in "\\/\"'":
        yield "short", "\\" + char
    if char in ".&%\\/":
        yield (
            "named",
            "&"
            + dict(
                zip(".&%\\/", ["period", "amp", "percnt", "bsol", "sol"], strict=True)
            )[char]
            + ";",
        )


@pytest.mark.parametrize("seed", range(518013, 518017))
def test_recursive_grammar(seed):
    from collections import Counter

    rng = random.Random(seed)
    counts = Counter()
    hiders = {n: ship_private.Hider(names=[n]) for n in PRIVATE + ["n\x01v", "n/v"]}
    for case in range(3000):
        name = rng.choice(list(hiders))
        at = rng.randrange(len(name))
        kind, value = rng.choice(list(forms(name[at])))
        # Stratify the rare widths. A one-digit octal needs a control.
        if case < 360:
            kind = ([f"octal{w}" for w in range(1, 5)] + ["short", "named"])[case // 60]
            name = "n\x01v" if kind == "octal1" else "n/v"
            at = 1
            value = dict(forms(name[at]))[kind]
        counts[kind] += 1
        for depth in range(rng.randint(1, 4)):
            i = rng.randrange(len(value))
            if not depth and kind.startswith("octal"):
                i = rng.randrange(1, len(value))
                counts[kind + " nested"] += 1
            sub, piece = rng.choice(list(forms(value[i])))
            counts[sub] += 1
            value = value[:i] + piece + value[i + 1 :]
        # Keep independent escapes around the mark for the oracle to exhaust.
        text = "%20" + name[:at] + value + name[at + 1 :] + "%20"
        hider = hiders[name]
        assert ship_private.left("note", text.encode(), hider=hider), text
        hidden = hider.hide(text)
        assert hidden in ("%20***%20", "[withheld]"), text
        assert not ship_private.left("note", hidden.encode(), hider=hider)
        assert all(name not in v for v in readings(hidden))
    print(seed, counts)
    for key in {k for c in ".\x01/" for k, _ in forms(c)} | {
        f"octal{w} nested" for w in range(1, 5)
    }:
        assert counts[key] >= 50


@pytest.mark.parametrize(
    "text", [r"\1\2", r"C:\2024\x", r"C:\new\table", r"word\\nword"]
)
def test_small_reading_sets(text):
    hider = ship_private.Hider(names=["fexnor.zin"])
    assert hider.hide(text) == text
    assert not ship_private.left("note", text.encode(), hider=hider)


def test_local_folder_across_readings():
    for folder in ("tmp", "media", "run/user", "var/folders"):
        for digit in "017":
            check(rf"see \057{folder}\0%357{digit}/out", "see [path]")


def test_too_many_readings_can_hide_an_entire_name(monkeypatch, capsys):
    import ship_scan

    monkeypatch.setattr(ship_scan, "MAX_CHOICES", 2)
    hider = ship_private.Hider(names=["quen.tavrik"])
    value = "before\n" + r"\0151" + " remaining\nafter"
    assert ship_private.left("note", value.encode(), hider=hider)
    assert hider.hide(value) == "before\n[withheld]\nafter"
    assert capsys.readouterr().out == "text line 2: too many escape readings\n"


def test_literal_short_escape_in_identifier():
    for value in (r"que\n.tavrik", r"qu\en.tavrik", r"que\%6e.tavrik"):
        check(value, "***", "quen.tavrik")
