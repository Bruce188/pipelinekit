"""Growth checks for the privacy scan on long notes."""

import random
import signal
from time import process_time

import pytest
import ship_private

RUNS = [
    "/",
    "\\",
    "//",
    "%25",
    "&",
    "%",
    "+",
    "-",
    ".",
    "@",
    " ",
    "\n",
    "a",
    "/home/",
    "/tmp/",
    "\\\\",
]


@pytest.fixture(autouse=True)
def time_limit():
    """Interrupt even a scan that never returns."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def expired(*_):
        pytest.fail("privacy scan exceeded 60 seconds")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(60)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def elapsed(scan, text):
    start = process_time()
    scan(text)
    return process_time() - start


@pytest.mark.parametrize("unit", RUNS)
def test_run_growth(unit):
    hider = ship_private.Hider(names=["zorbel.vim", "Nadia van Zorbel"])
    for size in (20000, 200000):
        small = elapsed(hider.hide, unit * (size // 2))
        large = elapsed(hider.hide, unit * size)
        assert large < 3.4 * small + 0.05


def test_double_slash():
    assert ship_private.Hider(names=[]).hide("see src//tmp/build") == "see src/[path]"


NOTES = [
    "a &amp; b &lt;c&gt; ",
    "&lt; &gt; ",
    "read src/home/index.tsx &amp; /tmp/build/docs now ",
    r"{\"path\":\"src\/lib\/app.py\"} ",
]


@pytest.mark.parametrize("unit", NOTES)
def test_note_growth(unit):
    hider = ship_private.Hider(names=["zorbel.vim"])
    small = elapsed(hider.hide, unit * 2048)
    large = elapsed(hider.hide, unit * 4096)
    assert large < 3.4 * small + 0.05


def test_repeated_offsets_and_budget():
    hider = ship_private.Hider(names=["zorbel.vim"])
    public = "see &lt;docs&gt; "
    value = public + "zorbel%2evim "
    assert hider.hide(value * 20) == (public + "*** ") * 20
    token = "%25" * (524288 // 3 + 1)
    assert hider.hide(public + token + " end") == public + token + " end"
    assert not ship_private.left("note", token.encode(), hider=hider)


VARIED = [
    r"{\"path\":\"src/a/b.py\",\"line\":%d,\"ok\":true}",
    r"{\"path\":\"src/a/b.py\",\"line\":%d,\"ok\":\"a\nb\"}",
    r"{\"path\":\"src\/a\/b.py\",\"line\":%d,\"ok\":\"a\nb\"}",
    "word%d &amp; word &lt;word&gt;",
    r"word%d\nword",
]
SPELLINGS = [
    r"%%41",
    r"\101",
    r"\0101",
    r"\x41",
    r"\u0041",
    r"\U00000041",
    "&#65;",
    "&#x41;",
    "&amp;",
]


def varied(kind):
    rng = random.Random(518014)
    lines = []
    size = 0
    while size < 2**20:
        template = kind or rng.choice(VARIED + SPELLINGS)
        if template in SPELLINGS:
            template = "word%d" + template + "word"
        line = template % len(lines) + "\n"
        lines.append(line)
        size += len(line)
    return "".join(lines)[: 2**20]


@pytest.mark.parametrize("kind", VARIED + SPELLINGS + [None])
@pytest.mark.parametrize("login", ["zorbel", "Quilla van Zorbel"])
def test_varied_growth(kind, login):
    text = varied(kind)
    last = 0
    for power in range(16, 21):
        hider = ship_private.Hider(names=[login])
        sample = text[: 2**power]
        assert hider.hide(sample) == sample
        assert not ship_private.left("note", sample.encode(), hider=hider)
        assert not last or hider.work <= last * 2.15
        last = hider.work


def test_hostile(capsys):
    rng = random.Random(518015)
    size = 2**20
    hider = ship_private.Hider(names=["zorbel.vim"])
    for value in (
        "%41" * (size // 3),
        "".join(rng.choices("%&#\\0123456789", k=size)),
        "%" + "25" * (size // 2),
    ):
        text = value + " zorbel.vim"
        hidden = hider.hide(text)
        assert "zorbel" not in hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)
        assert hider.hide(hidden) == hidden
    assert hidden == "[withheld]"
    assert "text line 1: escapes nested too deep" in capsys.readouterr().out


def test_shared_limit(monkeypatch, capsys):
    monkeypatch.setattr(ship_private, "WORK_LIMIT", 100)
    hider = ship_private.Hider(names=["zorbel.vim"])
    assert hider.hide("a" * 40) == "a" * 40
    assert hider.walk({"notes": "first\n" + "x" * 200 + "zorbel.vim"}) == {
        "notes": "[withheld]"
    }
    assert capsys.readouterr().out == "text.notes line 2: work limit reached\n"


def stress(kind):
    rng = random.Random(518016)
    size = 2**20
    if kind == "slashes":
        return "\\" * size
    if kind == "deep":
        return "%" + ("25" * (size // 2))[:-1]
    if kind in ("mix", "all"):
        forms = [s.replace("%%", "%") for s in SPELLINGS]
        if kind == "all":
            forms.extend([r"\n", r"\/", r"\1", r"\42", "&#65", "&#x41", "%C3%AB", "^["])
        return "".join(rng.choices(forms, k=size // 3))[:size]
    alphabet = "%&#\\0123456789"
    if kind == "single":
        return "".join(rng.choices(alphabet, k=size))
    if kind == "wide":
        return "\n".join(
            "".join(rng.choices(alphabet, k=80)) for _ in range(size // 81 + 1)
        )[:size]
    return "".join(
        rng.choices(alphabet + (";xu" if kind == "extended" else "") + "\n", k=size)
    )


HOSTILE = ["mix", "all", "single", "noise", "wide", "extended", "slashes", "deep"]


ORDINARY = VARIED + [r"word%d\\nword", VARIED[2].replace(r"\n", r"\\n")]


@pytest.mark.parametrize("kind", HOSTILE + ORDINARY)
def test_step_limit(kind):
    text = stress(kind) if kind in HOSTILE else varied(kind)
    last = 0
    for power in range(16, 21):
        value = text[: 2**power]
        hider = ship_private.Hider(names=["Quilla van Zorbel"])
        hidden = hider.hide(value)
        if kind in ORDINARY:
            assert hidden == value
        assert not ship_private.left("note", hidden.encode(), hider=hider)
        assert hider.work <= len(value) * ship_private.STEPS_PER_CHAR
        assert not last or hider.work <= last * 2.15
        last = hider.work


def test_memoized_readings_and_verification(monkeypatch):
    """Both cache hits must equal a complete uncached scan."""
    from ship_scan import chart_for

    rng = random.Random(518016)
    name = "quen.tavrik"
    alphabet = SPELLINGS + [
        r"\\",
        r"\n",
        "%25",
        "&#92;",
        "%31",
        r"\01",
        "&amp;",
        ";",
        "%",
        "1",
        "x",
        "u",
        " ",
    ]
    fast = ship_private.Hider(names=[name])
    full = ship_private.Hider(names=[name])
    for _ in range(500):
        unit = "".join(rng.choices(alphabet, k=rng.randrange(1, 12)))
        value = unit * 4 + r" quen.tavr\01%351k " + unit

        def build(cache, value=value):
            reasons = []

            def odd(i, reason):
                reasons.append((i, reason))
                return 0

            return chart_for(value, len_charge, odd, memoize=cache), reasons

        def len_charge(size):
            assert size >= 0

        assert build(True) == build(False)
        with fast.reserve_verification():
            hidden = fast.hide(value)
        with monkeypatch.context() as patch:
            patch.setattr(
                ship_private, "chart_for", lambda *args: chart_for(*args, memoize=False)
            )
            assert full.hide(value) == hidden
            for sample in (hidden, hidden + " " + name):
                data = sample.encode()
                assert ship_private.left("note", data, hider=fast) == ship_private.left(
                    "note", data, hider=full
                )


def test_one_chart_for_odd_lines(monkeypatch, capsys):
    from unittest.mock import Mock

    chart = Mock(wraps=ship_private.chart_for)
    monkeypatch.setattr(ship_private, "chart_for", chart)
    hider = ship_private.Hider(names=["quen.tavrik"])
    text = f"before\n&#{0x110000};\npublic\n%" + "25" * 50 + "\nafter"
    assert (
        hider.hide(text, field="notes")
        == "before\n[withheld]\npublic\n[withheld]\nafter"
    )
    assert chart.call_count == 1
    assert capsys.readouterr().out.splitlines() == [
        "notes line 2: invalid character reference",
        "notes line 4: escapes nested too deep",
    ]


def test_field_budget_includes_matcher_and_left(monkeypatch, capsys):
    monkeypatch.setattr(ship_private, "STEPS_PER_CHAR", 6)
    hider = ship_private.Hider(names=["quen.tavrik"])
    text = r"quen.tavr\01%351k"
    assert hider.hide(text) == "[withheld]"
    assert "work limit reached" in capsys.readouterr().out
    assert "work limit reached" in ship_private.left("note", text.encode(), hider=hider)
