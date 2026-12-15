import re

import pytest

from yasuki_core.database import (
    _is_private_dsn,
    apply_sslmode,
    mask_dsn,
    search_cards,
    get_card_by_id,
    query_cards_by_legality,
    query_all_prints,
    get_prints_by_card_id,
    query_cards_filtered,
    query_cards_page,
    query_search_records,
    count_cards_filtered,
    query_random_cards,
    query_stat_ranges,
    query_types_with_stat,
    back_face_ids,
    get_back_faces,
    get_card_backs,
    get_cards_by_names,
    get_db_connection,
    get_rulebook_proxies,
    RULEBOOK_PROXY_IDS,
)
from yasuki_core.formats import Format
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.factory import build_print
from yasuki_core.game_pieces.prints import RulebookPrint
from yasuki_core.paths import SETS_DIR, resolve_set_image_path
from yasuki_core.database import load_search_vocabulary
from yasuki_core.search.parse import field_query, parse_query
from yasuki_core.search.query import combine

# Card images are gitignored and served from R2, so they're absent in CI and fresh clones; only
# assert on-disk existence when the local image tree is actually populated.
_IMAGES_PRESENT = SETS_DIR.exists() and any(SETS_DIR.iterdir())


pytestmark = pytest.mark.db


def _search(text: str):
    return parse_query(text, load_search_vocabulary())


def _ids(text: str) -> set[str]:
    return {c["card_id"] for c in query_cards_filtered(_search(text))}


def _phrase_only_on_one_side(rows: list[dict], *, text: str) -> tuple[str, str]:
    """Find a card whose ``text`` column holds three words in a row its own rules text lacks."""
    for row in rows:
        own_text = (row["rules_text"] or "").lower()
        for phrase in re.findall(r"(?=\b([A-Za-z]+ [A-Za-z]+ [A-Za-z]+)\b)", row[text] or ""):
            if phrase.lower() not in own_text:
                return row["card_id"], phrase
    pytest.fail(f"no card has {text} wording its own rules text lacks")


@pytest.fixture
def kuni_yori_cards():
    """Fixture providing all Kuni Yori card versions."""
    cards = search_cards(query="Kuni Yori")
    return [c for c in cards if c["name"] == "Kuni Yori"]


def test_query_all_cards_returns_list():
    """Test that card queries return card dictionaries with expected fields."""
    cards, total = query_cards_page(limit=5)

    assert total > 0
    assert len(cards) == 5

    first_card = cards[0]
    assert "card_id" in first_card
    assert "name" in first_card
    assert "decks" in first_card
    assert "types" in first_card
    assert set(first_card["decks"]).issubset({"Fate", "Dynasty", "Pre-Game", "Other"})


def test_search_cards_with_query():
    """Test searching cards with a text query."""
    results = search_cards(query="Crane")

    assert isinstance(results, list)
    assert len(results) > 0

    for card in results:
        card_text = (card["name"] + " " + (card["text"] or "")).lower()
        assert "crane" in card_text


def test_search_cards_with_deck_filter():
    """Test filtering cards by deck type."""
    fate_cards = search_cards(query="Crane", deck_filter="Fate")
    dynasty_cards = search_cards(query="Crane", deck_filter="Dynasty")

    assert len(fate_cards) > 0
    assert len(dynasty_cards) > 0
    assert all("Fate" in card["decks"] for card in fate_cards)
    assert all("Dynasty" in card["decks"] for card in dynasty_cards)


def test_search_cards_combined_filters():
    """Test combining query and deck filter."""
    results = search_cards(query="Lion", deck_filter="Dynasty")

    assert all("Dynasty" in card["decks"] for card in results)
    for card in results:
        card_text = (card["name"] + " " + (card["text"] or "")).lower()
        assert "lion" in card_text


def test_get_card_by_id():
    """Test fetching a single card by ID."""
    cards, total = query_cards_page(limit=1)
    assert total > 0

    test_id = cards[0]["card_id"]
    card = get_card_by_id(test_id)

    assert card is not None
    assert card["card_id"] == test_id
    assert "name" in card
    assert "decks" in card
    assert "types" in card


