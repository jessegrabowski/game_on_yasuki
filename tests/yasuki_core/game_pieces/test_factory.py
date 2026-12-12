import pytest

from yasuki_core.database import get_card_by_id, get_creates_for_cards
from yasuki_core.decklist import parse_deck_yaml

from yasuki_core.paths import DYNASTY_BACK, FATE_BACK
from yasuki_core.game_pieces.factory import (
    _build_print,
    _select_print,
    resolve_decklist,
    build_token_templates,
    build_print,
    side_of_record,
)
from yasuki_core.engine.players import PlayerId
from yasuki_core.game_pieces.constants import Element, Side, AttachmentType
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AncestorPrint,
    AttachmentPrint,
    FatePrint,
    HoldingPrint,
    PersonalityPrint,
    RulebookPrint,
    SenseiPrint,
    StrongholdPrint,
    WindPrint,
)

# Records shaped like database.get_cards_by_names output: a card row plus an ordered `prints` list.
RECORDS = [
    {
        "card_id": "kuni_yori",
        "name": "Kuni Yori",
        "extended_title": "Kuni Yori",
        "types": ["Personality"],
        "decks": ["Dynasty"],
        "clans": ["Crab"],
        "keywords": ["Shadowlands", "Berserker"],
        "text": "Tainted.",
        "is_unique": True,
        "force": 4,
        "chi": 3,
        "personal_honor": 1,
        "honor_requirement": 2,
        "gold_cost": 8,
        "prints": [
            {"print_id": 1, "set_name": "Imperial Edition", "image_path": "sets/ie/kuni_yori.png"},
            {"print_id": 2, "set_name": "Pearl Edition", "image_path": "sets/pe/kuni_yori.png"},
        ],
    },
    {
        "card_id": "ambush",
        "name": "Ambush",
        "extended_title": "Ambush",
        "types": ["Strategy"],
        "decks": ["Fate"],
        "prints": [
            {"print_id": 10, "set_name": "Lotus Edition", "image_path": "sets/le/ambush.png"}
        ],
    },
    {
        "card_id": "kyuden_hida",
        "name": "Kyuden Hida",
        "extended_title": "Kyuden Hida",
        "types": ["Stronghold"],
        "decks": ["Pre-Game"],
        "starting_honor": 10,
        "gold_production": 8,
        "province_strength": 5,
        "prints": [
            {"print_id": 20, "set_name": "Imperial Edition", "image_path": "sets/ie/kh.png"}
        ],
    },
    {
        "card_id": "hida_sensei",
        "name": "Hida Sensei",
        "extended_title": "Hida Sensei",
        "types": ["Sensei"],
        "decks": ["Pre-Game"],
        "starting_honor": 5,
        "gold_production": -1,
        "province_strength": 1,
        "prints": [
            {"print_id": 30, "set_name": "Hidden Emperor", "image_path": "sets/he/sensei.png"}
        ],
    },
    {
        "card_id": "egg_of_pan_ku",
        "name": "The Egg of P'an Ku",
        "extended_title": "The Egg of P'an Ku",
        "types": ["Item"],
        "decks": ["Fate"],
        "focus": 2,
        "gold_cost": 7,
        "prints": [{"print_id": 60, "set_name": "Gold Edition", "image_path": "sets/ge/egg.png"}],
    },
    {
        "card_id": "ashigaru_spearmen",
        "name": "Ashigaru Spearmen",
        "extended_title": "Ashigaru Spearmen",
        "types": ["Follower"],
        "decks": ["Fate"],
        "focus": 1,
        "gold_cost": 2,
        "force": 1,
        "chi": 0,
        "prints": [{"print_id": 70, "set_name": "Gold Edition", "image_path": "sets/ge/spear.png"}],
    },
    {
        "card_id": "ancestral_blade",
        "name": "Ancestral Blade",
        "extended_title": "Ancestral Blade",
        "types": ["Ancestor"],
        "decks": ["Fate"],
        "prints": [{"print_id": 50, "set_name": "Gold Edition", "image_path": "sets/ge/blade.png"}],
    },
    {
        "card_id": "the_wind_of_honor",
        "name": "The Wind of Honor",
        "extended_title": "The Wind of Honor",
        "types": ["Wind"],
        "decks": ["Pre-Game"],
        "prints": [
            {"print_id": 40, "set_name": "Hidden Emperor", "image_path": "sets/he/wind.png"}
        ],
    },
]

