from datetime import date

import pytest

from yasuki_core.search.parse import field_query, parse_query, tokenize
from yasuki_core.search.query import (
    And,
    ClanIs,
    Contains,
    FormatTimeline,
    HasFlag,
    HasKeyword,
    InFormat,
    InSet,
    NameIs,
    Not,
    Nothing,
    Or,
    RarityIs,
    ReleaseYear,
    SetReleased,
    StatIsDash,
    StatRange,
    TypeIs,
)
from yasuki_core.search.vocabulary import Vocabulary, clan_groups, rarity_names

VOCABULARY = Vocabulary(
    card_types={"personality": "Personality", "holding": "Holding"},
    decks={"fate": "Fate", "dynasty": "Dynasty"},
    clans=clan_groups(["Crane", "Lion", "Naga"]),
    keywords=frozenset({"cavalry", "shugenja", "emerald champion", "battle maiden"}),
    rarities=rarity_names(["Common", "Uncommon", "Rare", "Fixed", "Promo", "Premium"]),
    sets={
        "imperial edition": ("Imperial Edition",),
        "ie": ("Imperial Edition",),
        "promo": ("Promo - Imperial", "Promo - Jade", "Promo - Undated"),
        "promo - undated": ("Promo - Undated",),
    },
    set_release_dates={
        "Imperial Edition": date(2001, 6, 1),
        "Promo - Imperial": date(2001, 1, 1),
        "Promo - Jade": date(2002, 1, 1),
    },
    formats={
        "legacy": ("Legacy",),
        "a brother's destiny": ("Ivory Edition", "Twenty Festivals"),
        "proxy": ("Not Legal (Proxy)",),
    },
    format_legal_from={"Ivory Edition": date(2009, 1, 1), "Twenty Festivals": date(2011, 1, 1)},
)

CAVALRY = HasKeyword("cavalry")
SHUGENJA = HasKeyword("shugenja")
CRANE = ClanIs(("crane",))


def _predicate(text: str):
    query = parse_query(text, VOCABULARY)
    assert query.problems == ()
    return query.predicate


def test_tokenize_keeps_quoted_phrases_and_splits_parentheses():
    assert tokenize('(is:"emerald champion" -doji)') == [
        "(",
        'is:"emerald champion"',
        "-doji",
        ")",
    ]


def test_tokenize_closes_an_unclosed_quote():
    assert tokenize('"doji hoturi') == ['"doji hoturi"']


@pytest.mark.parametrize(
    ("text", "predicate"),
    [
        ("", None),
        ("is:cavalry is:shugenja", And((CAVALRY, SHUGENJA))),
        ("is:cavalry AND is:shugenja", And((CAVALRY, SHUGENJA))),
        ("is:cavalry and is:shugenja", And((CAVALRY, SHUGENJA))),
        ("is:cavalry OR is:shugenja c:crane", Or((CAVALRY, And((SHUGENJA, CRANE))))),
        ("is:cavalry or is:shugenja", Or((CAVALRY, SHUGENJA))),
        ("not this day", And((Not(Contains("bare", "this")), Contains("bare", "day")))),
        ('"not this day"', Contains("bare", "not this day")),
        ("(is:cavalry OR is:shugenja) c:crane", And((Or((CAVALRY, SHUGENJA)), CRANE))),
        ("-is:cavalry", Not(CAVALRY)),
        ("NOT is:cavalry", Not(CAVALRY)),
        ("not -is:cavalry", Not(Not(CAVALRY))),
        ("-(is:cavalry OR c:crane)", Not(Or((CAVALRY, CRANE)))),
        ("is!=cavalry", Not(CAVALRY)),
        ("c!=crane|lion", Not(Or((CRANE, ClanIs(("lion",)))))),
        ("force!=3", Not(StatRange("force", 3, 3))),
        ("crane -", Contains("bare", "crane")),
        ("crane NOT", Contains("bare", "crane")),
        ("(crane", Contains("bare", "crane")),
        ("crane)", Contains("bare", "crane")),
    ],
)
def test_boolean_structure(text, predicate):
    assert _predicate(text) == predicate


@pytest.mark.parametrize(
    ("text", "predicate"),
    [
        ("is:cavalry|shugenja", Or((CAVALRY, SHUGENJA))),
        ("is:cavalry|", CAVALRY),
        ("is:cavalry|flip", Or((CAVALRY, HasFlag("flip")))),
        (
            'is:"emerald champion"&"battle maiden"',
            And(
                (
                    HasKeyword("emerald champion"),
                    HasKeyword("battle maiden"),
                )
            ),
        ),
        ("c:crane|lion", Or((CRANE, ClanIs(("lion",))))),
        ("t:personality|holding", Or((TypeIs("Personality"), TypeIs("Holding")))),
        ("force:2|3", Or((StatRange("force", 2, 2), StatRange("force", 3, 3)))),
    ],
)
def test_pipe_and_ampersand_split_every_field(text, predicate):
    assert _predicate(text) == predicate


@pytest.mark.parametrize(
    ("text", "predicate"),
    [
        ("f>3", StatRange("force", 4, None)),
        ("f>=3", StatRange("force", 3, None)),
        ("f=>3", StatRange("force", 3, None)),
        ("f<3", StatRange("force", None, 2)),
        ("f:3", StatRange("force", 3, 3)),
        ("f:4-2", StatRange("force", 2, 4)),
        ("exp:-1", StatRange("experience", -1, -1)),
        ("gc:-", StatIsDash("gold_cost")),
        ("year:2005-2006", ReleaseYear(2005, 2006)),
    ],
)
def test_numeric_terms_become_closed_ranges(text, predicate):
    assert _predicate(text) == predicate