def test_get_card_by_invalid_id():
    """Test that fetching a non-existent card returns None."""
    card = get_card_by_id("this-card-does-not-exist-12345")
    assert card is None


def test_a_cards_grant_lands_in_card_grants_counter():
    # Courts of Otosan Uchi grants a Wealth counter. The migration moved it from `creates:` to
    # `grants:`, so it must load into card_grants_counter, not card_creates.
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT counter_key FROM card_grants_counter WHERE creator_card_id = %s",
            ("courts_of_otosan_uchi",),
        )
        assert "wealth" in {row["counter_key"] for row in cur.fetchall()}


def test_a_card_takes_its_stats_from_its_newest_printing():
    # Heavy Infantry costs 8 in every printing before Shattered Empire, which prints 7. The older
    # printings' set files sort first, so this fails if file order picks the card's stats.
    assert get_card_by_id("heavy_infantry")["gold_cost"] == 7


def test_a_card_takes_its_clans_from_its_newest_printing():
    # Beiko Sensei's older printings name Crab and Unicorn, and Shattered Empire, the newest, Akasha.
    assert get_card_by_id("beiko_sensei")["clans"] == ["Akasha"]


def test_a_card_is_legal_wherever_any_of_its_printings_is():
    # Yoritomo Nintai's Twenty Festivals and Shattered Empire printings list different formats.
    assert "yoritomo_nintai" in query_cards_by_legality("A Brother's Destiny (Twenty Festivals)")
    assert "yoritomo_nintai" in query_cards_by_legality("Shattered Empire")


def test_query_all_prints_returns_multiple_prints_per_card():
    prints = query_all_prints()
    assert len(prints) > 0

    sample = prints[0]
    assert "print_id" in sample
    assert "set_name" in sample
    assert "image_path" in sample
    assert "card_id" in sample
    assert "name" in sample
    assert "decks" in sample


def test_kuni_yori_different_versions_as_separate_cards(kuni_yori_cards):
    """Test that different versions of Kuni Yori are separate cards with unique IDs."""
    assert len(kuni_yori_cards) > 1

    card_ids = [c["card_id"] for c in kuni_yori_cards]
    assert len(card_ids) == len(set(card_ids)), "Card IDs should be unique"

    stats = [(c["force"], c["chi"], c["gold_cost"]) for c in kuni_yori_cards]
    assert len(set(stats)) > 1, "Different versions should have different stats"


def test_get_prints_by_card_id(kuni_yori_cards):
    """Test getting prints for a specific card ID."""
    assert len(kuni_yori_cards) > 0, "Should find at least one Kuni Yori card"

    test_card_id = kuni_yori_cards[0]["card_id"]
    prints = get_prints_by_card_id(test_card_id)

    assert len(prints) >= 1

    for p in prints:
        assert "print_id" in p
        assert "card_id" in p
        assert p["card_id"] == test_card_id
        assert "set_name" in p