# A double-faced (flip) stronghold: the front links its back, which is a separate non-returned row.
FLIP_FRONT = {
    "card_id": "kyuden_kuni",
    "name": "Kyuden Kuni",
    "extended_title": "Kyuden Kuni",
    "types": ["Stronghold"],
    "decks": ["Pre-Game"],
    "starting_honor": 12,
    "back_card_id": "kyuden_kuni__back",
    "prints": [{"print_id": 70, "set_name": "Gates of Chaos", "image_path": "sets/goc/kk_a.png"}],
}
FLIP_BACK = {
    "card_id": "kyuden_kuni__back",
    "name": "Kyuden Kuni, Defiled",
    "extended_title": "Kyuden Kuni, Defiled",
    "types": ["Stronghold"],
    "decks": ["Pre-Game"],
    "starting_honor": 8,
    "prints": [{"print_id": 71, "set_name": "Gates of Chaos", "image_path": "sets/goc/kk_b.png"}],
}

DECK = """\
name: Crab
Pre-Game:
  - Kyuden Hida [Imperial Edition]
  - Hida Sensei
  - The Wind of Honor
Dynasty:
  - 2x Kuni Yori [Pearl Edition]
Fate:
  - Ambush
"""


def _resolve(yaml=DECK, owner=PlayerId.P1):
    return resolve_decklist(parse_deck_yaml(yaml), RECORDS, owner)


def test_each_section_resolves_to_the_right_subclass():
    r = _resolve()
    assert [type(c.printed) for c in r.pre_game] == [StrongholdPrint, SenseiPrint, WindPrint]
    assert all(isinstance(c.printed, PersonalityPrint) for c in r.dynasty)
    assert all(isinstance(c.printed, ActionPrint) for c in r.fate)


def test_a_pre_game_holding_resolves_to_a_dynasty_holding():
    record = {
        "card_id": "bamboo_harvesters",
        "name": "Bamboo Harvesters",
        "types": ["Holding"],
        "decks": ["Pre-Game"],
        "gold_production": 2,
        "prints": [{"print_id": 30, "set_name": "Three Dynasties", "image_path": "sets/3d/b.png"}],
    }
    harvesters = resolve_decklist(
        parse_deck_yaml("name: T\nPre-Game:\n  - Bamboo Harvesters"), [record], PlayerId.P1
    ).pre_game[0]

    assert isinstance(harvesters.printed, HoldingPrint)
    assert (harvesters.side, harvesters.gold_production) == (Side.DYNASTY, 2)


def test_ancestor_in_the_fate_section_resolves_to_a_fate_ancestor():
    r = resolve_decklist(
        parse_deck_yaml("name: T\nFate:\n  - Ancestral Blade"), RECORDS, PlayerId.P1
    )
    assert isinstance(r.fate[0].printed, AncestorPrint)
    assert r.fate[0].side is Side.FATE


def test_card_sides_follow_their_section():
    r = _resolve()
    assert r.dynasty[0].side is Side.DYNASTY
    assert r.fate[0].side is Side.FATE
    assert r.pre_game[0].side is Side.STRONGHOLD


@pytest.mark.parametrize(
    "record, side",
    [
        ({"types": ["Holding"]}, Side.DYNASTY),
        ({"types": ["Strategy"]}, Side.FATE),
        ({"types": ["Personality", "Strategy"]}, Side.DYNASTY),
        ({"types": []}, Side.FATE),
        ({}, Side.FATE),
    ],
)
def test_a_record_side_follows_its_first_type(record, side):
    assert side_of_record(record) is side


def test_stronghold_and_sensei_carry_starting_honor_but_wind_does_not():
    stronghold, sensei, wind = _resolve().pre_game
    assert stronghold.starting_honor == 10
    assert sensei.starting_honor == 5
    assert not hasattr(wind, "starting_honor")