@pytest.mark.parametrize(
    ("text", "predicate"),
    [
        ("doji", Contains("bare", "doji")),
        ('"doji hoturi"', Contains("bare", "doji hoturi")),
        ('!"Doji Hoturi"', NameIs("Doji Hoturi")),
        ("o:bow", Contains("rules_text", "bow")),
        ("ft:honor", Contains("flavor", "honor")),
        ("Battle:", Contains("bare", "Battle:")),
        ("c:akasha", ClanIs(("naga", "akasha"))),
        ("is:Unique", HasFlag("unique")),
        ("s:ie", InSet(("Imperial Edition",))),
        ("s>ie", SetReleased(">", date(2001, 6, 1))),
        ("s:promo", InSet(("Promo - Imperial", "Promo - Jade", "Promo - Undated"))),
        ("s>promo", SetReleased(">", date(2001, 1, 1))),
        ("format:legacy", InFormat(("Legacy",))),
        ("r:common", RarityIs(("Common",))),
        ("r:U", RarityIs(("Uncommon",))),
        ("r>=uncommon", RarityIs(("Uncommon", "Rare"))),
        ("r>common", RarityIs(("Uncommon", "Rare"))),
        ("r<rare", RarityIs(("Common", "Uncommon"))),
        ("r<=c", RarityIs(("Common",))),
        ("r>rare", RarityIs(())),
        ('format:"A Brother\'s Destiny"', InFormat(("Ivory Edition", "Twenty Festivals"))),
        ('format>="A Brother\'s Destiny"', FormatTimeline(">=", date(2009, 1, 1))),
    ],
)
def test_terms_resolve_against_the_vocabulary(text, predicate):
    assert _predicate(text) == predicate


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("t:foo", 'no card type is named "foo". Try Holding, Personality'),
        ("is:kenshi", 'no card has the keyword "kenshi"'),
        ("c:spider", 'no clan is named "spider"'),
        ("side:pregame", 'no deck is named "pregame". Try Dynasty, Fate'),
        ("is:cavlry", 'no card has the keyword "cavlry". Did you mean cavalry?'),
        ("c:crain", 'no clan is named "crain". Did you mean crane?'),
        ("set:xyz", 'no set is named "xyz"'),
        ('s>"promo - undated"', 'set "promo - undated" has no release date to compare against'),
        ("all:cards", 'no field is named "all"'),
        ("format:xyz", 'no format is named "xyz"'),
        ("r:p", 'no rarity is named "p". Try Common, Fixed, Premium, Promo, Rare, Uncommon'),
        (
            "r:mythic",
            'no rarity is named "mythic". Try Common, Fixed, Premium, Promo, Rare, Uncommon',
        ),
        ("r>=promo", "Promo is not on the Common, Uncommon, Rare ladder"),
        ("format>legacy", 'format "legacy" has no place on the arc timeline'),
        ("foo:bar", 'no field is named "foo"'),
        ("force>abc", 'force needs a number, not "abc"'),
        ("o>bow", 'o takes ":", not ">"'),
        ("include:everything", 'include: takes tokens or all, not "everything"'),
        (
            "c:crane OR include:tokens",
            "include:tokens applies to the whole query, not under OR or NOT",
        ),
        ("-include:all", "include:all applies to the whole query, not under OR or NOT"),
    ],
)
def test_an_unresolvable_term_is_reported_and_matches_nothing(text, problem):
    query = parse_query(text, VOCABULARY)
    assert query.problems == (problem,)
    assert query.predicate == Nothing()


def test_a_problem_is_reported_once_however_often_it_occurs():
    assert parse_query("c:crane OR include:tokens|all", VOCABULARY).problems == (
        "include:tokens|all applies to the whole query, not under OR or NOT",
    )


def test_include_sets_whole_query_visibility():
    query = parse_query("is:cavalry include:tokens include:all", VOCABULARY)
    assert query.predicate == CAVALRY
    assert query.includes == {"tokens", "all"}


def test_requiring_the_proxy_format_shows_the_cards_it_holds():
    assert parse_query("format:proxy", VOCABULARY).includes == {"all"}
    assert parse_query("format:proxy OR c:crane", VOCABULARY).includes == frozenset()


@pytest.mark.parametrize(
    ("text", "active_format"),
    [
        ("format:legacy is:cavalry", "Legacy"),
        ("format:legacy|proxy", None),
        ("format:legacy OR is:cavalry", None),
        ("-format:legacy", None),
        ('format:"A Brother\'s Destiny"', None),
        ("format:legacy format:proxy", "Legacy"),
        ("format:legacy format:legacy", "Legacy"),
    ],
)
def test_the_first_single_format_every_match_satisfies_pins_the_active_format(text, active_format):
    assert parse_query(text, VOCABULARY).active_format == active_format


def test_field_query_takes_its_value_whole():
    assert field_query("clan", "crane|lion", VOCABULARY).problems == (
        'no clan is named "crane|lion". Did you mean crane?',
    )
    assert field_query("format", "legacy", VOCABULARY).active_format == "Legacy"