class TestSQLFiltering:
    def test_query_all_cards_no_filters(self):
        count = count_cards_filtered()
        assert count > 0
        cards, total = query_cards_page(limit=5)
        assert total == count
        assert all("card_id" in c and "name" in c for c in cards)

    def test_text_search(self):
        cards = query_cards_filtered(_search("Doji"))
        assert len(cards) > 0
        assert all(
            "doji" in c["name"].lower()
            or "doji" in c["card_id"].lower()
            or (c.get("text") and "doji" in c["text"].lower())
            for c in cards
        )

    @pytest.mark.parametrize("field", ["", "o:"])
    def test_text_search_reads_the_back_face(self, field):
        with get_db_connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT front.card_id, front.rules_text, back.rules_text AS back_text"
                " FROM cards front JOIN cards back ON back.card_id = front.back_card_id"
            )
            front_id, phrase = _phrase_only_on_one_side(cur.fetchall(), text="back_text")
        assert front_id in _ids(f'{field}"{phrase}" include:all')

    def test_filter_by_clan(self):
        cards = query_cards_filtered(_search("c:Crane"))
        assert len(cards) > 0
        assert all({"Crane", "All Clans"} & set(c["clans"] or []) for c in cards)

    def test_filter_by_clan_is_case_insensitive(self):
        lower = _ids("c:crane")
        proper = _ids("c:Crane")
        assert lower and lower == proper

    def test_filter_by_type(self):
        cards = query_cards_filtered(_search("t:Personality"))
        assert len(cards) > 0
        assert all("Personality" in c["types"] for c in cards)

    def test_filter_by_deck(self):
        cards = query_cards_filtered(_search("side:Fate"))
        assert len(cards) > 0
        assert all("Fate" in c["decks"] for c in cards)

    def test_filter_by_unique(self):
        cards = query_cards_filtered(_search("is:unique"))
        assert len(cards) > 0
        assert all(c["is_unique"] is True for c in cards)

    def test_combined_filters(self):
        cards = query_cards_filtered(_search("c:Crane t:Personality"))
        assert len(cards) > 0
        assert all(
            {"Crane", "All Clans"} & set(c["clans"] or []) and "Personality" in c["types"]
            for c in cards
        )

    def test_name_search_is_accent_insensitive(self):
        ascii_hits = {c["name"] for c in query_cards_filtered(_search("name:attache"))}
        accent_hits = {c["name"] for c in query_cards_filtered(_search("name:Attaché"))}
        assert "Naga Attaché" in ascii_hits
        assert ascii_hits == accent_hits

    def test_year_release_filter(self):
        """year: matches cards by release era. A wider inequality is a superset of a narrower
        one."""
        from_2010 = count_cards_filtered(_search("year>=2010 include:all"))
        from_2000 = count_cards_filtered(_search("year>=2000 include:all"))
        assert from_2010 > 0
        assert from_2000 >= from_2010
        exact = query_cards_filtered(_search("year:2005"))
        assert exact

    def test_presence_flags_filter(self):
        flip = query_cards_filtered(_search("is:flip"))
        assert flip and all(c["back_card_id"] for c in flip)
        errata = query_cards_filtered(_search("is:errata include:all"))
        assert errata
        everything = count_cards_filtered(_search("include:all"))
        flip_all = count_cards_filtered(_search("is:flip include:all"))
        not_flip = count_cards_filtered(_search("-is:flip include:all"))
        assert flip_all + not_flip == everything

    def test_experience_rank_filter(self):
        base = {c["card_id"] for c in query_cards_filtered(_search("exp:0 include:all"))}
        experienced = {
            c["card_id"] for c in query_cards_filtered(_search("experience>=1 include:all"))
        }
        everything = {c["card_id"] for c in query_cards_filtered(_search("include:all"))}
        below = {c["card_id"] for c in query_cards_filtered(_search("exp<1 include:all"))}
        assert base and experienced
        assert base.isdisjoint(experienced)
        assert below | experienced == everything

    def test_grouped_or_returns_the_union(self):
        def ids(query):
            return {c["card_id"] for c in query_cards_filtered(_search(query))}

        crane_courtiers = ids("c:crane is:courtier")
        lion_commanders = ids("c:lion is:commander")
        combined = ids("(c:crane is:courtier) OR (c:lion is:commander)")
        assert crane_courtiers and lion_commanders
        assert combined == crane_courtiers | lion_commanders

    def test_dialog_filter_ands_with_the_search_box(self):
        with_dialog = combine(
            _search("t:personality"), field_query("clan", "Crane", load_search_vocabulary())
        )
        dialog_ids = {c["card_id"] for c in query_cards_filtered(with_dialog)}
        assert dialog_ids and dialog_ids == _ids("t:personality c:crane")

    def test_exact_name_match_isolates_one_card(self):
        """!\"Doji Hoturi\" returns only cards named exactly that: every experience version, and
        nothing whose name merely contains the phrase."""
        exact = query_cards_filtered(_search('!"Doji Hoturi"'))
        substring = query_cards_filtered(_search('"Doji Hoturi"'))
        assert len(exact) > 1  # multiple experience versions share the name
        assert all(c["name"] == "Doji Hoturi" for c in exact)
        # The substring search is strictly broader (e.g. "Doji Hoturi, Seven Thunder").
        assert len(substring) > len(exact)

    def test_negated_exact_match_drops_that_card(self):
        all_ids = {c["card_id"] for c in query_cards_filtered()}
        named = _ids('!"Doji Hoturi"')
        kept = _ids('-!"Doji Hoturi"')
        assert named
        assert kept == all_ids - named

    def test_negated_bare_word_excludes_matches(self):
        crane = _ids("c:Crane")
        with_honor = _ids("honor")
        kept = _ids("c:Crane -honor")
        assert kept == crane - with_honor
        assert kept != crane  # the exclusion actually removed something

    def test_stray_dash_does_not_blank_results(self):
        crane = len(query_cards_filtered(_search("crane")))
        with_dash = len(query_cards_filtered(_search("crane -")))
        assert crane > 0
        assert with_dash == crane

    def test_exclude_type_drops_exactly_that_type(self):
        all_ids = {c["card_id"] for c in query_cards_filtered()}
        sensei_ids = _ids("t:Sensei")
        kept = _ids("-t:Sensei")
        assert sensei_ids, "fixture has no senseis, so the exclusion proves nothing"
        assert kept == all_ids - sensei_ids

    def test_clan_with_excluded_type_is_the_reported_regression(self):
        """c:crane -t:sensei returned all Crane cards before the fix. The -t: was silently
        dropped."""
        cards = query_cards_filtered(_search("c:crane -t:sensei"))
        assert len(cards) > 0
        assert all({"Crane", "All Clans"} & set(c["clans"] or []) for c in cards)
        assert all("Sensei" not in c["types"] for c in cards)

    def test_exclude_clan_also_drops_all_clans_senseis(self):
        cards = query_cards_filtered(_search("-c:Crane"))
        assert len(cards) > 0
        assert all(not {"Crane", "All Clans"} & set(c["clans"] or []) for c in cards)

    def test_negated_format_with_unknown_reference_matches_nothing(self):
        query = _search("-format:no_such_format_xyz")
        assert query.problems
        assert query_cards_filtered(query) == []

    def test_text_search_with_filters(self):
        cards = query_cards_filtered(_search("Doji t:Personality"))
        assert len(cards) > 0
        for card in cards:
            assert (
                "doji" in card["name"].lower()
                or "doji" in card["card_id"].lower()
                or (card.get("text") and "doji" in card["text"].lower())
            )
            assert "Personality" in card["types"]

    def test_filter_by_legality(self):
        ivory = count_cards_filtered(_search('format:"Ivory Edition"'))
        assert 0 < ivory < count_cards_filtered()

    def test_no_matches_returns_empty_list(self):
        cards = query_cards_filtered(_search("XYZ_IMPOSSIBLE_MATCH_9999"))
        assert cards == []

    def test_results_include_image_path(self):
        cards, _ = query_cards_page(limit=5)
        for card in cards:
            assert "image_path" in card
            if card["image_path"]:
                assert card["image_path"].startswith("sets/")
                resolved = resolve_set_image_path(card["image_path"])
                assert resolved is not None
                if _IMAGES_PRESENT:
                    assert resolved.exists()


