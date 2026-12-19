import pytest

from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Segment
from yasuki_core import DATABASE_DIR, ruleset
from yasuki_core.engine.rules.duel.focusing import TWENTY_FESTIVALS_FOCUSING
from yasuki_core.formats import Format
from yasuki_core.install.format_metadata import FORMAT_METADATA
from yasuki_core.ruleset import (
    ONYX,
    Ruleset,
    SHATTERED_EMPIRE,
    THREE_DYNASTIES,
    normalize_clan,
)
from yasuki_core.yaml_io import read_yaml


def test_normalize_clan_folds_case_suffix_and_surrounding_whitespace():
    for variant in ("Crab", "crab", "Crab Clan", "  Crab Clan  ", "CRAB CLAN"):
        assert normalize_clan(variant) == "crab"


def test_alignment_resolves_variants_and_the_naga_akasha_alias():
    assert SHATTERED_EMPIRE.alignment("Crane Clan ") == "crane"
    assert SHATTERED_EMPIRE.alignment("Naga") == "akasha"
    assert SHATTERED_EMPIRE.alignment("Akasha") == "akasha"


def test_alignment_is_none_for_a_non_alignment_clan():
    assert SHATTERED_EMPIRE.alignment("Fox") is None
    assert SHATTERED_EMPIRE.alignment("Unaligned") is None


def test_every_clan_a_three_dynasties_card_prints_is_one_of_its_alignments():
    # The alignment slugs are typed by hand, so one the set file spells differently aligns nothing.
    cards = read_yaml(DATABASE_DIR / "sets" / "three_dynasties.yaml")["cards"]
    printed = {clan for card in cards for clan in card.get("clans", ())} - {"Unaligned"}

    assert {THREE_DYNASTIES.alignment(clan) for clan in printed} == THREE_DYNASTIES.clan_alignments


def test_three_dynasties_alone_deals_bamboo_harvesters():
    assert [arc.name for arc in ruleset.RULESETS if arc.deals_bamboo_harvesters] == [
        THREE_DYNASTIES.name
    ]


@pytest.mark.parametrize("arc", [SHATTERED_EMPIRE, THREE_DYNASTIES], ids=lambda arc: arc.name)
def test_an_arc_names_every_segment_it_walks(arc):
    # The sequence and the names are separate fields on one arc, so they can disagree. An arc that
    # walks a segment it cannot name reaches the prompt box and raises there instead.
    assert set(arc.attack_segments) == set(arc.segment_names)
    assert all(arc.segment_name(segment) for segment in arc.attack_segments)
    assert set(arc.battle_segments) == set(arc.battle_segment_names)
    assert all(arc.battle_segment_name(segment) for segment in arc.battle_segments)


def test_shattered_empire_walks_the_crs_whole_battle_sequence():
    # The CR's Battle Sequence has four entries and only the first two are Action Rounds, so the
    # sequence cannot be read off what opens a round.
    assert SHATTERED_EMPIRE.battle_segments == (
        BattleSegment.ENGAGE,
        BattleSegment.COMBAT,
        BattleSegment.RESOLUTION,
        BattleSegment.AFTER_RESOLUTION,
    )


def test_shattered_empire_focuses_by_the_crs_own_procedure():
    assert SHATTERED_EMPIRE.focus_procedure is TWENTY_FESTIVALS_FOCUSING
    assert ONYX.focus_procedure is TWENTY_FESTIVALS_FOCUSING
    assert SHATTERED_EMPIRE.focus_procedure.focus_limit == 4


def test_an_arc_names_its_own_battle_segments():
    arc = Ruleset(
        name="probe",
        card_format=Format.LEGACY,
        clan_alignments=frozenset(),
        battle_segments=(BattleSegment.COMBAT,),
        battle_segment_names={BattleSegment.COMBAT: "Melee"},
    )

    assert arc.battle_segment_name(BattleSegment.COMBAT) == "Melee"
    with pytest.raises(KeyError):
        arc.battle_segment_name(BattleSegment.ENGAGE)


def test_an_arc_walks_its_own_sequence_rather_than_the_enums_order():
    arc = Ruleset(
        name="probe",
        card_format=Format.LEGACY,
        clan_alignments=frozenset(),
        attack_segments=(Segment.DECLARATION, Segment.FIGHT),
        segment_names={Segment.DECLARATION: "Declaration", Segment.FIGHT: "Battles"},
    )

    assert arc.attack_segments == (Segment.DECLARATION, Segment.FIGHT)
    assert arc.segment_name(Segment.FIGHT) == "Battles"
    with pytest.raises(KeyError):
        arc.segment_name(Segment.MANEUVERS)


def test_every_ruleset_governs_arcs_the_set_info_names():
    # A registration under a ruleset is placed by the ruleset's arcs, so an arc name the set
    # metadata does not spell would place nothing.
    named = {arc["name"] for arc in read_yaml(DATABASE_DIR / "set_info.yaml")["arcs"]}
    defined = [held for held in vars(ruleset).values() if isinstance(held, Ruleset)]

    assert {arc for held in defined for arc in held.arcs} <= named


def test_every_ruleset_reads_cards_as_a_format_of_one_of_its_arcs():
    defined = [held for held in vars(ruleset).values() if isinstance(held, Ruleset)]

    for arc in defined:
        assert FORMAT_METADATA[arc.card_format].arc in arc.arcs


def test_every_ruleset_is_found_by_its_name():
    defined = [held for held in vars(ruleset).values() if isinstance(held, Ruleset)]

    assert [ruleset.named(arc.name) for arc in defined] == defined
