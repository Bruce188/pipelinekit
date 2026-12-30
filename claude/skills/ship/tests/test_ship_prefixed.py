"""Private text cut over prefixed lines, Windows paths, addresses with letters
outside ASCII, and home folders in a diff. Made-up names only."""

import json

import pytest
import ship_private
from records_fixtures import Two

GONE = "[withheld]"
LOGIN = "jan.kwist"
LEADS = ["+", "-", "> ", "# ", "// ", '"', "* ", "| ", "1. ", "12) ", "   ", "- [x] "]
LEADS += ["+  # ", "> > ", "| - ", "-# > ", "+//", "\t* - ", "<!-- ", "$ "]
LEADS += ["; ", "% ", "... ", "PS C:\\> ", "12: "]


@pytest.fixture
def two(tmp_path):
    found = Two(tmp_path)
    found.cloud.commit()
    found.home.git("pull", "-q")
    found.cloud.judged()
    return found


def sent(two, text, login=LOGIN):
    """The text as a real export puts it on the remote."""
    two.cloud.env["LOGNAME"] = login
    (two.cloud.state_file.parent / "changes.md").write_text(text, encoding="utf-8")
    two.export()
    return two.files()["changes.md"]


@pytest.fixture
def hide(monkeypatch):
    monkeypatch.setenv("HOME", "/home/fixture")
    monkeypatch.setattr(ship_private, "homes", lambda: {"/home/fixture"})

    def run(text, *names):
        hider = ship_private.Hider(names=names or [LOGIN])
        found = hider.hide(text)
        assert hider.hide(found) == found
        assert not ship_private.left("note", found.encode(), hider=hider)
        return found

    return run


def test_a_code_cut_before_a_prefix(two):
    codes = ("%2e", r"\2e", r"\x2e", r"\u002e", r"\056")
    codes += ("&#46;", "&#x2e;", "&period;", r"\N{FULL STOP}")
    blocks = [
        f"so see jan{code[:at]}\n{lead}{code[at:]}kwist"
        for code in codes
        for at in (1, len(code) - 1)
        for lead in LEADS
    ]
    shown = sent(two, "\n\n".join(blocks)).split("\n\n")
    assert len(shown) == len(blocks)
    for block, was in zip(shown, blocks, strict=True):
        first, *rest = block.split("\n")
        assert first == GONE and "wist" not in "".join(rest), was


def test_a_code_cut_into_single_characters(hide):
    for code in (r"\u{2e}", "%2e", "&#46;", "&#x2e;", r"\056"):
        for lead in LEADS:
            text = "\n".join(["see jan" + code[0], *(lead + c for c in code[1:])])
            shown = hide(text + "kwist").split("\n")
            assert len(shown) == len(code)
            assert all(line in (GONE, "*" * len(line)) for line in shown), text


@pytest.mark.parametrize(
    "inside",
    ["\u2028", "\u2029", "\x85", "\x1b[31m", "\x1b[0m\x1b[32m", "\u200b", "\x07",
     "\u2028+ ", "\u2028> # ", "^[[31m"],
)  # fmt: skip
def test_a_code_with_something_unseen_inside(two, inside):
    lines = [
        f"so see jan{code[:at]}{inside}{code[at:]}kwist"
        for code in ("%2e", r"\x2e", "&#46;", r"\2e")
        for at in range(1, len(code))
    ]
    shown = sent(two, "\n".join(lines) + f"\nso see jan%\n{inside}+2ekwist it")
    assert shown.split("\n") == [GONE] * (len(lines) + 2)


def test_colours_around_a_diff_mark(hide):
    text = "\x1b[32m+\x1b[m\x1b[32msee jan%\x1b[m\n\x1b[32m+\x1b[m\x1b[32m2ekwist\x1b[m"
    assert hide(text) == f"{GONE}\n{GONE}"


def test_plain_lines_that_only_look_cut(hide):
    text = "\n".join(
        [
            "run it \\", "    --add \\", "  cd x && \\", "    xargs -0 &&",
            "  not a", "- of 100%", "- go on", "C:\\new\\", "  on", "| 5% |", "| so |",
        ]
    )  # fmt: skip
    assert hide(text) == text


