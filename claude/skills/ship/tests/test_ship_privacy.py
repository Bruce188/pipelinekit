"""Export privacy checks with synthetic machine identifiers."""

import random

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
    assert ship_private.Hider(names=[]).hide(text) == "prefix *** suffix"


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
