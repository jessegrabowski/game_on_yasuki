import json
import subprocess
from pathlib import Path

import pytest

from yasuki_core.database import load_search_vocabulary, query_cards_filtered, query_search_records
from yasuki_core.search.parse import parse_query
from yasuki_core.search.query import SearchQuery, predicate_json

REPO = Path(__file__).parents[2]
EVALUATOR = REPO / "src/yasuki_web/static/site/search-eval.js"
QUERIES = sorted(
    {
        case["query"]
        for case in json.loads(
            (REPO / "tests/yasuki_core/search/query_test_cases.json").read_text()
        )
    }
)
SHOW_ALL = frozenset({"all"})

# Reads the records and predicates from the file named on the command line, and prints the ids of
# the records each predicate matches.
RUNNER = f"""
import {{ readFileSync }} from 'node:fs';
import {{ matches }} from '{EVALUATOR.as_uri()}';
const {{ records, predicates }} = JSON.parse(readFileSync(process.argv[1], 'utf8'));
const found = predicates.map((p) => records.filter((r) => matches(p, r)).map((r) => r.card_id));
process.stdout.write(JSON.stringify(found));
"""

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def evaluated(tmp_path_factory) -> dict[str, set[str]]:
    vocabulary = load_search_vocabulary()
    every_card = [card["card_id"] for card in query_cards_filtered(SearchQuery(includes=SHOW_ALL))]
    payload = {
        "records": query_search_records(every_card),
        "predicates": [predicate_json(parse_query(text, vocabulary).predicate) for text in QUERIES],
    }
    path = tmp_path_factory.mktemp("search_eval") / "payload.json"
    path.write_text(json.dumps(payload))
    result = subprocess.run(
        ["node", "--input-type=module", "-e", RUNNER, str(path)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return {text: set(ids) for text, ids in zip(QUERIES, json.loads(result.stdout), strict=True)}


@pytest.mark.parametrize("text", QUERIES)
def test_the_browser_evaluator_matches_the_cards_sql_matches(evaluated, text):
    query = parse_query(text, load_search_vocabulary())
    shown = SearchQuery(predicate=query.predicate, includes=SHOW_ALL)
    assert evaluated[text] == {card["card_id"] for card in query_cards_filtered(shown)}