class TestCardBacks:
    def test_get_card_backs_returns_five(self):
        backs = get_card_backs()
        assert set(backs) == {
            ("Fate", "old"),
            ("Fate", "new"),
            ("Dynasty", "old"),
            ("Dynasty", "new"),
            ("Dynasty", "token"),
        }
        for path in backs.values():
            assert path.startswith("sets/backs/")
            if _IMAGES_PRESENT:
                assert resolve_set_image_path(path).exists()


class TestLikeEscaping:
    def test_percent_search_does_not_match_all(self):
        all_count = count_cards_filtered()
        pct_count = count_cards_filtered(_search("%"))
        assert pct_count < all_count

    def test_underscore_search_does_not_match_single_chars(self):
        all_count = count_cards_filtered()
        under_count = count_cards_filtered(_search("___"))
        assert under_count < all_count

    def test_search_cards_percent(self):
        all_count = count_cards_filtered()
        pct_results = search_cards(query="%")
        assert len(pct_results) < all_count


class TestPagination:
    def test_custom_limit(self):
        cards, total = query_cards_page(limit=10)
        assert len(cards) == 10
        assert total > 10

    def test_offset_pages_do_not_overlap(self):
        page1, total1 = query_cards_page(limit=5, offset=0)
        page2, total2 = query_cards_page(limit=5, offset=5)
        assert total1 == total2
        ids1 = {c["card_id"] for c in page1}
        ids2 = {c["card_id"] for c in page2}
        assert ids1.isdisjoint(ids2)

    def test_consecutive_pages_continue_one_sorted_listing(self):
        query = _search("c:crane t:personality")
        whole, _ = query_cards_page(query, limit=20, sort="force", order="desc")
        first, _ = query_cards_page(query, limit=10, sort="force", order="desc")
        second, _ = query_cards_page(query, limit=10, offset=10, sort="force", order="desc")

        assert [c["card_id"] for c in first + second] == [c["card_id"] for c in whole]
        forces = [c["force"] for c in whole if c["force"] is not None]
        assert forces == sorted(forces, reverse=True)

    def test_offset_beyond_total_returns_empty(self):
        cards, total = query_cards_page(limit=10, offset=999999)
        assert cards == []
        assert total > 0

    def test_filters_reduce_total(self):
        _, all_total = query_cards_page(limit=1)
        _, crane_total = query_cards_page(_search("c:Crane"), limit=1)
        assert 0 < crane_total < all_total

    def test_text_query_with_pagination(self):
        cards, total = query_cards_page(_search("Doji"), limit=5)
        assert total > 0
        assert len(cards) == 5

    def test_no_matches_returns_zero(self):
        cards, total = query_cards_page(_search("XYZ_IMPOSSIBLE_9999"), limit=10)
        assert cards == []
        assert total == 0


