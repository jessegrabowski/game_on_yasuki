import datetime
import hashlib

import pytest
import yaml
from psycopg.types.json import Json

from yasuki_core.install.documents_to_sql import Document, DocumentEntry, read_documents
from yasuki_core.install.install_db import (
    DEFAULT_CARDS_PATH,
    DEFAULT_DOCUMENTS_PATH,
    DEFAULT_SETS_PATH,
)
from yasuki_core.install.sets_to_sql import SetRow, coerce_date, read_sets
from yasuki_core.install.yaml_to_sql import (
    ability_rows,
    Amendment,
    build_revisions,
    most_recent_printing,
    parse_collector_numbers,
    _apply_current_revision,
    _BACK_CARD_ID_COL,
    _card_columns,
    _experience_level,
    _link_and_validate_back_faces,
    _validate_grants,
    _print_columns,
    _revision_baseline,
    _RULES_TEXT_COL,
    _STAT_COL,
    _validate_creates,
    StagedCards,
    stage_cards,
    write_cards,
)


@pytest.mark.parametrize(
    "extended_title, expected",
    [
        ("Bayushi Kachiko", 0),
        ("Bayushi Kachiko • Inexperienced", -1),
        ("Bayushi Kachiko • Experienced", 1),
        ("Bayushi Kachiko • ExperiencedCoM", 1),
        ("Bayushi Kachiko • Experienced 2", 2),
        ("Bayushi Kachiko, Seven Thunder • Experienced 2CW", 2),
        ("Hantei Kachiko • Experienced 3KYD", 3),
    ],
)
def test_experience_level(extended_title, expected):
    assert _experience_level(extended_title) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2012-11-05", datetime.date(2012, 11, 5)),
        ("November 5th, 2012", datetime.date(2012, 11, 5)),
        ("May 23rd, 1999", datetime.date(1999, 5, 23)),
        ("November 1st, 2010", datetime.date(2010, 11, 1)),
        ("Upon Release", None),
        ("-", None),
        ("", None),
        (None, None),
    ],
)
def test_coerce_date(raw, expected):
    assert coerce_date(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, []),
        ("", []),
        ("109", [(None, 109)]),
        ("Lion 41", [("Lion", 41)]),
        ("286, 488", [(None, 286), (None, 488)]),
        ("no-number-here", []),
    ],
)
def test_parse_collector_numbers(raw, expected):
    assert parse_collector_numbers(raw) == expected


def test_integer_stats_fill_columns_not_extra():
    _, extra = _card_columns(
        "refugees", "Refugees", {"title": "Refugees", "gold_cost": 0, "focus": 2}
    )
    assert extra == {}


def test_non_integer_stats_go_to_extra():
    _, extra = _card_columns("x", "X", {"title": "X", "force": "+2", "chi": "*"})
    assert extra == {"force_raw": "+2", "chi_raw": "*"}


def _row(card_id, title, is_back=False):
    row, _ = _card_columns(card_id, title, {"title": title, "is_back": is_back})
    return row


def test_back_face_links_to_its_front():
    cards = {
        "dark_capital": _row("dark_capital", "The Dark Capital"),
        "dark_capital__back": _row("dark_capital__back", "The Dark Capital", is_back=True),
    }
    names = {"dark_capital": "The Dark Capital", "dark_capital__back": "The Dark Capital"}
    _link_and_validate_back_faces(cards, names, {"dark_capital__back"})
    assert cards["dark_capital"][_BACK_CARD_ID_COL] == "dark_capital__back"


def test_back_face_without_matching_front_raises():
    cards = {"orphan__back": _row("orphan__back", "Orphan", is_back=True)}
    with pytest.raises(ValueError, match="no front"):
        _link_and_validate_back_faces(cards, {"orphan__back": "Orphan"}, {"orphan__back"})


def _amendment(**overrides) -> Amendment:
    fields = {
        "document_id": "july_errata",
        "effective_date": datetime.date(2026, 7, 1),
        "rules_text": "new text",
        "stats": {},
        "image_path": None,
        "notes": None,
        "home_text": "",
    }
    return Amendment(**{**fields, **overrides})


def test_build_revisions_puts_original_first_and_current_last():
    amendment = _amendment(image_path="sets/rise_of_otosan_uchi/ring__errata.jpg")

    revisions = build_revisions("old text", [amendment])

    assert [r.revision_index for r in revisions] == [0, 1]
    original, current = revisions
    assert original.rules_text == "old text"
    assert (original.document_id, original.effective_date, original.image_path) == (
        None,
        None,
        None,
    )
    assert current.rules_text == "new text"
    assert current.document_id == "july_errata"
    assert current.effective_date == datetime.date(2026, 7, 1)
    assert current.image_path == "sets/rise_of_otosan_uchi/ring__errata.jpg"
    assert current.stats == {}


