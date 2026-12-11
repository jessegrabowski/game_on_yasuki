import html
import json
import re
from functools import cache
from pathlib import Path

import pytest

from yasuki_core.database import load_search_vocabulary, query_cards_filtered
from yasuki_core.search.compile_sql import build_card_filter, compile_predicate
from yasuki_core.search.parse import parse_query
from yasuki_core.search.query import Contains, Not, Nothing, SearchQuery, StatRange

REPO = Path(__file__).parents[3]

# Each case relates a query to reference queries (or to nothing) instead of naming card ids, so it
# stays valid whatever cards the database carries, and any search backend can be held to it.
QUERY_TEST_CASES = json.loads((Path(__file__).parent / "query_test_cases.json").read_text())


def test_nothing_matches_no_card():
    clause, params = build_card_filter(SearchQuery(predicate=Nothing()))
    assert clause.endswith(" AND FALSE")
    assert params == []


def test_negation_counts_an_unknown_value_as_false():
    sql, _ = compile_predicate(Not(StatRange("force", 4, None)))
    assert sql.startswith("NOT COALESCE(")
    assert sql.endswith(", FALSE)")


def test_a_stat_range_holds_both_bounds_on_one_face():
    sql, params = compile_predicate(StatRange("force", 2, 4))
    assert sql == "((c.force >= %s AND c.force <= %s) OR (back.force >= %s AND back.force <= %s))"
    assert params == [2, 4, 2, 4]


def test_bare_text_reaches_per_print_rules_text():
    sql, params = compile_predicate(Contains("bare", "destroy"))
    assert "SELECT card_id FROM prints WHERE rules_text ILIKE" in sql
    assert params == ["%destroy%"] * 5


def test_name_search_folds_accents():
    sql, params = compile_predicate(Contains("name", "Attaché"))
    assert "c.name_normalized ILIKE" in sql
    assert params == ["%attache%"]


def test_flavor_search_reads_a_print_with_only_a_back_flavor():
    sql, _ = compile_predicate(Contains("flavor", "scroll"))
    assert "COALESCE(flavor_text, '')" in sql


def test_like_wildcards_in_a_needle_are_escaped():
    _, params = compile_predicate(Contains("story", "50%_off"))
    assert params == ["%50\\%\\_off%"]


@pytest.mark.parametrize(
    ("includes", "visibility"),
    [
        (frozenset(), "(NOT c.is_proxy AND NOT EXISTS"),
        (frozenset({"tokens"}), "(NOT c.is_proxy OR EXISTS"),
        (frozenset({"all"}), "AND TRUE"),
    ],
)
def test_includes_widen_which_cards_are_visible(includes, visibility):
    clause, _ = build_card_filter(SearchQuery(includes=includes))
    assert visibility in clause


@cache
def _matches(text: str) -> frozenset[str]:
    query = parse_query(text, load_search_vocabulary())
    return frozenset(card["card_id"] for card in query_cards_filtered(query))


def _case(case: dict):
    marks = [pytest.mark.db]
    if "broken" in case:
        marks.append(pytest.mark.xfail(reason=case["broken"], strict=True))
    return pytest.param(case, id=case["query"], marks=marks)


@pytest.mark.parametrize("case", [_case(case) for case in QUERY_TEST_CASES])
def test_query_test_case(case):
    found = _matches(case["query"])
    references = [_matches(query) for query in case.get("references", ())]
    assert all(references), "an empty reference proves nothing"
    everything = _matches("")

    match case["relation"]:
        case "empty":
            assert not found
        case "narrows":
            assert found and found < everything
        case "equals":
            assert found == references[0]
        case "within":
            assert found and found <= references[0]
        case "complements":
            assert found and found.isdisjoint(references[0])
            assert found | references[0] == everything
        case "intersection":
            assert found and found == frozenset.intersection(*references)
        case "union":
            assert found == frozenset.union(*references)
        case "extends":
            assert found > references[0]
        case _:
            pytest.fail(f"unknown relation {case['relation']!r}")


def _documented_queries() -> set[str]:
    search_page = (REPO / "docs/design/search.md").read_text()
    blocks = re.findall(r"^```[^\n]*\n(.*?)^```", search_page, re.S | re.M)
    fenced = {line.split("#")[0].strip() for block in blocks for line in block.splitlines()} - {""}
    syntax_page = (REPO / "src/yasuki_web/static/site/syntax.html").read_text()
    clickable = {html.unescape(q) for q in re.findall(r'<a class="example">(.*?)</a>', syntax_page)}
    assert fenced and clickable, "a docs page yielded no examples, so the regex no longer fits it"
    return fenced | clickable


def test_every_documented_example_is_a_query_test_case():
    assert _documented_queries() - {case["query"] for case in QUERY_TEST_CASES} == set()