class TestCountCardsFiltered:
    def test_count_with_filter(self):
        count = count_cards_filtered(_search("c:Crane"))
        cards = query_cards_filtered(_search("c:Crane"))
        assert count == len(cards)

    def test_count_no_match(self):
        assert count_cards_filtered(_search("XYZ_IMPOSSIBLE_9999")) == 0


class TestRandomCards:
    """Test SQL-level random card sampling."""

    def test_returns_requested_count(self):
        cards = query_random_cards(5)
        assert len(cards) == 5

    def test_deck_filter(self):
        cards = query_random_cards(10, deck_filter="Fate")
        assert all("Fate" in c["decks"] for c in cards)

    def test_returns_different_results(self):
        ids1 = {c["card_id"] for c in query_random_cards(20)}
        ids2 = {c["card_id"] for c in query_random_cards(20)}
        assert ids1 != ids2


def test_query_stat_ranges():
    """Test that query_stat_ranges returns min/max for all statistics."""
    ranges = query_stat_ranges()

    assert isinstance(ranges, dict)

    expected_stats = [
        "force",
        "chi",
        "honor_requirement",
        "gold_cost",
        "personal_honor",
        "province_strength",
        "gold_production",
        "starting_honor",
        "focus",
    ]

    for stat in expected_stats:
        assert stat in ranges, f"{stat} should be in ranges"
        min_val, max_val = ranges[stat]
        assert isinstance(min_val, int), f"{stat} min should be int"
        assert isinstance(max_val, int), f"{stat} max should be int"
        assert min_val <= max_val, f"{stat} min should be <= max"


def test_query_types_with_stat_force():
    """Test finding types and decks that have force stat."""
    types, decks = query_types_with_stat("force")

    assert isinstance(types, list)
    assert isinstance(decks, list)
    assert "Personality" in types
    assert "Stronghold" not in types
    assert "Dynasty" in decks


def test_query_types_with_stat_starting_honor():
    """Test finding types and decks that have starting_honor stat."""
    types, decks = query_types_with_stat("starting_honor")

    assert isinstance(types, list)
    assert isinstance(decks, list)

    assert "Stronghold" in types
    assert "Personality" not in types