def test_build_revisions_sorts_amendments_by_effective_date():
    amendments = [
        _amendment(effective_date=datetime.date(2026, 7, 1), rules_text="second"),
        _amendment(effective_date=datetime.date(2024, 1, 1), rules_text="first"),
    ]

    revisions = build_revisions("orig", amendments)

    assert [r.rules_text for r in revisions] == ["orig", "first", "second"]
    assert [r.revision_index for r in revisions] == [0, 1, 2]


def test_revision_baseline_uses_oldest_amendments_home_text():
    amendments = [
        _amendment(effective_date=datetime.date(2026, 7, 1), home_text="shattered empire text"),
        _amendment(effective_date=datetime.date(2024, 1, 1), home_text="pre-errata printed text"),
    ]

    assert _revision_baseline(amendments, "first-seen fallback") == "pre-errata printed text"


def test_revision_baseline_falls_back_when_home_text_absent():
    assert _revision_baseline([_amendment(home_text="")], "first-seen fallback") == (
        "first-seen fallback"
    )


def test_apply_current_revision_overrides_text_and_accumulates_stats():
    row, _ = _card_columns("x", "X", {"title": "X", "force": 2, "chi": 2})
    amendments = [
        _amendment(effective_date=datetime.date(2024, 1, 1), rules_text="mid", stats={"force": 4}),
        _amendment(
            effective_date=datetime.date(2026, 7, 1), rules_text="current", stats={"chi": 5}
        ),
    ]

    _apply_current_revision(row, build_revisions("orig", amendments))

    assert row[_RULES_TEXT_COL] == "current"
    assert row[_STAT_COL["force"]] == 4  # set by the earlier amendment, unchanged by the later one
    assert row[_STAT_COL["chi"]] == 5  # overridden by the later amendment


def test_most_recent_printing_picks_the_newest_printing():
    dated = [
        (datetime.date(1998, 1, 1), "samurai edition text"),
        (datetime.date(2025, 2, 1), "shattered empire text"),
        (datetime.date(2023, 1, 1), "onyx edition text"),
    ]
    assert most_recent_printing(dated) == "shattered empire text"


def test_most_recent_printing_treats_null_date_as_oldest():
    dated = [(None, "undated printing"), (datetime.date(2014, 6, 9), "dated printing")]
    assert most_recent_printing(dated) == "dated printing"


def test_most_recent_printing_refuses_a_card_with_no_printings():
    with pytest.raises(ValueError):
        most_recent_printing([])


def test_print_columns_maps_print_text_to_rules_text_slot():
    entry = {
        "title": "Card",
        "print_text": "reworded on this printing",
        "flavor_text": "flavor",
        "rarity": "Uncommon",
        "subtitle": "Soul of Bayushi Kurumi",
    }
    row = _print_columns(entry, "cid", "some_set", "Some Set")
    assert row.rules_text == "reworded on this printing"
    assert row.flavor_text == "flavor"  # the printing's own text does not clobber flavor
    assert row.subtitle == "Soul of Bayushi Kurumi"
    assert (row.card_id, row.printing_id, row.set_name) == ("cid", "some_set", "Some Set")


def test_print_columns_absent_print_text_is_null():
    # No print_text => NULL, so readers fall back to the card's canonical (MRP + errata) text. The
    # card's own `text` field must not leak onto the printing.
    row = _print_columns({"title": "Card", "text": "card canonical"}, "cid", "some_set", "Some Set")
    assert row.rules_text is None


def test_print_columns_carry_the_entrys_own_fields():
    entry = {
        "title": "Iron Mine",
        "text": ":bow:: Produce 2 Gold.",
        "gold_cost": 2,
        "gold_production": "2*",
        "is_unique": True,
        "story": "a story",
        "notes": "a note",
        "errata_text": "a ruling",
    }

    row = _print_columns(entry, "iron_mine", "some_set", "Some Set")

    assert (row.title, row.entry_text) == ("Iron Mine", ":bow:: Produce 2 Gold.")
    assert (row.gold_cost, row.gold_production, row.force) == (2, None, None)
    assert row.extra.obj == {"gold_production_raw": "2*"}
    assert (row.is_unique, row.story, row.notes) == (True, "a story", "a note")
    assert row.errata_text == "a ruling"


@pytest.mark.parametrize(
    ("entry", "stored"),
    [({"title": "Iron Mine"}, None), ({"title": "Iron Mine", "text": ""}, "")],
    ids=["no text key", "empty text"],
)
def test_print_columns_tell_an_absent_text_from_an_empty_one(entry, stored):
    row = _print_columns(entry, "iron_mine", "some_set", "Some Set")

    assert row.entry_text == stored


