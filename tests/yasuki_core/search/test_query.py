from datetime import date

from yasuki_core.search.query import (
    And,
    HasFlag,
    InFormat,
    Not,
    Or,
    SearchQuery,
    all_of,
    any_of,
    combine,
    implied_includes,
    negate,
    pinned_format,
    predicate_json,
    SetReleased,
    StatRange,
)

UNIQUE = HasFlag("unique")
BANNED = HasFlag("banned")


def test_grouping_drops_terms_that_place_no_condition():
    assert all_of(None, UNIQUE, None, BANNED) == And((UNIQUE, BANNED))
    assert any_of(UNIQUE, None) == UNIQUE
    assert all_of(None, None) is None
    assert negate(None) is None
    assert negate(UNIQUE) == Not(UNIQUE)
    assert any_of(UNIQUE, BANNED) == Or((UNIQUE, BANNED))


def test_combine_ands_predicates_and_keeps_the_first_pinned_format():
    search_box = SearchQuery(predicate=UNIQUE, active_format="Legacy", problems=("bad set",))
    dialog = SearchQuery(
        predicate=InFormat(("Modern",)),
        includes=frozenset({"tokens"}),
        active_format="Modern",
        problems=("bad clan",),
    )

    combined = combine(search_box, dialog)

    assert combined.predicate == And((UNIQUE, InFormat(("Modern",))))
    assert combined.includes == {"tokens"}
    assert combined.active_format == "Legacy"
    assert combined.problems == ("bad set", "bad clan")


def test_the_first_required_single_format_is_pinned():
    legacy, modern = InFormat(("Legacy",)), InFormat(("Modern",))
    assert pinned_format(And((UNIQUE, legacy, modern))) == "Legacy"
    assert pinned_format(Or((legacy, UNIQUE))) is None
    assert pinned_format(InFormat(("Ivory Edition", "Twenty Festivals"))) is None


def test_requiring_the_proxy_format_shows_every_card():
    proxy = InFormat(("Not Legal (Proxy)",))
    assert implied_includes(And((UNIQUE, proxy))) == {"all"}
    assert implied_includes(Not(proxy)) == frozenset()


def test_a_predicate_encodes_as_nested_json_ready_data():
    predicate = And((Not(SetReleased(">", date(2001, 6, 1))), StatRange("force", 2, None)))

    assert predicate_json(predicate) == {
        "type": "And",
        "children": [
            {
                "type": "Not",
                "child": {"type": "SetReleased", "comparison": ">", "release_date": "2001-06-01"},
            },
            {"type": "StatRange", "stat": "force", "low": 2, "high": None},
        ],
    }
    assert predicate_json(None) is None