def test_query_types_with_stat_invalid():
    """Test that invalid stat names raise an error."""
    with pytest.raises(ValueError, match="Invalid stat name"):
        query_types_with_stat("invalid_stat")

    with pytest.raises(ValueError, match="Invalid stat name"):
        query_types_with_stat("id")


@pytest.mark.parametrize(
    ("text", "keyword"),
    [
        ("is:cavalry", "Cavalry"),
        ("is:cavalry c:Unicorn f>=3", "Cavalry"),
        ("is:unique is:experienced", "Experienced"),
    ],
)
def test_keyword_filters_return_cards_with_the_keyword(text, keyword):
    results = query_cards_filtered(_search(text))

    assert results
    assert all(keyword in (c["keywords"] or []) for c in results)


def test_double_faced_search_matches_back_returns_front():
    # The Dark Capital of the Spider's back face says "lose 2 Honor less" (the front says "1 Honor
    # less"). A rules search for the back's text must still return the front card, never a back row.
    ids = {c["card_id"] for c in query_cards_filtered(_search('o:"2 Honor less"'))}
    assert "the_dark_capital_of_the_spider" in ids
    assert not any(i.endswith("__back") for i in ids)


def test_double_faced_stat_matches_either_face():
    # Dark Capital's province_strength is 7 on the front, 9 on the back; ps:9 must find it via the
    # back and return the front.
    ids = _ids("ps:9")
    assert "the_dark_capital_of_the_spider" in ids
    assert not any(i.endswith("__back") for i in ids)


def test_cross_face_filter_works_through_pagination_and_count():
    # A numeric filter yields a cross-face condition referencing the joined `back` row, so the
    # paginated data query and both COUNT queries must carry that join and agree on the total.
    query = _search("ps:9")
    cards, total = query_cards_page(query, limit=60, offset=0)
    ids = {c["card_id"] for c in cards}
    assert "the_dark_capital_of_the_spider" in ids
    assert not any(i.endswith("__back") for i in ids)
    assert count_cards_filtered(query) == total


def test_get_back_faces_returns_the_backs_the_fronts_link_with_their_prints():
    fronts = get_cards_by_names(["The Dark Capital of the Spider", "Millet Farm"])

    backs = get_back_faces(back_face_ids(fronts))

    assert [back["card_id"] for back in backs] == ["the_dark_capital_of_the_spider__back"]
    assert backs[0]["province_strength"] == 9
    assert backs[0]["prints"] and all(p["image_path"] for p in backs[0]["prints"])


def test_a_card_read_as_a_format_carries_that_formats_state():
    # Ronin Blade costs 2 Gold in its Shattered Empire printing and 3 in its Three Dynasties one.
    [newest] = get_cards_by_names(["Ronin Blade"])
    [shattered_empire] = get_cards_by_names(["Ronin Blade"], card_format=Format.SHATTERED_EMPIRE)

    assert (newest["gold_cost"], shattered_empire["gold_cost"]) == (3, 2)
    assert shattered_empire["prints"] == newest["prints"]


def test_a_card_read_as_a_format_carries_what_the_selected_printing_lists():
    # Heart of Honor's keyword and Hired Killer's printed "*" cost differ between their Shattered
    # Empire and Three Dynasties printings.
    names = ["Heart of Honor", "Hired Killer"]
    newest = {card["card_id"]: card for card in get_cards_by_names(names)}
    shattered_empire = {
        card["card_id"]: card
        for card in get_cards_by_names(names, card_format=Format.SHATTERED_EMPIRE)
    }

    assert newest["heart_of_honor"]["keywords"] == ["Bushido Virtue"]
    assert shattered_empire["heart_of_honor"]["keywords"] == ["Courage"]
    assert newest["hired_killer"]["extra"] == {}
    assert shattered_empire["hired_killer"]["extra"] == {"gold_cost_raw": "*"}


def test_a_card_with_no_state_in_a_format_carries_its_cards_row():
    names = ["Ronin Blade"]

    assert get_cards_by_names(names, card_format=Format.JADE) == get_cards_by_names(names)