def _stage_two_printings(
    tmp_path, older: dict, newer: dict, documents: tuple[Document, ...] = ()
) -> StagedCards:
    for slug, name, entry in (("old_set", "Old Set", older), ("new_set", "New Set", newer)):
        (tmp_path / f"{slug}.yaml").write_text(yaml.safe_dump({"set": name, "cards": [entry]}))
    sets = {
        "Old Set": _set_row("Old Set", "old_set", datetime.date(2000, 1, 1)),
        "New Set": _set_row("New Set", "new_set", datetime.date(2020, 1, 1)),
    }
    return stage_cards(tmp_path, sets, list(documents))


def _set_row(name: str, slug: str, released: datetime.date) -> SetRow:
    return SetRow(
        set_name=name,
        set_slug=slug,
        code=None,
        arc="Arc",
        release_date=released,
        digital=False,
        featured_factions=None,
        size_raw=None,
        border=None,
        notes=None,
    )


def test_stage_cards_keeps_each_printings_own_text_and_stats(tmp_path):
    staged = _stage_two_printings(
        tmp_path,
        older={"title": "Iron Mine", "text": "old wording", "gold_cost": 2},
        newer={"title": "Iron Mine", "text": "new wording", "gold_cost": 3},
    )

    stored = {row.printing_id: (row.entry_text, row.gold_cost) for row in staged.print_rows}
    assert stored == {"old_set": ("old wording", 2), "new_set": ("new wording", 3)}
    assert staged.cards["iron_mine"][_RULES_TEXT_COL] == "new wording"


def test_stage_cards_links_keywords_clans_types_and_decks_to_each_print(tmp_path):
    staged = _stage_two_printings(
        tmp_path,
        older={
            "title": "Iron Mine",
            "keywords": ["Mine", "Iron"],
            "clans": ["Crab"],
            "types": ["Holding"],
        },
        newer={"title": "Iron Mine", "keywords": ["Mine"], "decks": ["Dynasty"]},
    )

    assert staged.print_keyword_links == {
        ("iron_mine", "old_set", "Mine"),
        ("iron_mine", "old_set", "Iron"),
        ("iron_mine", "new_set", "Mine"),
    }
    assert staged.keywords == {"Mine", "Iron"}
    assert staged.print_clan_links == {("iron_mine", "old_set", "Crab")}
    assert staged.print_type_links == {("iron_mine", "old_set", "Holding")}
    assert staged.print_deck_links == {("iron_mine", "new_set", "Dynasty")}
    assert staged.keyword_links == {("iron_mine", "Mine")}


def _document_amending(printing_id: str, **entry_overrides) -> Document:
    entry = {
        "card_id": "iron_mine",
        "printing_id": printing_id,
        "rules_text": "amended wording",
        "stats": {},
        "art": None,
        "notes": None,
    }
    return Document(
        document_id="july_errata",
        title="July Errata",
        issuer="The Rules Team",
        effective_date=datetime.date(2026, 7, 1),
        url=None,
        entries=(DocumentEntry(**{**entry, **entry_overrides}),),
    )


def test_stage_cards_builds_a_cards_revisions_from_a_document_entry(tmp_path):
    document = _document_amending(
        "old_set", stats={"gold_cost": 4}, art="iron_mine__errata.jpg", notes="a note"
    )

    staged = _stage_two_printings(
        tmp_path,
        older={"title": "Iron Mine", "text": "old wording", "gold_cost": 2},
        newer={"title": "Iron Mine", "text": "new wording", "gold_cost": 3},
        documents=(document,),
    )

    revisions = [
        (row.revision_index, row.effective_date, row.document_id, row.rules_text, row.stats.obj)
        for row in staged.revision_rows
    ]
    assert revisions == [
        (0, None, None, "old wording", {}),
        (1, datetime.date(2026, 7, 1), "july_errata", "amended wording", {"gold_cost": 4}),
    ]
    amended = staged.revision_rows[1]
    assert (amended.image_path, amended.notes) == ("sets/old_set/iron_mine__errata.jpg", "a note")
    card = staged.cards["iron_mine"]
    assert (card[_RULES_TEXT_COL], card[_STAT_COL["gold_cost"]]) == ("amended wording", 4)


def test_stage_cards_refuses_a_document_naming_a_printing_the_card_lacks(tmp_path):
    with pytest.raises(ValueError, match="unknown printings"):
        _stage_two_printings(
            tmp_path,
            older={"title": "Iron Mine"},
            newer={"title": "Iron Mine"},
            documents=(_document_amending("jade_edition"),),
        )


