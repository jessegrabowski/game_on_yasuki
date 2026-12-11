from yasuki_core.search.vocabulary import clan_groups, rarity_names


def test_every_name_in_an_alias_group_maps_to_the_whole_group():
    groups = clan_groups(["Crane", "Naga", "All Clans"])

    assert groups["crane"] == ("crane",)
    assert groups["akasha"] == groups["naga"] == ("naga", "akasha")
    assert groups["all"] == ("all clans", "all")
    assert "mca" not in groups


def test_a_first_letter_names_a_rarity_only_when_no_other_rarity_shares_it():
    names = rarity_names(["Common", "Promo", "Premium"])

    assert names["c"] == names["common"] == "Common"
    assert names["premium"] == "Premium"
    assert "p" not in names
