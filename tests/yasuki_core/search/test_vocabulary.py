from yasuki_core.search.vocabulary import clan_groups


def test_every_name_in_an_alias_group_maps_to_the_whole_group():
    groups = clan_groups(["Crane", "Naga", "All Clans"])

    assert groups["crane"] == ("crane",)
    assert groups["akasha"] == groups["naga"] == ("naga", "akasha")
    assert groups["all"] == ("all clans", "all")
    assert "mca" not in groups
