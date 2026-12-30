"""A line that holds a coded character is not sent. Made-up names only."""

import html
import json
import random
import re
import unicodedata
from collections import Counter
from itertools import product
from time import monotonic

import pytest
import ship_private
from records_fixtures import Two
from ship_fixtures import gates
from ship_withheld import report

LOGIN = "quen.tavrik"
TOKEN = "ghp_" + "a1" * 18
GONE = "[withheld]"


@pytest.fixture
def two(tmp_path):
    found = Two(tmp_path)
    found.cloud.commit()
    found.home.git("pull", "-q")
    found.cloud.env["LOGNAME"] = LOGIN
    return found


@pytest.fixture
def hider(monkeypatch):
    monkeypatch.setenv("HOME", "/home/fixture")
    return ship_private.Hider(names=[LOGIN])


def codes(char):
    """Every way to write one character that a finding or the rule names."""
    n = ord(char)
    found = [
        f"\\u{{{n:x}}}", f"\\x{{{n:x}}}", f"\\u{{00{n:x}}}", f"\\x{{00{n:x}}}",
        f"\\X{n:x}", f"\\x{n:02x}", f"\\u{n:04x}", f"\\U{n:08x}",
        f"\\N{{{unicodedata.name(char)}}}", f"\\o{{{n:o}}}",
        f"\\{n:03o}", f"\\0{n:03o}", f"\\{n:x}", f"\\0000{n:x}",
        f"`u{{{n:x}}}", f"%{n:02x}", f"%{n:02X}", f"%u{n:04x}",
        f"&#{n};", f"&#{n}", f"&#x{n:x};", f"&#x{n:x}", f"&#X{n:X};",
    ]  # fmt: skip
    if char == ".":
        found += ["&period;", "&period"]
    return found


def spelled(text, at):
    for code in codes(text[at]):
        yield text[:at] + code + text[at + 1 :]
        if code[0] == "\\":
            for more in range(1, 13):
                yield text[:at] + "\\" * more + code + text[at + 1 :]


