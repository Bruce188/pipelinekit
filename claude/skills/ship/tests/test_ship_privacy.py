"""Export privacy checks with synthetic machine identifiers."""

import random

import pytest
import ship_private

GONE = "[withheld]"


def check(value, expected, login="sample.code"):
    hider = ship_private.Hider(names=[login])
    assert ship_private.left("note", value.encode(), hider=hider)
    assert hider.hide(value) == expected
    assert not ship_private.left("note", expected.encode(), hider=hider)


def test_partial_escapes(monkeypatch):
    monkeypatch.setenv("HOME", "/home/fixture")
    check("sample&#46%3Bcode", GONE)
    check(r"sample\0%356code", GONE)
    check("&#47%3Bhome&#47%3Bfixture", GONE)
    check(r"sample&#4\x36%3bcode", GONE)


def test_reading_budget():
    text = "prefix " + "%41" * 100 + " suffix"
    assert ship_private.Hider(names=[]).hide(text) == GONE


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
        else:
            value = "sample" + part + "code"
        assert hide(value) == GONE, value


@pytest.mark.parametrize("escape", ["\x1b", r"\x1b", r"\u001b", r"\033", "&#27;"])
def test_colour(escape):
    prefix = escape + "[32m"
    raw = escape == "\x1b"
    check(prefix + "sample@box", prefix + "***@box" if raw else GONE, "sample")
    check("sam" + prefix + "ple", "***" if raw else GONE, "sample")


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
    check(value, GONE, "samëple")


def test_mixed_escapes_across_words(monkeypatch):
    monkeypatch.setenv("HOME", "/home/sample team")
    check("s&#97%3Bmple t&#101%3Bam", GONE, "sample team")
    check("/home/sample t&#101%3Bam/docs", GONE)


@pytest.mark.parametrize("mark", ["**", "_", "~~", "`", "***"])
def test_marked_method(mark):
    hider = ship_private.Hider(names=["zorbel.vim"])
    prefix = f"{mark}GET{mark} "
    assert hider.hide(prefix + "%2Fhome%2Flist") == GONE
    for route in ["/home/list", "/home/list/docs"]:
        text = prefix + route
        assert hider.hide(text) == text
        assert not ship_private.left("note", text.encode(), hider=hider)
    assert hider.hide(prefix + "/home/zorbel.vim") == prefix + "~"


CODED_ESCAPES = [r"\x1b", r"\033", r"\u001b", "&#27;", "&#x1b;"]
ESCAPES = ["\x1b", r"\e", r"\E", "^[", *CODED_ESCAPES, "", "unknown"]
SEPARATORS = [" ", "  ", "\n", "\t", "&nbsp;", "+", "%20", "\u2003"]
LOGINS = ["zorbel.vim", "zorbel-vim", "Nadia van Zorbel", "zoëbel", "zoe\u0308bel"]


@pytest.mark.parametrize("esc", ESCAPES)
def test_colour_boundary(esc):
    prefix = esc + "[31m"
    expected = GONE if esc in CODED_ESCAPES else prefix + "***"
    check(prefix + LOGINS[0], expected, LOGINS[0])


@pytest.mark.parametrize("sep", SEPARATORS)
def test_word_spacing(sep):
    expected = GONE if sep in ("&nbsp;", "%20") else "***"
    check(sep.join(LOGINS[2].split()), expected, LOGINS[2])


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
        depth = rng.randint(1, 3)
        for _ in range(depth):
            part = encode(rng, part[0]) + part[1:]
        value = value[:index] + part + value[index + 1 :]
        before, after = colour(), colour().replace("unknown", "")
        text = before + value + after
        hider = hiders[name]
        assert ship_private.left("note", text.encode(), hider=hider), text
        hidden = hider.hide(text)
        # A single percent, numeric HTML or Unicode escape still identifies
        # the other words. Preserve surrounding colours on uncoded lines.
        split = "\n" in value and depth == 1 and part.startswith(("%", "&#", r"\u"))
        expected = []
        for line in text.split("\n"):
            if any(code in line for code in (part, "&nbsp;", "%20", *CODED_ESCAPES)):
                line = GONE if len(line) >= 10 else "***"
            elif split:
                for word in name.split():
                    line = line.replace(word, "***")
            expected.append(line)
        assert hidden == "\n".join(expected), text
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
        expected = GONE if "&amp;" in text else text
        assert hider.hide(text) == expected
        assert not ship_private.left("note", expected.encode(), hider=hider)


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
    # A mark is never longer than the line it stands for.
    check(value, GONE if len(value) >= 10 else "***", "zoëbel")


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
        assert GONE in hidden and len(hidden) <= len(text), text
        assert hider.hide(hidden) == hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)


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
    lines.insert(1000, "zorbel&#46%3Bvim")
    expected = [GONE if "&" in line else line for line in lines]
    value = "\n".join(expected)
    assert hider.hide("\n".join(lines)) == value
    assert hider.hide(value) == value
    assert not ship_private.left("note", value.encode(), hider=hider)


@pytest.mark.parametrize("value", [r"z\561vim", "z&#461vim", r"z\0561vim"])
def test_digit_after_escape(value):
    check(value, "***", "z.1vim")


def test_invalid_reference_withheld(capsys):
    hider = ship_private.Hider(names=["zorbel.vim"])
    value = "unchanged\n&#99999999; zorbel.vim\nunchanged"
    assert ship_private.left("note", value.encode(), hider=hider)
    assert hider.hide(value) == "unchanged\n[withheld]\nunchanged"
    assert hider.withheld == [("text", 2, "a coded character")]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "value,login",
    [
        (r"\nor%61+van+Zorbel", "nora van Zorbel"),
        (r"\noe\u0308bel", "noëbel"),
        (r"[Kz\561vim", "z.1vim"),
    ],
)
def test_local_choices_in_comparable_text(value, login):
    check(value, GONE, login)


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
    check(login.replace("i", piece), GONE, login)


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
        text = "%20" + name[:at] + value + name[at + 1 :] + "%20"
        hider = hiders[name]
        assert ship_private.left("note", text.encode(), hider=hider), text
        hidden = hider.hide(text)
        assert hidden == GONE, text
        assert not ship_private.left("note", hidden.encode(), hider=hider)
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
    if "2024" in text:  # reads as octal
        check(text, "***")
        return
    assert hider.hide(text) == text
    assert not ship_private.left("note", text.encode(), hider=hider)


def test_local_folder_across_readings():
    for folder in ("tmp", "media", "run/user", "var/folders"):
        for digit in "017":
            check(rf"see \057{folder}\0%357{digit}/out", GONE)


def test_literal_short_escape_in_identifier():
    for value in (r"que\n.tavrik", r"qu\en.tavrik"):
        check(value, "***", "quen.tavrik")
    check(r"que\%6e.tavrik", GONE, "quen.tavrik")
