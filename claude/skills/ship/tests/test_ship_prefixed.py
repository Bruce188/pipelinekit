"""Private text cut over prefixed lines, Windows paths, addresses with letters
outside ASCII, and home folders in a diff. Made-up names only."""

import json

import pytest
import ship_private
from records_fixtures import Two

GONE = "[withheld]"
LOGIN = "jan.kwist"
LEADS = ["+", "-", "> ", "# ", "// ", '"', "* ", "| ", "1. ", "12) ", "   ", "- [x] "]
LEADS += ["+  # ", "> > ", "| - ", "-# > ", "+//", "\t* - "]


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
    # An empty line between two blocks: no code goes on over it.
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
        "zoë@corp.example", "+/home/zork/src", r"C:\dev\jan\2ekwist\a.py",
    ):  # fmt: skip
        assert ship_private.left("note", text.encode(), hider=hider), text