@pytest.mark.parametrize(
    "text",
    [
        LOGIN,
        f"/home/{LOGIN}/src",
        "/home/zork",
        f"{LOGIN}@corp.example",
        TOKEN,
        "no name in here",
    ],
)
def test_a_coded_line_is_withheld(hider, text):
    for at in {0, len(text) // 2, text.find("."), text.find("@"), len(text) - 1}:
        values = [*spelled(text, at), text[:at] + f"%25{ord(text[at]):02x}" + text[at:]]
        for value in values if at >= 0 else ():
            full = f"before\n{value} it\nafter"
            assert hider.hide(full) == f"before\n{GONE}\nafter", value
            assert hider.hide(f"{value} it") == GONE
            assert ship_private.left("note", value.encode(), hider=hider)


@pytest.mark.parametrize(
    "value",
    [
        r"quen.tavr\u{69}k", r"quen.tavr\x{69}k", "quen.tavr%u0069k",
        r"quen\u{2e}tavrik", r"\u{71}uen.tavrik", r"quen\u{40}corp.example",
        r"\u{2f}home\u{2f}zork", r"/home/quen\u{2e}tavrik/src",
        r"/home/quen.tavr\u{69}k/src", "quen&hyphen;tavrik", "quen&#8209;tavrik",
        "quen&hyphentavrik", "zoÃ«tavrik", "a &amp; b here", "of 100%25 there",
    ],
)  # fmt: skip
def test_the_values_of_the_findings(hider, value):
    assert hider.hide(f"one\n{value}\ntwo") == f"one\n{GONE}\ntwo"


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_a_code_across_a_line_break(hider, end):
    for code in [*codes("i"), "&hyphen;", "&period", "%u0069"]:
        for at in range(1, len(code)):
            text = f"say quen.tavr{code[:at]}{end}{code[at:]}k is here"
            assert hider.hide(f"one{end}{text}{end}two") == (
                f"one{end}{GONE}{end}{GONE}{end}two"
            ), code
    assert hider.hide(end.join(["one", "%", "", "69 end"])) == end.join(
        ["one", "*", "", "***"]
    )
    for pair in ("of 100%", "it is"), ("see &", "zip"), (r"a \d", "zip"):
        text = end.join(["one", *pair, "69 end"])
        assert hider.hide(text) == text


def test_the_pairs_of_the_rule(hider):
    for a, b in (r"\x6", "9"), ("&hyp", "hen;"), ("%", "69"):
        text = f"it is quen{a}\n{b}tavrik it is"
        assert hider.hide(text) == f"{GONE}\n{GONE}"


def test_a_code_cut_over_many_lines(hider):
    for code in [*codes("-"), *codes("i"), r"\uu002e", r"\ff0d", "&hyphen;"]:
        text = "\n".join(["one", "say quen.tavr" + code[0], *code[1:], "", "two"])
        lines = hider.hide(text).split("\n")
        # The end of a code can be left out: the character is whole without it.
        assert lines[:2] == ["one", GONE] and set(lines[2:4]) == {"*"}, code
        assert lines[-2:] == ["", "two"]
    assert hider.hide("of 100%\n\n2\n\ne end") == "***\n\n*\n\n***"
    assert hider.hide("| value % |\n\n| 2e end |") == f"{GONE}\n\n{GONE}"
    assert hider.hide("of 100%\n\nnext") == "of 100%\n\nnext"


def test_blank_lines_count_in_export(two):
    two.cloud.judged(notes=["value %\n\n\n2e end"])
    assert "Withheld from state.json: 4 lines" in two.export().stdout
    assert json.loads(two.files()["state.json"])["notes"] == ["***\n\n\n***"]


def test_source_examples(hider):
    text = r'prefix "file://" and \band\b and \n@pytest.mark.skip'
    assert hider.hide(text) == text
    assert not ship_private.left("note", text.encode(), hider=hider)
    for private in (r"\ba ", r"\nuser@example.org", f"file:///home/{LOGIN}/src"):
        assert hider.hide(private) != private


@pytest.mark.parametrize(
    "text",
    [
        '"file://" */home/zork/src*',
        "file:// */home/zork/src",
        "1. file:// */home/zork/src*",
        '> "file://" */home/zork/src*',
        '- "file://"#/home/zork/src',
        f"file:// {LOGIN}-/home/zork/src",
        r"\band\b */home/zork/src",
        r"\band\b https://x.example/a|file:///home/zork/x",
        r"1. be it/x+file:///home/zork/x) \band\b",
    ],
)
def test_home_beside_source(hider, text):
    hidden = hider.hide(text)
    assert "zork" not in hidden
    if "file://" in text and "file:///" not in text and hidden != GONE:
        assert "file://" in hidden
    assert hider.hide(hidden) == hidden


def test_source_prefix_hides_like_slashes(hider):
    marks = "*#!+-<>|"
    runs = [a + b for a in marks for b in ["", *marks]]
    paths = ("/home/zork/src", "/Users/zork/src", r"C:\Users\zork\src")
    for parts in product(
        ("", "> ", "- ", "1. "), ('"file://"', "file://"), ("", " "), runs, paths
    ):
        text = "".join(parts)
        hidden = hider.hide(text)
        expected = hider.hide(text.replace("file://", "//"))
        assert hidden.replace("file://", "//") == expected, text


@pytest.mark.parametrize(
    "source", ['"file://"', "file://", r"\band\b", r"\n@pytest.mark.skip"]
)
def test_source_stays_beside_hidden_path(hider, source):
    assert hider.hide(source) == source
    assert hider.hide(f"{source} /home/zork/src") == f"{source} ~/src"


BAD_SOURCE = (
    "//home/zork is a file:// path",
    "n@p.file://",
    r'"\n@pytest.mark.skip.file://"',
)


@pytest.mark.parametrize("line", BAD_SOURCE)
def test_source_never_stops_an_export(hider, line):
    for text in (line, f"before\n{line}\nafter"):
        assert not ship_private.left("note", hider.hide(text).encode(), hider=hider)


def test_only_the_source_line_that_failed_changes(hider):
    first, last = 'if url.startswith("file://"):', r're.compile(r"\band\b")'
    text = f"{first}\r\n{BAD_SOURCE[0]}\n{last}"
    assert hider.hide(text) == f"{first}\r\n//home/zork is a // path\n{last}"
    assert not hider.withheld


def test_random_source_lines(hider, monkeypatch):
    rng = random.Random(589)
    sources = ("file://", r"\band\b", r"\n@pytest.mark.skip")
    pieces = (
        *sources, "n@p.", "//home/zork", "/home/zork/src", r"C:\Users\zork\src",
        LOGIN, "*", "#", "|", ">", '"', "'", " ", "word", "is", "%", "2e",
    )  # fmt: skip
    never = re.compile(r"(?!)")
    # Inside a longer word a login is no login: such a text is sent as it is.
    private = re.compile(rf"zork|(?<!\w){re.escape(LOGIN)}(?!\w)")
    for _ in range(2500):
        end = rng.choice(("\n", "\r\n", "\r"))
        text = end.join(
            "".join(rng.choices(pieces, k=rng.randint(1, 5)))
            for _ in range(rng.randint(1, 4))
        )
        hider.withheld.clear()
        with monkeypatch.context() as patch:
            patch.setattr(ship_private, "SOURCE", never)
            old = hider.hide(text)
        entries = hider.withheld.copy()
        hider.withheld.clear()
        new = hider.hide(text)
        if not hider.check(old, sources=False)[0]:
            assert not ship_private.left("note", new.encode(), hider=hider), text
        changed = set()
        rows = zip(old.split(end), new.split(end), strict=True)
        for i, (before, after) in enumerate(rows, 1):
            shown = Counter(private.findall(after))
            assert not shown - Counter(private.findall(before)), text
            if before != after:
                assert any(source in after for source in sources), text
                changed.add(i)
        assert hider.withheld == [row for row in entries if row[1] not in changed], text


def test_changed_or_unreadable_export(hider):
    sent = hider.hide("ordinary text\n" * 5000).encode()
    assert not ship_private.left("note", sent, hider=hider)
    assert ship_private.left("note", sent + LOGIN.encode(), hider=hider)
    assert "UTF-8" in ship_private.left("note", sent + b"\xff", hider=hider)


def test_a_java_code_with_more_than_one_u(hider):
    for many in range(1, 5):
        text = f"jan\\{'u' * many}002ekwist"
        assert hider.hide(f"one\n{text}\ntwo") == f"one\n{GONE}\ntwo"
        assert ship_private.left("note", text.encode(), hider=hider)


@pytest.mark.parametrize(
    "value",
    [
        r"zo\eb .kwist", r"zo\EB kwist", r"zo\eb\.kwist", r"jan\ff0dkwist",
        r"jan\fe63 kwist", r"jan\FF0Ekwist", r"jan\ff20kwist", r"see \ff0fhome",
        r"jan\ff3ckwist", r"jan\ff3fkwist", r"jan\ff11 kwist", r"jan\\ff0dkwist",
        r"/tmp/zo\eb .kwist", r"/home/x/jan\ff0dkwist", r"jan\ad kwist",
        r"z\ba kwist it",
    ],
)  # fmt: skip
def test_a_css_code_that_starts_with_a_letter(hider, value):
    assert hider.hide(f"one\n{value}\ntwo") == f"one\n{GONE}\ntwo"
    assert ship_private.left("note", value.encode(), hider=hider)


@pytest.mark.parametrize("name", ["dave", "alice", "eve", "ebba", "fay", "carol"])
def test_a_name_behind_a_short_escape_is_no_css_code(monkeypatch, name):
    monkeypatch.setenv("HOME", "/home/fixture")
    hide = ship_private.Hider(names=[name]).hide
    for letter in "abcdefABDE":
        text = rf"match \{letter}{name}\b or \{letter}/home/{name}/x"
        assert hide(text) == rf"match \{letter}***\b or \{letter}~/x"
        assert hide(rf"C:\Users\{name}\x and D:\{name}\x") == r"~\x and D:\***\x"
        assert hide(rf"{name}\fagain {name}\\bagain") == r"***\fagain ***\\bagain"
        assert hide(rf"{name}\eb .kwist") == GONE
        assert hide(rf"{name}\ff0dkwist") == GONE
    # The code goes with the private piece around it.
    assert hide(r"see /home/jan\ff0dkwist/src") == "see ~/src"
    for text in (r"\bdead\b", r"\begin{x} \d\d", r"\bcd /x", r"a\c b"):
        assert hide(text) == text


def test_a_long_unicode_code_has_eight_digits(hider):
    for path in (r"\\wsl$\Ubuntu\home\dave\z", r"\\wsl.localhost\Ubuntu\home\dave\z"):
        assert hider.hide(f"see {path} on") == r"see ~\z on"
    assert hider.hide(r"in D:\Ubuntu and D:\UAE or") == r"in D:\Ubuntu and D:\UAE or"
    code = r"quen.tavr\U00000069"
    assert hider.hide(code + "k") == GONE
    for end in range(len(code) - 7, len(code)):
        assert hider.hide(code[:end] + "\nother") == GONE + "\nother"


def test_plain_lines_with_a_short_escape_stay(hider):
    text = "\n".join(rf"word{i}\nword" for i in range(2**20 // 14))
    text = (text + "\nword" * (2**20 // 5))[: 2**20]
    assert len(text) == 2**20
    assert hider.hide(text) == text
    assert not ship_private.left("note", text.encode(), hider=hider)


def test_a_method_on_the_line_before_a_home_folder(hider):
    # As \\G and ET it is no method, so the folder below can be a home.
    for gap in ("\n", "\n\n", "\n \n\n"):
        for lead in ("x\\GET", "\\GET", "x \\\\post"):
            assert hider.hide(f"{lead}{gap}/home/zork/a") == f"{lead}{gap}~/a"
        for lead in ("GET", "x **POST**", r"a\"b PUT"):
            text = f"{lead}{gap}/home/zork/a"
            assert hider.hide(text) == text
    # The last line has escapes, the route above it has none.
    text = "GET\n\n/home/zork/a\n\n\\e[31mred"
    assert hider.hide(text) == text


LEADS = r"\n \t \r \b \f \v \a \e \E \d \w \s \0 \9"


@pytest.mark.parametrize("lead", LEADS.split())
@pytest.mark.parametrize("more", ["", "\\", "\\\\\\"])
def test_private_text_behind_a_short_escape(hider, lead, more):
    lead = "ran" + more + lead
    for text, mark in (
        (LOGIN, "***"),
        (TOKEN, "[token]"),
        ("/home/other/x", "~/x"),
        ("/tmp/x", "[path]"),
        ("/root/x", "~/x"),
        (r"C:\Users\other\x", r"~\x"),
        (r"\home\other\x", r"~\x"),
    ):
        if lead[-1].isdigit() and text[0] == "C":
            continue  # octal or CSS, so a coded character
        assert hider.hide(f"{lead}{text} on") == f"{lead}{mark} on"
        assert ship_private.left("note", f"{lead}{text}".encode(), hider=hider)
        colour = lead + r"\e[31m"
        assert hider.hide(f"{colour}{text} on") == f"{colour}{mark} on"


def test_short_escapes_stay(hider):
    text = (
        r"\n \t \r \b \f \v \a \e \E \0 \5 \9 \" \' \/ \\ \d \w \s ^\w+\s+\d+$ "
        r"C:\new\table word\\nword {\"a\":\"b\/c\n\"} ^[a-z] 5% & so on host:port"
    )
    assert hider.hide(text) == text
    assert not ship_private.left("note", text.encode(), hider=hider)
    assert hider.withheld == []


def test_backslashes_inside_a_name(hider):
    for at in range(1, len(LOGIN)):
        for count in (1, 2, 5):
            name = LOGIN[:at] + "\\" * count + LOGIN[at:]
            if ship_private.split_codes(name)[2]:
                continue
            assert hider.hide(f"by {name} now") == "by *** now"
            assert hider.hide(f"/home/{name}/src") == "~/src"


HYPHENS = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"


@pytest.mark.parametrize("char", HYPHENS)
def test_other_hyphens(monkeypatch, char):
    monkeypatch.setenv("HOME", "/home/fixture")
    for login in ("quen-tavrik", f"quen{char}tavrik"):
        hide = ship_private.Hider(names=[login]).hide
        for name in ("quen-tavrik", f"quen{char}tavrik"):
            text = f"by {name}, /home/{name}/src, /home/{name} and {name}@corp.example"
            assert hide(text) == "by ***, ~/src, ~ and [mail]"
    # Between words it stays, and is no part of an address or a path.
    text = f"one{char}two a{char}b"
    assert hide(text) == text
    assert hide(f"see{char}/tmp/x or{char}a@b.example") == (
        f"see{char}[path] or{char}[mail]"
    )


@pytest.mark.parametrize("esc", ["\x1b", "^[", r"\e", r"\E", r"\\e"])
def test_colour_codes_stay_and_are_seen_through(hider, esc):
    text = f"{esc}[01;31m{esc}[Kred{esc}[0m"
    assert hider.hide(text) == text
    assert hider.hide(f"by quen{esc}[31m.tavrik on") == "by *** on"
    assert hider.hide(f"{esc}[31m{LOGIN}{esc}[0m") == f"{esc}[31m***{esc}[0m"
    letters = ship_private.Hider(names=["zoëbel"])
    assert letters.hide(f"{esc}[31mzoe\u0308bel{esc}[0m") == f"{esc}[31m***{esc}[0m"


def test_a_long_run_of_combining_marks(hider):
    text = "one\ne" + "\u0301" * 257 + "\ntwo"
    assert hider.hide(text) == f"one\n{GONE}\ntwo"
    assert hider.withheld == [("text", 2, "too many combining marks")]


# ------------------------------------------------------------ random mixes


def undone(text):
    """Every escape undone until none is left; no code shared with the export."""
    names = "|".join(sorted((k.rstrip(";") for k in html.entities.html5), key=len))
    names = "|".join(reversed(names.split("|")))
    short = dict(zip("nrtbfvaeE0", "\n\r\t\b\f\v\a\x1b\x1b\0", strict=True))

    def number(digits, base):
        return chr(min(int(digits, base), 0x10FFFF))

    steps = [
        (r"(?:\\+[xXuU]|`u)\{0*([\da-fA-F]{1,6})\}", lambda m: number(m[1], 16)),
        (r"\\+[xX]([\da-fA-F]{1,2})", lambda m: number(m[1], 16)),
        (r"\\+u([\da-fA-F]{4})", lambda m: number(m[1], 16)),
        (r"\\+U([\da-fA-F]{8})", lambda m: number(m[1], 16)),
        (r"\\+o\{([0-7]+)\}", lambda m: number(m[1], 8)),
        (r"\\+N\{([A-Z -]+)\}", lambda m: unicodedata.lookup(m[1])),
        (r"\\+([0-7]{3,4})", lambda m: number(m[1], 8)),
        (r"%u([\da-fA-F]{4})", lambda m: number(m[1], 16)),
        (r"%([\da-fA-F]{2})", lambda m: number(m[1], 16)),
        (r"&#[xX]([\da-fA-F]+);?", lambda m: number(m[1], 16)),
        (r"&#(\d+);?", lambda m: number(m[1], 10)),
        (rf"&({names});?", lambda m: html.unescape(f"&{m[1]};")),
        (r"\\+([nrtbfvaeE0])", lambda m: short[m[1]]),
        (r"\\+", lambda m: ""),
    ]
    for pattern, change in steps * 8:
        text = re.sub(pattern, change, text)
    return re.sub(f"[{HYPHENS}]", "-", text)


def wrapped(rng, char):
    value = char
    for _ in range(rng.randint(1, 4)):
        at = rng.randrange(len(value))
        value = value[:at] + rng.choice(codes(value[at])) + value[at + 1 :]
    return "\\" * rng.choice([0, 0, 1, 3]) + value


def test_the_decoder_of_these_tests_reads_every_code():
    for char in "i.-":
        for code in codes(char):
            if code != f"\\{ord(char):x}" and not code.startswith("\\0000"):
                assert undone(f"a{code}z") == f"a{char}z", code


@pytest.mark.parametrize("seed", range(518017, 518021))
def test_random_mixes(hider, seed):
    rng = random.Random(seed)
    private = [LOGIN, f"{LOGIN}@corp.example", TOKEN, "/home/zork/src", f"/tmp/{LOGIN}"]
    words = ("quen.tavrik", "corp.example", TOKEN, "zork")
    ordinary = ["see docs/guide.md", r"a\tb \d+", "100% of it", "src/home/index.tsx"]
    for _ in range(400):
        lines, kept = [], []
        for _ in range(rng.randint(1, 5)):
            kind = rng.randrange(3)
            text = rng.choice(ordinary if not kind else private)
            if kind == 2:
                for _ in range(rng.randint(1, 3)):
                    at = rng.randrange(len(text))
                    text = text[:at] + wrapped(rng, text[at]) + text[at + 1 :]
            elif kind == 1:
                text = rng.choice(["", r"\n", r"\\t", "\\", r"\e[31m", "("]) + text
            lines.append(f"- {text} .")
            kept.append(kind)
        cut = rng.choice(["\n", "\r\n", "\r"])
        hidden = hider.hide(cut.join(lines))
        shown = hidden.split(cut)
        assert len(shown) == len(lines)
        for line, was, kind in zip(shown, lines, kept, strict=True):
            assert line == (was if kind == 0 else GONE if kind == 2 else line), was
            assert kind != 1 or line != GONE
        for view in (hidden, hidden.replace(cut, "")):
            assert not any(word in undone(view) for word in words), lines
        assert hider.hide(hidden) == hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)


# ------------------------------------------------------------ the export


def test_export_counts_the_withheld_lines(two):
    two.cloud.judged()
    folder = two.cloud.state_file.parent
    (folder / "changes.md").write_text(
        "a &amp; b is one\nplain\nc%\n69 is a pair\nplain\ne" + "\u0301" * 300 + "\n"
    )
    (folder / "questions.md").write_text("nothing to hide\n")
    two.cloud.tested(
        notes="plain\n%41 is coded\nand &lt; too", criteria=[r"#1 \x41 it"]
    )
    done = two.export()
    said = [x for x in done.stdout.splitlines() if x.startswith("Withheld")]
    assert said == [
        "Withheld from changes.md: 4 lines, a coded character in line 1, lines 3-4; "
        "too many combining marks in line 6",
        "Withheld from uat.json: 3 lines, a coded character in rounds[0].notes "
        "lines 2-3, rounds[0].criteria[0] line 1",
    ]
    files = two.files()
    marks = [GONE, "plain", "**", GONE, "plain", GONE]
    assert files["changes.md"].splitlines() == marks
    assert files["questions.md"] == "nothing to hide"
    assert "ithheld from" not in two.bring().stdout


def test_a_long_report_is_cut_short():
    rows = [("notes.md", n, "a coded character") for n in range(1, 401, 2)]
    (line,) = report(rows, ["notes.md", "other.md"])
    assert line.startswith("Withheld from notes.md: 200 lines, a coded character in ")
    assert line.endswith("line 199 and 100 more places")


def test_status_and_import_print_nothing_new(two):
    text = "it shows &lt;b&gt; as %41"
    two.cloud.judged()
    two.cloud.tested(criteria=[f"#1 {text}"])
    two.refresh(two.cloud, bodies={"1": f"- [ ] {text}"})
    assert "Withheld from uat.json" in two.export().stdout
    assert "Withheld" not in two.bring().stdout
    done = two.home.ship("status", "--json")
    json.loads(done.stdout)
    assert gates(done)["tested"]["state"] == "pass"
    two.refresh(two.cloud, bodies={"1": f"- [ ] {text}\n- [ ] and %42 more"})
    done = two.home.ship("status", "--json")
    json.loads(done.stdout)
    assert gates(done)["tested"]["state"] == "fail"
    assert "Withheld from" not in done.stdout + done.stderr
    # A later record goes on from the first one, on both sides.
    two.cloud.tested(criteria=[f"#1 {text}"])
    two.export()
    two.bring()
    assert len(two.home.tests()["rounds"]) == 2


def test_a_coded_key_refuses_the_export(two):
    two.cloud.tested(extra={"plain": 1, "quen%2etavrik": 1})
    done = two.export(code=1)
    assert "uat.json.rounds[0].extra.key[1] cannot be preserved" in done.stdout
    assert "tavrik" not in done.stdout + done.stderr


def test_the_value_is_checked_not_its_json(two):
    notes = 'say "x" and\nzoë — then\ttab \x01 \U0001f600'
    two.cloud.tested(notes=notes)
    assert "Withheld" not in two.export().stdout
    record = json.loads(two.files()["uat.json"])["rounds"][0]
    assert record["notes"] == notes


def big(kind):
    rng, size = random.Random(518021), 2**20
    pieces = [*codes("i"), "&amp;", "%25", "\\", "&", "\\n"]
    if kind == "nested":
        text = "".join(rng.choices(pieces, k=size // 4))
    elif kind == "lines":
        text = "".join(rng.choices([*pieces, "\n", " a\n", "%\n"], k=size // 4))
    else:
        prose = "see the notes in docs/guide.md for `x` - zoe, and it"
        words = [*prose.split(), LOGIN, "src/home/index.tsx"]
        words += [r"{\"a\":\"b\/c\"}"] * (kind != "prose")
        if kind == "dense":
            words += [
                r"C:\Users\other\x",
                "/home/zork/src",
                "/tmp/run/x",
                "a@b.example",
            ]
            words += [f"/home/{LOGIN}/x", "/root/x", "zoë —", "l’été", "one\u2013two"]
        end = " " if kind == "one line" else "\n"
        rows = (" ".join(rng.choices(words, k=12)) for _ in range(size // 60))
        text = end.join(rows)
    return text.encode()[:size].decode("utf-8", "ignore")


@pytest.mark.parametrize("kind", ["nested", "lines", "prose", "one line", "dense"])
def test_the_time_of_a_large_export(two, kind):
    two.cloud.judged()
    text = big(kind)
    assert 2**20 - 4 < len(text.encode()) <= 2**20
    (two.cloud.state_file.parent / "changes.md").write_text(text)
    start = monotonic()
    two.export()
    took = monotonic() - start
    print(f"{kind}: {took:.2f} s")
    assert took < 5
    if kind in ("prose", "one line"):
        expected = text.replace(LOGIN, "***").strip()
        assert two.files()["changes.md"] == expected
    if kind == "dense":
        sent = two.files()["changes.md"]
        assert not re.search(r"tavrik|zork|other|root|/tmp|@", sent)
        assert sent.count("one\u2013two") > 1000
