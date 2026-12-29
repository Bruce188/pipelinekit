"""Block boundaries for coverage declarations."""

import pytest
import ship_checks

LABEL = "Covers: alpha"


def check(body, accepted, reason=""):
    errors = []
    names = list(ship_checks.covered_names(body, [], errors))
    assert bool(names) == accepted, (body, names, errors)
    if not accepted:
        number = body[: body.index(LABEL)].count("\n") + 1
        assert len(errors) == 1 and f"line {number} (" in errors[0], body
        assert reason in errors[0], errors


@pytest.mark.parametrize("span", ["`<!--`", "```x```"])
def test_inline(span):
    check(f"See {span} here.\n\n{LABEL}", True)
    check(f"{span} here.\n\n{LABEL}", True)


def test_list_fence():
    check(f"- ```sh\n  code\n```\n\n{LABEL}", False, "code fence")


def test_uncertain_list_indent():
    check(f"- ```\ncode\n\n  {LABEL}", False, "ambiguous indentation")