def test_personality_carries_its_combat_and_honor_stats():
    personality = _resolve().dynasty[0]
    assert (personality.force, personality.chi) == (4, 3)
    assert personality.personal_honor == 1
    assert personality.honor_requirement == 2
    assert personality.gold_cost == 8


def test_stronghold_carries_gold_production_and_province_strength():
    stronghold = _resolve().pre_game[0]
    assert stronghold.gold_production == 8
    assert stronghold.province_strength == 5


def test_sensei_carries_its_stat_modifiers():
    sensei = _resolve().pre_game[1]
    assert sensei.gold_production == -1
    assert sensei.province_strength == 1


def test_resolved_cards_carry_their_printed_id():
    resolved = _resolve()
    assert [c.printed_id for c in resolved.pre_game] == [
        "kyuden_hida",
        "hida_sensei",
        "the_wind_of_honor",
    ]
    assert resolved.dynasty[0].printed_id == "kuni_yori"
    assert resolved.fate[0].printed_id == "ambush"


def test_base_identity_and_unique_flag_are_carried():
    personality = _resolve().dynasty[0]
    assert personality.clan == "Crab"
    assert personality.keywords == ("Shadowlands", "Berserker")
    assert personality.text == "Tainted."
    assert personality.is_unique is True


def test_an_attachment_carries_the_force_and_chi_it_prints():
    """A Follower's Force is the stat it exists to lend its Personality, so dropping it at build
    time leaves the card in play with nothing to contribute."""
    r = resolve_decklist(
        parse_deck_yaml("name: T\nFate:\n  - Ashigaru Spearmen"), RECORDS, PlayerId.P1
    )
    assert (r.fate[0].force, r.fate[0].chi) == (1, 0)


ATTACHMENT_RECORDS = [
    # An Item's two numbers are signed text the pipeline could not store as integers.
    {
        "card_id": "signed_item",
        "name": "Signed Item",
        "extended_title": "Signed Item",
        "types": ["Item"],
        "decks": ["Fate"],
        "extra": {"force_raw": "+1", "chi_raw": "+2"},
        "prints": [{"print_id": 1, "set_name": "Gold Edition", "image_path": "sets/ge/i.png"}],
    },
    # A Follower whose Chi penalty is a plain YAML integer, so nothing about the stored value says
    # it is a modifier. Shadowlands Ambassador is printed exactly this way.
    {
        "card_id": "penalty_follower",
        "name": "Penalty Follower",
        "extended_title": "Penalty Follower",
        "types": ["Follower"],
        "decks": ["Fate"],
        "force": 2,
        "chi": -1,
        "prints": [{"print_id": 2, "set_name": "Gold Edition", "image_path": "sets/ge/f.png"}],
    },
    # A Follower whose Force the card computes, kept as text with the star intact.
    {
        "card_id": "variable_follower",
        "name": "Variable Follower",
        "extended_title": "Variable Follower",
        "types": ["Follower"],
        "decks": ["Fate"],
        "chi": 0,
        "extra": {"force_raw": "2*"},
        "prints": [{"print_id": 3, "set_name": "Gold Edition", "image_path": "sets/ge/v.png"}],
    },
]


def test_the_card_type_decides_which_printed_stats_are_modifiers():
    """An Item has no Force or Chi of its own, so both of its numbers modify the Personality. A
    Follower's Force is its own and only its Chi modifies. Card type decides, not the sign of the
    printed value: a negative Chi is a plain integer in the YAML, so a sign-based rule reads it as a
    stat the Follower has and never moves the Personality's Chi at all."""
    item, follower = resolve_decklist(
        parse_deck_yaml("name: T\nFate:\n  - Signed Item\n  - Penalty Follower"),
        ATTACHMENT_RECORDS,
        PlayerId.P1,
    ).fate

    assert (item.force, item.chi) == (0, 0)
    assert (item.force_modifier, item.chi_modifier) == (1, 2)
    assert (follower.force, follower.chi) == (2, 0)
    assert (follower.force_modifier, follower.chi_modifier) == (0, -1)


