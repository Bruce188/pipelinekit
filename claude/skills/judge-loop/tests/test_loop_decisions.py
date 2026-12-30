"""Decisions about serious findings in new loops."""

from loop_fixtures import item, result


def test_a_serious_later_item_is_refused_even_before_the_list_closes(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    answer = result(10, later=[item("S1", about="security")])
    saved = sb.save("general", answer)
    assert saved.code == 3 and "later[1]" in saved.out, saved


def test_an_ordinary_later_item_survives_the_first_round(sb):
    sb.start_build()
    assert sb.judge({"general": result(10, later=["N1"])}).code == 0
    assert sb.state()["later"][0]["id"] == "N1"
