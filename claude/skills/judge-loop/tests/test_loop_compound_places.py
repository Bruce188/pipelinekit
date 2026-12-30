"""One shared location must not mask a conflicting one."""

import pytest
from loop_fixtures import item, loop, result
from test_loop_counted_ids import checked, refuse, state


@pytest.mark.parametrize(
    "first,second",
    [
        ("plan.md:2 step 1", "plan.md:2 step 2"),
        ("a.md ## Usage", "b.md ## Usage"),
        ("step 1, criterion 1", "step 1, criterion 2"),
    ],
)
@pytest.mark.parametrize("refused", [False, True])
def test_reused_id_at_distinct_places(first, second, refused):
    st = state("general")
    raw = result(9, blocking=[item("B1", evidence=first)])
    loop.update_items(st, "general", checked(st, "general", raw), 1)
    entries = [item("B1", evidence=second)]
    if refused:
        refuse(st, "general", 2, entries)
        loop.hold_items(st, 2)
    else:
        raw = result(9, blocking=entries, read="part")
        loop.update_items(st, "general", checked(st, "general", raw), 2)
    assert {st["items"][k]["evidence"] for k in loop.serious_open(st)} == {
        first,
        second,
    }
