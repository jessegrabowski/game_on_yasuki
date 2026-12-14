import datetime
from collections import Counter

from yasuki_core.install.card_index import DEFAULT_CARDS_PATH, iter_set_entries
from yasuki_core.install.card_state import NEWEST_PRINTING
from yasuki_core.install.format_metadata import (
    FORMAT_METADATA,
    FormatMetadata,
    arc_closes,
    search_names,
)


def test_search_names_are_lowercased_and_listed_once():
    meta = FormatMetadata(
        arc="Onyx Edition",
        block="onyx",
        printing_rule=NEWEST_PRINTING,
        aliases=("War of the Seals", "Onyx"),
    )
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


def test_a_rule_counts_only_printings_legal_in_formats_that_exist():
    named = {fmt for meta in FORMAT_METADATA.values() for fmt in meta.printing_rule.legal_in}

    assert named <= FORMAT_METADATA.keys()


def test_a_rule_counts_only_a_publisher_some_printing_names():
    named = {meta.printing_rule.publisher for meta in FORMAT_METADATA.values()} - {None}
    printed = {entry.publisher for entry in iter_set_entries(DEFAULT_CARDS_PATH)}

    assert named <= printed


def test_a_format_outside_the_storyline_follows_the_newest_printing():
    outside = [meta for meta in FORMAT_METADATA.values() if meta.arc is None]

    assert {meta.printing_rule for meta in outside} == {NEWEST_PRINTING}


def test_formats_sharing_an_arc_follow_the_same_printing_rule():
    # The registration audit asks for an arc's rule, which exists only while its formats agree.
    rules: dict[str, set] = {}
    for meta in FORMAT_METADATA.values():
        if meta.arc is not None:
            rules.setdefault(meta.arc, set()).add(meta.printing_rule)

    assert {arc for arc, declared in rules.items() if len(declared) > 1} == set()


def test_an_arc_closes_the_day_the_next_arc_opens():
    opened = {
        "Shattered Empire": datetime.date(2024, 3, 1),
        "Onyx Edition": datetime.date(2023, 1, 1),
        "Three Dynasties": datetime.date(2026, 10, 18),
        "Tokens": datetime.date(2025, 1, 1),
    }

    assert arc_closes(opened) == {
        "Onyx Edition": datetime.date(2024, 3, 1),
        "Shattered Empire": datetime.date(2026, 10, 18),
        "Three Dynasties": None,
    }