@pytest.mark.parametrize("lead", LEADS)
def test_a_name_with_a_space_over_prefixed_lines(two, lead):
    login = "Zoë Kwistelaar"
    text = f"{lead}by Zoë\n{lead}Kwistelaar and\n\n/home/Zoë\n{lead}Kwistelaar/src"
    shown = sent(two, text, login)
    assert "Zoë" not in shown and "wistelaar" not in shown
    assert shown == f"{lead}by *** and\n\n~/src".strip()


def test_a_name_on_a_line_left_out(two):
    cases = [
        ("by Zoe\nKwistelaar 100%\n\n2d end", f"by ***\n{GONE}\n\n***"),
        ("by Zoe\nKwistelaar 100%\n; 2d end", f"by ***\n{GONE}\n***"),
        ("by Zoe\nKwistelaar grew 5 %\n\nadded later", f"by ***\n{GONE}\n\n{GONE}"),
        ("by Zoe\nKwistelaar uses \\\n\n20 files", f"by ***\n{GONE}\n\n***"),
        ("by Zoe\nKwistelaar 100%\n2d end", f"by ***\n{GONE}\n***"),
        ("by Zoe\nKwistelaar %2d end", f"by ***\n{GONE}"),
        ("see %2d Zoe\nKwistelaar said", f"{GONE}\n*** said"),
    ]
    text = "\n\n".join(before for before, _ in cases)
    assert sent(two, text, "Zoe Kwistelaar") == "\n\n".join(after for _, after in cases)


@pytest.mark.parametrize("lead", ["", "\n", "\n\n", *LEADS])
def test_either_half_of_a_name_beside_a_cut_code(hide, lead):
    for code in ("%2d", r"\u002d", "&#45;", r"\055"):
        for at in range(1, len(code)):
            cut = code[:at] + "\n" + lead + code[at:]
            for block in (
                f"by Zoe\nKwistelaar {cut} end",
                f"see {cut} Zoe\nKwistelaar said",
            ):
                shown = hide(f"before\n{block}\nafter", "Zoe Kwistelaar")
                assert shown.startswith("before\n") and shown.endswith("\nafter")
                assert "Zoe" not in shown and "Kwistelaar" not in shown, block


def test_all_pieces_of_a_name_across_a_line_left_out(hide):
    gap = "\n\n> \n; \n\n"
    text = f"by Jan{gap}van{gap}Kwistelaar 100%\n2d end"
    assert (
        hide(text, "Jan van Kwistelaar")
        == f"by ***\n\n**\n**\n\n***\n\n**\n**\n\n{GONE}\n***"
    )
    text = "by Z\x1b[32moe\u0308\r\n> Kwistelaar %2d"
    assert hide(text, "Zoë Kwistelaar") == f"by ***\r\n{GONE}"
    assert hide("in /home/Zoe\nKwistelaar %2d", "Zoe Kwistelaar") == f"in ~\n{GONE}"
    assert hide("by Jo\n12: Doe %2d", "Jo 12: Doe") == f"by **\n{GONE}"
    text = "by Z\u200boe\u2011Ann\nKwistelaar %2d"
    assert hide(text, "Zoe-Ann Kwistelaar") == f"by ***\n{GONE}"
    assert hide("by\\nZoe\nKwistelaar %2d", "Zoe Kwistelaar") == f"by\\n***\n{GONE}"


@pytest.mark.parametrize(
    "line, shown",
    [
        ("Kwistelaar@corp.example on", "[mail] on"),
        ("> Kwistelaar@corp.example on", "*** on"),
        ("Kwistelaar on /tmp/run/x, a@corp.example", "*** on [path], [mail]"),
    ],
)
def test_other_private_text_on_the_line_that_stays(hide, line, shown):
    assert hide(f"see %2d Zoe\n{line}", "Zoe Kwistelaar") == f"{GONE}\n{shown}"
    text = "see %2d Jan\nvan Kwistelaar@corp.example on"
    assert "corp" not in hide(text, "Jan van Kwistelaar")