def test_a_variable_printed_stat_reads_its_floor():
    """A Force of "2*" is a value the card computes. The pipeline cannot store that as an integer so
    it survives as text. The number in front of the star is taken and the variability is not
    modeled."""
    r = resolve_decklist(
        parse_deck_yaml("name: T\nFate:\n  - Variable Follower"),
        ATTACHMENT_RECORDS,
        PlayerId.P1,
    )

    assert (r.fate[0].force, r.fate[0].force_modifier) == (2, 0)


def test_attachment_type_is_derived_from_the_card_type():
    r = resolve_decklist(
        parse_deck_yaml("name: T\nFate:\n  - The Egg of P'an Ku"), RECORDS, PlayerId.P1
    )
    assert r.fate[0].attachment_type is AttachmentType.ITEM


def test_count_expands_to_distinct_instances():
    dynasty = _resolve().dynasty
    assert len(dynasty) == 2
    assert dynasty[0].id != dynasty[1].id
    assert all(c.owner is PlayerId.P1 for c in dynasty)


def test_set_name_selects_the_matching_print():
    # The Pearl Edition entry, not the first (Imperial) print.
    assert _resolve().dynasty[0].image_front.as_posix() == "sets/pe/kuni_yori.png"


def test_entry_without_a_set_uses_the_first_print():
    r = resolve_decklist(parse_deck_yaml("name: T\nDynasty:\n  - Kuni Yori"), RECORDS, PlayerId.P1)
    assert r.dynasty[0].image_front.as_posix() == "sets/ie/kuni_yori.png"


@pytest.mark.db
def test_get_creates_for_cards_resolves_a_creator_to_full_token_records():
    # The Great Death creates exactly Bird of Prey (the single token matching its printed traits).
    creates, tokens = get_creates_for_cards(["the_great_death"])
    assert "bird_of_prey" in creates.get("the_great_death", [])
    record = tokens["bird_of_prey"]
    # The token record carries the get_card_by_id shape the factory builds a live token from.
    assert record["card_id"] == "bird_of_prey"
    assert "image_path" in record and record.get("types")
    assert build_print(record).side is not None


@pytest.mark.db
def test_get_creates_for_cards_offers_only_spawnable_cards():
    # Courts of Otosan Uchi creates a real courtier (a spawnable card) and grants a Wealth counter.
    # Only the card is offered: counter grants live in card_grants_counter, not card_creates.
    creates, tokens = get_creates_for_cards(["courts_of_otosan_uchi"])
    made = creates.get("courts_of_otosan_uchi", [])
    assert "courtier_of_otosan_uchi" in made
    assert "courtier_of_otosan_uchi" in tokens  # its record is still fetched for spawning
    assert "token_wealth" not in made
    assert "token_wealth" not in tokens

    # A creator whose only output is a counter grant offers nothing to spawn.
    marker_only, marker_tokens = get_creates_for_cards(["a_champion_in_court"])
    assert marker_only.get("a_champion_in_court", []) == []
    assert marker_tokens == {}


@pytest.mark.db
def test_a_card_record_carries_the_counters_it_grants():
    record = get_card_by_id("courts_of_otosan_uchi")
    assert "wealth" in record["grants"]
    assert "wealth" in build_print(record).grants


@pytest.mark.db
def test_art_swap_carries_the_donor_print_and_both_frames():
    # Building the swap classifies both prints' eras, which reads set release dates from the
    # database.
    yaml = "name: T\nDynasty:\n  - Kuni Yori [Pearl Edition] {art: Ambush [Lotus Edition]}"
    card = resolve_decklist(parse_deck_yaml(yaml), RECORDS, PlayerId.P1).dynasty[0]
    # The recipient still renders its own printing; the swap rides alongside for the browser canvas.
    assert card.image_front.as_posix() == "sets/pe/kuni_yori.png"
    swap = card.art_swap
    assert swap["donor_img"] == "sets/le/ambush.png"
    assert swap["layout"] == "Personality"
    assert swap["donor_layout"] == "Strategy"
    assert swap["keywords"] == ["Shadowlands", "Berserker"]
    assert swap["era"] and swap["donor_era"]


