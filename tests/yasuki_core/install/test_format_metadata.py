from collections import Counter

from yasuki_core.install.format_metadata import FORMAT_METADATA, FormatMetadata, search_names


def test_search_names_are_lowercased_and_listed_once():
    meta = FormatMetadata("Onyx Edition", "onyx", ("War of the Seals", "Onyx"))
    assert search_names("War of the Seals (Onyx Edition)", meta) == [
        "war of the seals (onyx edition)",
        "onyx",
        "war of the seals",
    ]


def test_a_full_name_or_block_names_exactly_one_format():
    own_names = Counter(
        name for full, meta in FORMAT_METADATA.items() for name in {full.lower(), meta.block}
    )
    aliases = {alias.lower() for meta in FORMAT_METADATA.values() for alias in meta.aliases}
    assert [name for name, count in own_names.items() if count > 1] == []
    assert aliases.isdisjoint(own_names)