def test_a_path_right_behind_a_test_decorator(hide):
    shown = hide(r"\n@pytest.mark.skip/mnt/c/Users/zork/x on")
    assert "zork" not in shown
    text = r"\n@pytest.mark.skip\ndef test_x():"
    assert hide(text) == text


def test_distant_pieces_in_a_large_text(hide):
    prose = "ordinary words here\n" * 1500
    gap = "\n> \n\n; " * 200 + "\n"
    covered = "\n**\n\n**" * 200 + "\n"
    first = f"by Jan{gap}van\nKwistelaar %2d"
    last = f"see %2d Jan\nvan{gap}Kwistelaar said"
    text = f"{prose}{first}\n{prose}{last}\n{prose}"
    expected = f"{prose}by ***{covered}***\n{GONE}\n{prose}"
    expected += f"{GONE}\n***{covered}*** said\n{prose}"
    assert hide(text, "Jan van Kwistelaar") == expected


@pytest.mark.parametrize(
    "text, shown",
    [
        ("zo\\e\nbkwist 100%\n2d on", f"***\n{GONE}\n***"),
        ("zo\\e\nbkwist 100%\n\n2d on", f"***\n{GONE}\n\n***"),
        ("zo\\e\n\n> bkwist %2d", f"***\n\n{GONE}"),
        ("one\nzo\\e\nbkwist\\e\nb %2d", "one\n***\n***\n***"),
        ("%2d zo\\e\nbkwist said\ntwo", f"***\n{GONE}\ntwo"),
        ("run\\e\nbig words\n\nsee %2d now", f"***\n***\n\n{GONE}"),
    ],
)
def test_a_letter_code_cut_beside_a_line_left_out(hide, text, shown):
    assert hide(text, "zo\u00ebkwist") == shown


def test_a_name_keeps_the_line_numbers_and_reasons():
    hider = ship_private.Hider(names=["Zoe Kwistelaar"])
    text = "by Zoe\nKwistelaar 100%\n\n2d end"
    assert hider.hide(text) == f"by ***\n{GONE}\n\n***"
    assert hider.withheld == [("text", i, "a coded character") for i in (2, 3, 4)]
    assert hider.hide(text, names=False) == f"by Zoe\n{GONE}\n\n***"


def test_a_name_away_from_a_line_left_out(hide):
    gap = "\nordinary line" * 100
    text = f"by Zoe\nKwistelaar said{gap}\nsee %2d now\nZoe\nalone"
    assert hide(text, "Zoe Kwistelaar") == f"by *** said{gap}\n{GONE}\nZoe\nalone"


def test_a_name_on_a_line_with_too_many_marks(monkeypatch, hide):
    run = "\u0308" * (ship_private.MARKS + 1)
    comparable = ship_private.comparable

    def checked(text, *args, **kwargs):
        assert run not in text
        return comparable(text, *args, **kwargs)

    monkeypatch.setattr(ship_private, "comparable", checked)
    text = f"by Zoe\nKwistelaar {run}\nby Zoe\nKwistelaar %2d {run}"
    assert hide(text, "Zoe Kwistelaar") == f"by ***\n{GONE}\nby ***\n{GONE}"


@pytest.mark.parametrize(
    "path, rest",
    [
        (r"C:\dev\app\a.py", None),
        (r"D:\data\a.txt", None),
        (r"D:\data\2024\a.txt", None),
        (r"C:\bin\x64\debug\a.dll", None),
        (r"C:\\dev\\app\\a.py", None),
        (r"C:\Program Files (x86)\data\a.txt", None),
        (r"\\files01\data\deploy\a.txt", None),
        (r"\\10.0.0.5\data\a.txt", None),
        (r"src\data\feature\a.ts", None),
        (r"app\dev\a.py", None),
        (r"C:\Users\zork\Desktop\a.txt", r"~\Desktop\a.txt"),
        (r"C:\Users\zork\dev", r"~\dev"),
        (r"C:\Users\zork\data\2024\a.txt", r"~\data\2024\a.txt"),
        (r"C:\Users\zork\2024\a.txt", r"~\2024\a.txt"),
        (r"C:\Users\jan.kwist\Desktop\a.txt", r"~\Desktop\a.txt"),
        (r"D:\jan.kwist\data\a.txt", r"D:\***\data\a.txt"),
    ],
)
def test_a_windows_path_is_sent(two, path, rest):
    text = "\n".join(f.format(path) for f in ("see {} on", "`{}`", "+{}", "- {}, so"))
    assert sent(two, text) == text.replace(path, rest or path)
    assert "ithheld" not in two.export().stdout