def test_get_back_faces_refuses_a_front_and_answers_nothing_for_no_ids():
    assert get_back_faces(["the_dark_capital_of_the_spider", "millet_farm"]) == []
    assert get_back_faces([]) == []


def test_double_faced_flip_image_from_back_card():
    # The flip image resolves from the back card's matching printing (role='front' on the back's
    # print), not a role='back' image on the front print. And stays within the same printing's set.
    prints = get_prints_by_card_id("the_dark_capital_of_the_spider")
    assert prints
    for p in prints:
        assert p["back_image_path"] and p["back_image_path"].endswith("__back.jpg")
        assert p["image_path"].rsplit("/", 1)[0] == p["back_image_path"].rsplit("/", 1)[0]


def test_printing_level_special_back():
    # A printing can carry its own special back (a role='back' image), distinct from a flip face.
    # Iron Mountain's Soul of the Empire printing flips to the "Hitomi's Last Gift" story scroll
    # (back art + back_title + back_flavor); its Promotional - Jade printing is a clan card-back
    # (back art only, no title or prose).
    prints = get_prints_by_card_id("iron_mountain")
    scroll = next(p for p in prints if p["set_name"] == "Soul of the Empire")
    assert scroll["back_image_path"].endswith("__back.jpg")
    assert scroll["back_title"] == "Hitomi's Last Gift"
    assert "Togashi Hoshi" in scroll["back_flavor_text"]

    clan = next(p for p in prints if p["set_name"] == "Promotional – Jade")
    assert clan["back_image_path"].endswith("__back.jpg")
    assert clan["back_title"] is None and clan["back_flavor_text"] is None


def test_flavor_search_reads_a_print_whose_only_flavor_is_its_back():
    assert "kyuden_kitsune" in _ids('ft:"And I am twenty-one"')


def test_search_records_carry_both_faces_and_skip_unknown_ids():
    [flip] = query_cards_filtered(_search("is:flip"))[:1]

    [record] = query_search_records([flip["card_id"], "no_such_card"])

    assert record["card_id"] == flip["card_id"]
    assert record["is_flip"] and record["back_stats"] is not None
    assert record["prints"] and all("release_date" in p for p in record["prints"])


def test_search_vocabulary_lists_every_set_a_shared_code_names_earliest_first():
    vocabulary = load_search_vocabulary()

    promos = vocabulary.sets["promo"]
    assert len(promos) > 1
    assert promos[0] in vocabulary.set_release_dates
    assert vocabulary.sets[promos[0].lower()] == (promos[0],)
    assert vocabulary.card_types["personality"] == "Personality"
    assert vocabulary.formats["legacy"] == ("Legacy",)
    assert "cavalry" in vocabulary.keywords


def test_scroll_prose_searchable_via_flavor():
    # A scroll's prose lives in back_flavor and is reachable through flavor: like printed flavor.
    ids = _ids('ft:"Togashi Hoshi led the Dragon army"')
    assert "iron_mountain" in ids


def test_name_sort_groups_experience_versions_by_base_name():
    # A character's experience versions sort together by base name (an epithet like "Seven Thunder"
    # must not split the line), then by experience: Inexperienced < base < Exp < Exp2 < Exp3. So the
    # "Experienced 2CW" epithet version lands between Exp2 and Exp3, not after Exp3.
    cards, _ = query_cards_page(_search('"Bayushi Kachiko" t:Personality'))
    titles = [c["extended_title"] for c in cards]
    line = [
        "Bayushi Kachiko • Inexperienced",
        "Bayushi Kachiko",
        "Bayushi Kachiko • Experienced",
        "Bayushi Kachiko • Experienced 2",
        "Bayushi Kachiko, Seven Thunder • Experienced 2CW",
        "Bayushi Kachiko • Experienced 3",
    ]
    positions = [titles.index(t) for t in line]
    assert positions == sorted(positions)


