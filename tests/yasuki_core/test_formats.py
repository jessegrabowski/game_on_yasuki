from yasuki_core.formats import Format
from yasuki_core.install.card_index import DEFAULT_CARDS_PATH, iter_set_entries


def test_the_formats_are_the_ones_the_printings_are_legal_in():
    listed = {name for entry in iter_set_entries(DEFAULT_CARDS_PATH) for name in entry.legality}

    assert listed == set(Format)
