"""Preserve the findings of incomplete judge answers."""

from loop_fixtures import item, loop, result


def test_cut_answer_keeps_the_blocking_list_even_with_wrong_labels(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    data = result(9, blocking=[item("B1", label="should"), item("B2", label="nit")])
    cut = data[: data.index(b', "improvements"')]
    assert sb.save("general", cut).code == 3
    assert sb.save("general", 10).code == 0
    sb.run("round")
    assert set(loop.serious_open(sb.state())) == {"general:B1", "general:B2"}