class TestPrivateDsnDetection:
    @pytest.mark.parametrize(
        "dsn",
        [
            "postgresql://localhost/yasuki",
            "postgresql://user:pass@localhost:5432/yasuki",
            "postgresql://user:pass@127.0.0.1:5432/yasuki",
            "postgresql://user:pass@db:5432/yasuki",
            "postgresql://user:pass@my-postgres:5432/yasuki",
            "postgresql://user:pass@10.0.0.5:5432/yasuki",
            "postgresql://user:pass@172.18.0.2:5432/yasuki",
            "postgresql://user:pass@192.168.1.100:5432/yasuki",
        ],
        ids=[
            "localhost",
            "localhost_with_port",
            "loopback",
            "docker_service_name",
            "docker_hyphenated",
            "rfc1918_10",
            "rfc1918_172",
            "rfc1918_192",
        ],
    )
    def test_private_hosts_detected(self, dsn):
        assert _is_private_dsn(dsn) is True

    @pytest.mark.parametrize(
        "dsn",
        [
            "postgresql://user:pass@roundhouse.proxy.rlwy.net:5432/railway",
            "postgresql://user:pass@db.railway.internal:5432/railway",
            "postgresql://user:pass@44.200.1.5:5432/yasuki",
        ],
        ids=["railway_proxy", "railway_internal", "public_ip"],
    )
    def test_public_hosts_not_private(self, dsn):
        assert _is_private_dsn(dsn) is False

    @pytest.mark.parametrize(
        "dsn, expected",
        [
            (
                "postgresql://user:s3cret@host:5432/db",
                "postgresql://user:****@host:5432/db",
            ),
            (
                "postgresql://localhost/yasuki",
                "postgresql://localhost/yasuki",
            ),
        ],
        ids=["with_password", "no_password"],
    )
    def test_mask_dsn(self, dsn, expected):
        assert mask_dsn(dsn) == expected


class TestApplySslmode:
    PUBLIC = "postgresql://user:pass@roundhouse.proxy.rlwy.net:5432/railway"

    def test_private_host_is_left_alone(self):
        dsn = "postgresql://localhost/yasuki"
        assert apply_sslmode(dsn) == dsn

    def test_an_explicit_sslmode_is_left_alone(self):
        dsn = "postgresql://user:pass@host.example.com/db?sslmode=disable"
        assert apply_sslmode(dsn) == dsn

    def test_public_host_is_forced_to_require_tls(self, monkeypatch):
        monkeypatch.delenv("YASUKI_DB_SSL_ROOT_CERT", raising=False)
        assert apply_sslmode(self.PUBLIC) == self.PUBLIC + "?sslmode=require"

    def test_existing_query_string_appends_with_ampersand(self, monkeypatch):
        monkeypatch.delenv("YASUKI_DB_SSL_ROOT_CERT", raising=False)
        dsn = self.PUBLIC + "?connect_timeout=5"
        assert apply_sslmode(dsn) == dsn + "&sslmode=require"

    def test_public_host_verifies_full_when_a_ca_bundle_is_set(self, monkeypatch):
        monkeypatch.setenv("YASUKI_DB_SSL_ROOT_CERT", "/etc/ssl/ca.pem")
        expected = self.PUBLIC + "?sslmode=verify-full&sslrootcert=/etc/ssl/ca.pem"
        assert apply_sslmode(self.PUBLIC) == expected


def test_rulebook_proxy_loads_and_builds_without_stats():
    proxies = get_rulebook_proxies()
    assert set(proxies) == set(RULEBOOK_PROXY_IDS)

    printed = build_print(proxies["imperial_favor"])
    assert type(printed) is RulebookPrint
    assert printed.name == "The Imperial Favor"
    # Side.FATE is what lets the Favor sit in a hand, which is where it is represented.
    assert printed.side is Side.FATE
    # The record and the image manifest are separate files keyed by the same id; without art the
    # proxy renders blank, and nothing else would notice.
    assert printed.image_front is not None


def test_no_card_creates_a_rulebook_proxy():
    """A rulebook proxy belongs to no creator card, which is why it cannot ride the ``card_creates``
    route the decks' own tokens use."""
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT creator_card_id FROM card_creates WHERE created_card_id = ANY(%s)",
            (list(RULEBOOK_PROXY_IDS),),
        )
        assert cur.fetchall() == []