def test_entry_without_art_has_no_art_swap():
    assert _resolve().dynasty[0].art_swap is None


def test_art_swap_is_dropped_when_the_donor_card_is_unknown():
    yaml = "name: T\nDynasty:\n  - Kuni Yori {art: Phantom Card}"
    card = resolve_decklist(parse_deck_yaml(yaml), RECORDS, PlayerId.P1).dynasty[0]
    assert card.art_swap is None


def test_art_swap_is_dropped_when_the_donor_print_has_no_image():
    records = [
        {
            "card_id": "recipient",
            "name": "Recipient",
            "extended_title": "Recipient",
            "types": ["Strategy"],
            "decks": ["Fate"],
            "prints": [{"print_id": 1, "set_name": "S", "image_path": "sets/r.png"}],
        },
        {
            "card_id": "donor",
            "name": "Donor",
            "extended_title": "Donor",
            "types": ["Strategy"],
            "decks": ["Fate"],
            "prints": [{"print_id": 2, "set_name": "S", "image_path": None}],
        },
    ]
    card = resolve_decklist(
        parse_deck_yaml("name: T\nFate:\n  - Recipient {art: Donor}"), records, PlayerId.P1
    ).fate[0]
    assert card.art_swap is None


def test_a_print_without_art_yields_no_front_image():
    record = {
        "card_id": "no_art",
        "name": "No Art",
        "extended_title": "No Art",
        "types": ["Strategy"],
        "decks": ["Fate"],
        "prints": [{"print_id": 1, "set_name": "S", "image_path": None}],
    }
    r = resolve_decklist(parse_deck_yaml("name: T\nFate:\n  - No Art"), [record], PlayerId.P1)
    assert r.fate[0].image_front is None


def test_a_print_carries_the_record_grants():
    record = {"card_id": "market", "name": "Market", "types": ["Holding"], "grants": ["wealth"]}
    assert build_print(record).grants == ("wealth",)
    assert build_print({**record, "grants": None}).grants == ()


def test_unknown_name_is_reported_and_not_built():
    r = resolve_decklist(parse_deck_yaml("name: T\nFate:\n  - Ghost Card"), RECORDS, PlayerId.P1)
    assert r.unresolved == ["Ghost Card"]
    assert r.fate == []


def test_double_faced_card_carries_its_back_print_when_the_record_is_present():
    deck = parse_deck_yaml("name: T\nPre-Game:\n  - Kyuden Kuni")
    sh = resolve_decklist(deck, [FLIP_FRONT], PlayerId.P1, backs=[FLIP_BACK]).pre_game[0]
    assert sh.back_card_id == "kyuden_kuni__back"
    assert isinstance(sh.back_printed, StrongholdPrint)
    # Each face is its own print, so it carries its own printed_id, and the back dispatches to its
    # own effect handler, not the front's.
    assert sh.printed_id == "kyuden_kuni"
    assert sh.back_printed.printed_id == "kyuden_kuni__back"
    assert sh.back_printed.starting_honor == 8
    assert sh.back_printed.image_front.as_posix() == "sets/goc/kk_b.png"


def test_a_back_record_never_resolves_a_decklist_entry():
    """A back shares its front's title, so an entry naming it must resolve to the front, and a
    back with no front in the records resolves nothing."""
    same_title = {**FLIP_BACK, "name": "Kyuden Kuni", "extended_title": "Kyuden Kuni"}
    deck = parse_deck_yaml("name: T\nPre-Game:\n  - Kyuden Kuni")

    with_front = resolve_decklist(deck, [FLIP_FRONT], PlayerId.P1, backs=[same_title])
    without = resolve_decklist(deck, [], PlayerId.P1, backs=[same_title])

    assert with_front.pre_game[0].printed_id == "kyuden_kuni"
    assert with_front.pre_game[0].back_printed.printed_id == "kyuden_kuni__back"
    assert without.pre_game == [] and without.unresolved == ["Kyuden Kuni"]