@pytest.mark.parametrize(
    "stats",
    [{"gold": 4}, {"gold_cost": "+2"}, {"gold_cost": True}],
    ids=["not a stat column", "not an integer", "a boolean"],
)
def test_stage_cards_refuses_a_stat_change_that_is_not_an_integer_stat(tmp_path, stats):
    with pytest.raises(ValueError, match="july_errata gives iron_mine"):
        _stage_two_printings(
            tmp_path,
            older={"title": "Iron Mine"},
            newer={"title": "Iron Mine"},
            documents=(_document_amending("old_set", stats=stats),),
        )


def test_stage_cards_stages_print_legalities(tmp_path):
    staged = _stage_two_printings(
        tmp_path,
        older={"title": "Iron Mine", "legality": ["Legacy"]},
        newer={"title": "Iron Mine", "legality": ["Legacy", "Shattered Empire"]},
    )

    assert staged.print_legality_links == {
        ("iron_mine", "old_set", "Legacy"),
        ("iron_mine", "new_set", "Legacy"),
        ("iron_mine", "new_set", "Shattered Empire"),
    }


def test_creates_edges_with_known_endpoints_pass():
    cards = {"akodo_kage": None, "token_plus1f": None}
    _validate_creates(cards, {("akodo_kage", "token_plus1f")})


def test_creates_edge_with_unknown_id_raises():
    with pytest.raises(ValueError, match="unknown card ids"):
        _validate_creates({"akodo_kage": None}, {("akodo_kage", "token_ghost")})


def test_self_referential_create_raises():
    with pytest.raises(ValueError, match="self-referential"):
        _validate_creates({"akodo_kage": None}, {("akodo_kage", "akodo_kage")})


def test_grants_with_known_creator_and_counter_pass():
    _validate_grants({"akodo_kage": None}, {("akodo_kage", "wealth")})


def test_grants_from_unknown_card_raises():
    with pytest.raises(ValueError, match="unknown card ids"):
        _validate_grants({"akodo_kage": None}, {("ghost_card", "wealth")})


def test_grants_of_unknown_counter_raises():
    with pytest.raises(ValueError, match="unknown counter keys"):
        _validate_grants({"akodo_kage": None}, {("akodo_kage", "not_a_counter")})


def test_ability_rows_keep_printed_order_and_classifiers():
    text = (
        "<b>:bow::</b> Produce 2 Gold.<br><b>Economic Battle/Open, :bow: or :g2::</b> "
        "Target another player's Follower."
    )

    rows = ability_rows("yasuki_umi_ushi", text)

    assert rows == [
        ("yasuki_umi_ushi", 0, [], [], [], ":bow:", "Produce 2 Gold."),
        (
            "yasuki_umi_ushi",
            1,
            ["Battle", "Open"],
            ["Economic"],
            [],
            ":bow: or :g2:",
            "Target another player's Follower.",
        ),
    ]


def test_ability_rows_are_empty_for_a_card_with_only_traits():
    assert ability_rows("hida_izo", "Sincerity: Give Izo a +1F token for each token removed.") == []


class _SetsOnlyCursor:
    def __init__(self, set_names: list[str]):
        self.set_names = set_names
        self.statements: list[str] = []

    def execute(self, statement, params=None):
        self.statements.append(statement)

    def fetchall(self):
        return [(name,) for name in self.set_names]


def test_write_cards_refuses_printings_in_a_set_the_database_lacks():
    staged = StagedCards(
        print_rows=[_print_columns({"title": "Card"}, "cid", "gone_set", "Gone Set")]
    )
    cur = _SetsOnlyCursor(["Imperial Edition"])

    with pytest.raises(ValueError, match="Gone Set"):
        write_cards(staged, cur)

    assert cur.statements == ["SELECT set_name FROM l5r_sets"]


def _staged_card_digest(staged: StagedCards) -> str:
    rows = sorted(
        [value.obj if isinstance(value, Json) else value for value in row]
        for row in staged.cards.values()
    )
    links = [
        sorted(links)
        for links in (
            staged.clan_links,
            staged.type_links,
            staged.deck_links,
            staged.keyword_links,
            staged.inherited_links,
        )
    ]
    revisions = sorted(row._replace(stats=row.stats.obj) for row in staged.revision_rows)
    return hashlib.sha256(
        repr((rows, links, sorted(staged.ability_table), revisions)).encode()
    ).hexdigest()


def test_the_committed_card_rows_match_their_pinned_digest():
    staged = stage_cards(
        DEFAULT_CARDS_PATH, read_sets(DEFAULT_SETS_PATH), read_documents(DEFAULT_DOCUMENTS_PATH)
    )

    assert _staged_card_digest(staged) == (
        "d9c7fa1d7a475d61a169158528ed20c4d6366c8ccc7a072d3220da965cf2a4c9"
    )