@pytest.mark.parametrize(
    "path",
    [
        r"C:\dev\jan\2ekwist\a.py", r"C:\dev\jan\00002ekwist\a.py",
        r"D:\data\jan\56kwist\a.txt", r"D:\data\jan\2e kwist\a.txt",
        r"\\files01\data\jan\2ekwist\a.txt", r"\\jan\2ekwist\data\a.txt",
        r"C:\Users\zork\2ekwist\src\a.txt", r"C:\Users\zo\ebkwist\src\a.txt",
        r"C:\work\jan\2ekwist@corp.example", r"C:\work\x2fhome\2fzork\a.txt",
        r"C:\work\jan\5c 2ekwist\a.txt", r"C:\work\jan\252ekwist\a.txt",
        r"src\app\jan\2ekwist\a.py", r"C:\2024\data\u002e\a.txt",
    ],
)  # fmt: skip
def test_a_windows_path_that_reads_as_a_private_name(two, path):
    assert sent(two, f"one\nsee {path} on\ntwo") == f"one\n{GONE}\ntwo"


@pytest.mark.parametrize(
    "login, path",
    [
        ("zoëkwist", r"C:\work\zo\ebkwist\a.py"),
        ("zoëkwist", r"src\work\zo\ebkwist\a.py"),
        ("zoë kwist", r"C:\work\zo\eb kwist\a.py"),
        ("janúta", r"C:\work\jan\data\a.py"),
        ("an.kwist", r"C:\work\2ean.kwist\a.py"),
    ],
)
def test_a_letter_code_in_a_path_that_reads_as_the_login(hide, login, path):
    assert hide(f"one\nsee {path} on\ntwo", login) == f"one\n{GONE}\ntwo"


@pytest.mark.parametrize(
    "address",
    [
        "zoë@corp.example", "zoe\u0308@corp.example", "ünal.b@corp.example",
        "jan@bücher.example", "jan@corp.exämple", "жан@почта.рф", "zoë.k+x@bü.example",
        "jan@corp\u2011x.example",
    ],
)  # fmt: skip
def test_an_address_with_other_letters(two, address):
    shown = sent(two, f"mail {address}, or <{address}> now")
    assert shown == "mail [mail], or <[mail]> now"


@pytest.mark.parametrize("home", ["/home/zork", "/Users/zork", r"C:\Users\zork"])
def test_a_home_folder_in_a_diff(two, home):
    end = home[-5] + "src"
    leads = ["+", "-", "+#", ">-", "*", "|", "| +", "1. -", "#", "//", "+// ", ' "+']
    text = "\n".join(f"{lead}{home}{end}" for lead in leads)
    if home[0] == "/":
        text = text.replace("///", "//")
    assert sent(two, text) == "\n".join(
        f"{lead}~{end}" if home[0] == "C" or lead != "//" else f"~{end}"
        for lead in leads
    )


def test_a_temporary_folder_in_a_diff(hide):
    assert hide("-/tmp/run-1/x\n+/tmp/run-1/x") == "-[path]\n+[path]"
    text = "**/home/index.tsx\nsrc/-/home/list\nGET /home/list\n**GET** /home/list"
    assert hide(text) == text


