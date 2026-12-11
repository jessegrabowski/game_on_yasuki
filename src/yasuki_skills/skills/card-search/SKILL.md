---
name: card-search
description: >
  Use this for the Scryfall-style query language the card API and the deck builder run on: adding or
  changing a search field, operator or keyword, the tokenizer and parser, how terms combine with and
  / or / not, and how a parsed query becomes SQL against the card database. Fires on "add a search
  field", "why does this query return nothing", "search for cards with", "the parser chokes on",
  "add an operator", and on any change under src/yasuki_core/search/. Read it before adding an
  operator, because a field usually has to be taught in two places, the parser that accepts it and
  the compiler that maps it onto a column. Every term resolves against a vocabulary read from the
  database, and a term naming nothing makes the whole query match no card and report why. The schema
  the query runs against is the card-data skill; the HTTP endpoint that serves it is play-server.
---

# The card search language

## Where it lives

- `src/yasuki_core/search/parse.py`: the tokenizer and parser, which resolves every term against the
  vocabulary and records a problem for any it cannot
- `src/yasuki_core/search/query.py`: the predicate tree a parsed query is, and `SearchQuery`
- `src/yasuki_core/search/vocabulary.py`: the names a search may use, loaded by
  `load_search_vocabulary` in `src/yasuki_core/database.py`
- `src/yasuki_core/search/compile_sql.py`: the predicate tree as SQL against the card tables
- `src/yasuki_web/static/site/search-eval.js`: the predicate tree evaluated in the browser, over the
  records `query_search_records` in `src/yasuki_core/database.py` builds
- `src/yasuki_web/cards.py`: the HTTP surface that calls it

## What it does

A query string becomes a tree of predicates, and the tree becomes SQL. The parser knows the language
and the vocabulary, the compiler knows the schema, and the tree between them names no column, so a
second backend can evaluate the same query. A new field needs a parser branch that lowers it to a
predicate and, when no existing predicate says what it means, a new predicate class with a compiler
case. `compile_predicate` raises for a predicate it has no case for, so a missed case fails loudly.

The browser is the second backend: the online deck and discard dialogs evaluate the tree in
`search-eval.js`. A new predicate class, or a renamed field of one, also needs its entry in that
file's `EVALUATORS`, a column in `query_search_records` when it reads data no record carries, and a
query in `tests/yasuki_core/search/query_test_cases.json` that exercises it. The class and field names
are the JSON `predicate_json` sends, so a renamed field the evaluator still reads matches nothing.

A term naming something that does not exist adds a problem to the `SearchQuery`, and a query with
any problem matches no card. The API returns the problems so the search box can show them.

Field names are part of the public surface: the deck builder's search box and anyone's bookmarked
query use them, so renaming one breaks saved queries.

## What checks it

- The suite, which parses and compiles a corpus of queries and asserts the rows that come back
- `tests/yasuki_web/test_search_eval.py`, which runs that corpus through the SQL and the browser
  backends over the whole card database and requires the same cards from each
- `docs-api` (pre-commit): a renamed public symbol fails the documentation build

## How it fits

`docs/design/search.md` is the reference: the grammar, every field and operator, and how a term
becomes a filter. The columns those fields map onto are the `card-data` skill, and the API endpoint
and its rate limiting are `play-server`.
