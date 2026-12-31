"""Private names and home folders in exported records."""

import pytest
from ship_private import Hider


@pytest.mark.parametrize("dot", ["&#46;", "&#x2e;", r"\u002e"])
@pytest.mark.parametrize("split", ["\n", " |\n| "])
@pytest.mark.parametrize("first", [True, False])
def test_encoded_split_name(dot, split, first):
    words = ["Lum.ra", "Fend.rix"]
    hider = Hider(names=[" ".join(words)])
    index = 0 if first else 1
    words[index] = words[index].replace(".", dot)
    sent = hider.hide(split.join(words))
    assert "Lum" not in sent and "Fend" not in sent


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
@pytest.mark.parametrize("gap", ["|", "+", ""])
def test_neighbouring_homes(root, gap):
    text = root + "Mivra" + gap + root + "Nolvik"
    assert Hider(names=[]).hide(text) == "~" + gap + "~"


@pytest.mark.parametrize("gap", [" ", " and "])
def test_windows_homes_in_prose(gap):
    text = r"C:\Users\Mivra" + gap + r"C:\Users\Nolvik"
    assert Hider(names=[]).hide(text) == "~" + gap + "~"


def test_neighbouring_file_homes():
    text = "src/a+file:///Users/Mivra+file:///Users/Nolvik/x"
    assert Hider(names=[]).hide(text) == "src/a+~+~/x"


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
@pytest.mark.parametrize("prefix", ["https://x.example/home/page|", "src/a+"])
@pytest.mark.parametrize("end", ["", "\nnext", "\r\nnext"])
def test_home_at_end(root, prefix, end):
    text = prefix + root + "Nolvik" + end
    assert Hider(names=[]).hide(text) == prefix + "~" + end


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
@pytest.mark.parametrize("prefix", ["https://x.example/home/page|", "src/a+"])
def test_file_home_at_line_break(root, prefix):
    hider = Hider(names=["Luma Fendrix"])
    text = prefix + "file://" + root
    assert hider.hide(text + "Nolvik\nnext") == prefix + "~\nnext"
    assert hider.hide(text + "Luma\n> Fendrix on") == prefix + "~ on"


@pytest.mark.parametrize("root", ["/Users/", "/home/"])
def test_file_home_followed_immediately_by_home(root):
    text = "src/a+file://" + root + "Mivra" + root + "Nolvik"
    assert Hider(names=[]).hide(text) == "src/a+~~"


@pytest.mark.parametrize(
    "tail", [" and https://x.example/a", " and code()", " and src/a"]
)
def test_windows_home_before_prose(tail):
    text = r"src/a+file://C:\Users\Mivra" + tail
    assert Hider(names=[]).hide(text) == "src/a+~" + tail


@pytest.mark.parametrize("split", ["|\n| ", "| \r\n| "])
def test_file_home_at_table_break(split):
    hider = Hider(names=["Luma Fendrix"])
    text = "src/a+file:///Users/Luma" + split + "Fendrix on"
    assert hider.hide(text) == "src/a+~ on"


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
def test_conjunction_inside_home(root):
    suffix = root[-1] + "notes"
    assert Hider(names=[]).hide(root + "Mivra and Sons" + suffix) == "~" + suffix


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
@pytest.mark.parametrize(
    "tail",
    [
        "+code()",
        "+code(a/b)",
        "+src/a",
        "+https://x.example/a",
        " is valid",
        " or src/a",
    ],
)
def test_text_after_added_home(root, tail):
    text = "src/a+file://" + root + "Mivra" + tail
    assert Hider(names=[]).hide(text) == "src/a+~" + tail


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
def test_lowercase_conjunction_inside_home(root):
    suffix = root[-1] + "notes"
    assert Hider(names=[]).hide(root + "mivra and sons" + suffix) == "~" + suffix


@pytest.mark.parametrize("tail", [" and code()", " and https://x.example/a"])
def test_standalone_windows_home_before_prose(tail):
    assert Hider(names=[]).hide(r"C:\Users\Mivra" + tail) == "~" + tail


@pytest.mark.parametrize("root", ["/Users/", "/home/"])
def test_windows_home_before_masked_file_url(root):
    text = r"C:\Users\Mivra+file://" + root + "Nolvik/x"
    assert Hider(names=[]).hide(text) == "~+~/x"