def test_the_login_in_the_base_ref_and_the_plan_name(two):
    two.cloud.env["LOGNAME"] = LOGIN
    name = f"3-{LOGIN}-plan"
    two.cloud.judged(
        base_ref=f"refs/remotes/{LOGIN}/main",
        plan_loop={"name": name, "sha256": "c" * 64},
    )
    two.cloud.tested()
    two.export()
    files = two.files()
    assert "kwist" not in "".join(files.values())
    state = json.loads(files["state.json"])
    # Both stay in a form that loop.py reads.
    assert state["base_ref"] == "refs/remotes/origin/main"
    assert state["plan_loop"]["name"] == "plan"
    two.bring()
    assert two.home.loop("status").returncode == 0
    two.export()  # the record on the remote is the same work
    assert "nothing" in two.bring().stdout.lower()


def test_a_public_base_ref_and_plan_name_stay(two):
    plan = {"name": "3-thing", "sha256": "c" * 64}
    two.cloud.judged(base_ref="refs/remotes/upstream/main", plan_loop=plan)
    two.export()
    state = json.loads(two.files()["state.json"])
    assert state["base_ref"] == "refs/remotes/upstream/main"
    assert state["plan_loop"] == plan


def test_the_final_scan_knows_the_same_rules(monkeypatch):
    monkeypatch.setenv("HOME", "/home/fixture")
    hider = ship_private.Hider(names=[LOGIN, "Zoë Kwistelaar"])
    for text in (
        "jan%\n+2ekwist", "jan%\u20282ekwist", "# Zoë\n# Kwistelaar",
        "value %\u202841: word", "value %\n+ 41: word", "value %\u202812: 2e",
        "zoë@corp.example", "+/home/zork/src", r"C:\dev\jan\2ekwist\a.py",
    ):  # fmt: skip
        assert ship_private.left("note", text.encode(), hider=hider), text
    assert not ship_private.left("note", rb"C:\dev\app\a.py", hider=hider)


# "zork" is a login that this machine does not know.
@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("#!/home/zork/bin/sh", "#!~/bin/sh"),
        ("+#!/home/zork/bin/python", "+#!~/bin/python"),
        ("> #!/Users/zork/.venv/bin/python", "> #!~/.venv/bin/python"),
        (r"\\srv\Users\zork\a.txt", r"~\a.txt"),
        (r"\\srv\C$\Users\zork\a.txt", r"~\a.txt"),
        (r"\\srv\Users\zork", "~"),
        ("+cd /c/Users/zork/dev", "+cd ~/dev"),
        ("/cygdrive/c/Users/zork/x", "~/x"),
        ("/c/Users/zork", "~"),
        ("+LDFLAGS=-L/home/zork/lib", "+LDFLAGS=-L~/lib"),
        ("app.py-12-/home/zork/a.py", "app.py-12-~/a.py"),
        (r"C:\Users\zork\Temp\pytest-of-zork", r"~\Temp\[path]"),
        (r"C:\Users\zork\Temp\pytest-of-zork\a", r"~\Temp\[path]\a"),
        ("/Users/Anna Vesterby", "~"),
        ("HOME=/home/Anna Vesterby\nnext", "HOME=~\nnext"),
        ('cd "/Users/Anna Vesterby"', 'cd "~"'),
        ("/c/Users/Anna Vesterby", "~"),
    ],
)
def test_a_home_folder_of_a_login_the_machine_does_not_know(hide, text, shown):
    assert hide(text) == shown


@pytest.mark.parametrize(
    "text",
    [
        "#!/usr/bin/env python3",
        r"\\srv\share\a.txt",
        "src-1/home/page.py",
        "https://example.org/c/Users/list",
        "see pytest-of and pytest-offline",
    ],
)
def test_what_only_looks_like_such_a_folder_stays(hide, text):
    assert hide(text) == text


def test_words_after_a_home_folder_stay(hide):
    assert hide("/Users/zork Then more words") == "~ Then more words"


@pytest.mark.parametrize(
    "address",
    [
        "สมศรี@example.org",
        "somchai@ตัวอย่าง.ไทย",
        "မောင်@example.org",
        "សុខ@example.org",
        "𑄌𑄋𑄴𑄟𑄳𑄦@example.org",
    ],
)
def test_an_address_with_the_marks_of_any_script(hide, address):
    assert hide(f"mail {address} now") == "mail [mail] now"