def test_two_copies_of_a_flip_card_share_both_prints():
    """Both faces are entry-level, so the copies share them. A face is a print, not a second card,
    so there is no per-copy back to keep apart."""
    deck = parse_deck_yaml("name: T\nPre-Game:\n  - 2x Kyuden Kuni")
    first, second = resolve_decklist(deck, [FLIP_FRONT, FLIP_BACK], PlayerId.P1).pre_game

    assert first is not second
    assert first.printed is second.printed
    assert first.back_printed is second.back_printed


@pytest.mark.db
def test_borrowed_art_dresses_the_front_alone():
    """A synthesised back is derived from the front before borrowed art is applied, so flipping a
    card with swapped art shows its own back rather than the donor payload."""
    front = {
        **FLIP_FRONT,
        "prints": [
            {
                "print_id": 70,
                "set_name": "Gates of Chaos",
                "image_path": "sets/goc/kk_a.png",
                "back_image_path": "sets/goc/kk_b.png",
            }
        ],
    }
    deck = parse_deck_yaml("name: T\nPre-Game:\n  - Kyuden Kuni {art: Ambush [Lotus Edition]}")
    sh = resolve_decklist(deck, [front, *RECORDS], PlayerId.P1).pre_game[0]

    assert sh.art_swap is not None
    assert sh.back_printed.art_swap is None


def test_double_faced_card_keeps_only_the_link_when_back_record_is_absent():
    deck = parse_deck_yaml("name: T\nPre-Game:\n  - Kyuden Kuni")
    sh = resolve_decklist(deck, [FLIP_FRONT], PlayerId.P1).pre_game[0]
    assert sh.back_card_id == "kyuden_kuni__back"
    assert sh.back_printed is None


def test_double_faced_card_synthesises_its_back_from_the_front_print_back_art():
    front = {
        **FLIP_FRONT,
        "prints": [
            {
                "print_id": 70,
                "set_name": "Gates of Chaos",
                "image_path": "sets/goc/kk_a.png",
                "back_image_path": "sets/goc/kk_b.png",
            }
        ],
    }
    deck = parse_deck_yaml("name: T\nPre-Game:\n  - Kyuden Kuni")
    sh = resolve_decklist(deck, [front], PlayerId.P1).pre_game[0]
    assert sh.back_printed is not None
    assert sh.back_printed.image_front.as_posix() == "sets/goc/kk_b.png"
    assert sh.back_printed.back_card_id is None  # the back face links no further face
    sh.flip_face()
    assert sh.active_face.image_front.as_posix() == "sets/goc/kk_b.png"


def test_two_seats_get_disjoint_card_ids():
    p1 = _resolve(owner=PlayerId.P1)
    p2 = _resolve(owner=PlayerId.P2)
    p1_ids = {c.id for c in p1.pre_game + p1.dynasty + p1.fate}
    p2_ids = {c.id for c in p2.pre_game + p2.dynasty + p2.fate}
    assert p1_ids.isdisjoint(p2_ids)


# Token records from database.get_creates_for_cards share get_card_by_id's shape: the image is an
# `image_path` column, not a `prints` list.
GHUL_TOKEN = {
    "card_id": "ghul",
    "name": "Ghul",
    "extended_title": "Ghul",
    "types": ["Personality", "Proxy"],
    "clans": [],
    "keywords": ["Ghul", "Shadowlands", "Undead"],
    "text": "(Token)",
    "is_unique": False,
    "force": 2,
    "chi": 2,
    "personal_honor": 0,
    "gold_cost": 0,
    "image_path": "sets/tokens/ghul.png",
}
JACKAL_TOKEN = {
    "card_id": "jackal_pack",
    "name": "Jackal Pack",
    "extended_title": "Jackal Pack",
    "types": ["Follower", "Proxy"],
    "clans": [],
    "keywords": ["Cavalry", "Jackal", "Nonhuman"],
    "text": "",
    "is_unique": False,
    "gold_cost": 0,
    "image_path": "sets/tokens/jackal.png",
}


def test_build_token_templates_builds_full_typed_prints():
    templates = build_token_templates({"ghul": GHUL_TOKEN, "jackal_pack": JACKAL_TOKEN})

    ghul = templates["ghul"]
    assert isinstance(ghul, PersonalityPrint)
    assert (ghul.force, ghul.chi, ghul.personal_honor) == (2, 2, 0)
    assert ghul.keywords == ("Ghul", "Shadowlands", "Undead")
    assert ghul.image_front.as_posix() == "sets/tokens/ghul.png"

    jackal = templates["jackal_pack"]
    assert isinstance(jackal, AttachmentPrint)
    assert jackal.attachment_type.value == "Follower"
    assert jackal.keywords == ("Cavalry", "Jackal", "Nonhuman")


def test_resolve_decklist_stamps_creates_on_creator_cards():
    deck = parse_deck_yaml("name: T\nDynasty:\n  - Kuni Yori")
    resolved = resolve_decklist(deck, RECORDS, PlayerId.P1, {"kuni_yori": ["ghul", "jackal_pack"]})
    assert resolved.dynasty[0].creates == ("ghul", "jackal_pack")

    # Without a creates map, creator cards carry no creations.
    assert _resolve().dynasty[0].creates == ()


# --- the print behind each card ------------------------------------------------------------


def test_a_resolved_card_keeps_its_deck_back():
    """Deck-back art is a default of the card's type rather than anything the record carries, so it
    survives only if the print declares it too. Nothing else asserts image_back."""
    resolved = _resolve()

    assert resolved.dynasty[0].image_back == DYNASTY_BACK
    assert resolved.fate[0].image_back == FATE_BACK


def test_a_resolved_card_presents_the_print_its_record_describes():
    """Resolving a decklist and building a print from the same record are two paths to the same
    print. A card reads all its characteristics through whichever one it got."""
    record = next(r for r in RECORDS if r["card_id"] == "kuni_yori")
    card = _resolve().dynasty[0]

    assert card.printed == _build_print(record, _select_print(record, "Pearl Edition"), "dynasty")


def test_two_copies_of_a_card_share_one_print():
    """A print is built per deck entry, so the copies it produces share it. Sharing is safe because
    a print is frozen, and each copy still carries its own state."""
    first, second = _resolve().dynasty

    assert first is not second
    assert first.printed is second.printed
    first.bow()
    assert not second.bowed


def test_a_ring_reads_its_element_off_its_keyword():
    record = {
        "card_id": "ring_of_air",
        "name": "Ring of Air",
        "extended_title": "Ring of Air",
        "types": ["Ring"],
        "decks": ["Fate"],
        "keywords": ["Unique", "Air"],
        "text": "",
        "is_unique": True,
        "focus": 4,
    }

    assert build_print(record).element is Element.AIR


def _other_proxy_record(card_id: str) -> dict:
    return {
        "card_id": card_id,
        "name": card_id,
        "extended_title": card_id,
        "types": ["Other", "Proxy"],
        "decks": ["Other"],
        "text": "",
        "is_unique": False,
    }


def test_the_imperial_favor_record_builds_a_rulebook_print_on_the_fate_side():
    printed = build_print(_other_proxy_record("imperial_favor"))

    assert type(printed) is RulebookPrint
    assert printed.side is Side.FATE


def test_a_marker_token_sharing_the_proxy_type_still_builds_a_fate_print():
    assert type(build_print(_other_proxy_record("token_wealth"))) is FatePrint


def test_the_line_set_tells_apart_cards_sharing_a_title():
    def aulus(card_id, set_name, print_id):
        return {
            "card_id": card_id,
            "name": "Aulus",
            "extended_title": "Aulus",
            "types": ["Personality"],
            "decks": ["Dynasty"],
            "prints": [{"print_id": print_id, "set_name": set_name, "image_path": None}],
        }

    records = [
        aulus("aulus_goc", "Gates of Chaos", 40),
        aulus("aulus_cr3", "Chaos Reigns Part III", 41),
    ]
    deck = parse_deck_yaml("Dynasty:\n  - Aulus [Chaos Reigns Part III]\n")

    assert resolve_decklist(deck, records, PlayerId.P1).dynasty[0].printed_id == "aulus_cr3"
