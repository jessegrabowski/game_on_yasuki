from functools import singledispatch
from typing import get_args

from yasuki_core.install.utils import normalize_name
from yasuki_core.search.query import (
    And,
    Comparison,
    ClanIs,
    Contains,
    DeckIs,
    Flag,
    FormatTimeline,
    HasFlag,
    HasKeyword,
    InFormat,
    IncludeCategory,
    InSet,
    NameIs,
    Not,
    Nothing,
    Or,
    Predicate,
    RarityIs,
    ReleaseYear,
    SearchQuery,
    SetReleased,
    Stat,
    StatIsDash,
    StatRange,
    TypeIs,
)
from yasuki_core.search.vocabulary import ALL_CLANS_MARKER

Fragment = tuple[str, list]

# Allowlists for the identifiers and operators interpolated into SQL. A lookup that misses raises,
# so nothing outside them ever reaches a query string.
_COMPARISON_SQL: dict[Comparison, str] = {op: op for op in get_args(Comparison)}
_STAT_COLUMNS: dict[Stat, str] = {stat: stat for stat in get_args(Stat)}
_FLAG_SQL: dict[Flag, str] = {
    "unique": "c.is_unique",
    "banned": "c.is_banned",
    "flip": "c.back_card_id IS NOT NULL",
    "errata": "c.errata_text IS NOT NULL",
}

# Rules text on either face, or any printing's own wording, so a reworded reprint's phrasing is
# findable even when the card's current text dropped it. Each source is its own arm of a UNION so
# every arm can use its column's trigram index, which one OR across the columns cannot.
_RULES_TEXT_ARMS = (
    "SELECT card_id FROM cards WHERE rules_text ILIKE %s ESCAPE '\\'"
    " UNION SELECT card_id FROM cards WHERE back_card_id IN"
    " (SELECT card_id FROM cards WHERE rules_text ILIKE %s ESCAPE '\\')"
    " UNION SELECT card_id FROM prints WHERE rules_text ILIKE %s ESCAPE '\\'"
)
_RULES_TEXT = f"c.card_id IN ({_RULES_TEXT_ARMS})"
# A bare word: the extended title (which carries the subtitle the name omits), the id, or the
# rules text.
_BARE_TEXT = (
    "c.card_id IN (SELECT card_id FROM cards WHERE extended_title ILIKE %s ESCAPE '\\'"
    " UNION SELECT card_id FROM cards WHERE card_id ILIKE %s ESCAPE '\\'"
    f" UNION {_RULES_TEXT_ARMS})"
)
_PRINT_TEXT_COLUMNS = {
    "artist": "artist",
    # A printing's special back (story scroll) keeps its prose in back_flavor.
    "flavor": "(COALESCE(flavor_text, '') || ' ' || COALESCE(back_flavor, ''))",
}
_PRINTED_IN_SETS = "SELECT p.card_id FROM prints p JOIN l5r_sets s ON s.set_id = p.set_id"
_LEGAL_IN_FORMATS = (
    "SELECT cl.card_id FROM card_legalities cl JOIN formats f ON f.name = cl.format_name"
)
# Every card filed under the "Other" deck (tokens, bio cards, deckbackers, ...).
_OTHER_DECK = "EXISTS (SELECT 1 FROM card_decks d WHERE d.card_id = c.card_id AND d.deck = 'Other')"


def escape_like(value: str) -> str:
    """Escape ``%`` and ``_`` wildcards for use in ILIKE patterns."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_card_filter(query: SearchQuery | None) -> Fragment:
    """
    Compile a query into a WHERE clause over ``cards c`` joined to its back face ``back``.

    Parameters
    ----------
    query : SearchQuery or None
        The search. None matches every deck card.

    Returns
    -------
    where_clause : str
        The clause, starting with ``WHERE``.
    params : list
        Positional parameters for the clause's ``%s`` placeholders.
    """
    query = query or SearchQuery()
    conditions = ["NOT c.is_back", _visibility(query.includes)]
    params: list = []
    if query.predicate is not None:
        sql, predicate_params = compile_predicate(query.predicate)
        conditions.append(sql)
        params.extend(predicate_params)
    return "WHERE " + " AND ".join(conditions), params


def _visibility(includes: frozenset[IncludeCategory]) -> str:
    if "all" in includes:
        return "TRUE"
    if "tokens" in includes:
        return f"(NOT c.is_proxy OR {_OTHER_DECK})"
    return f"(NOT c.is_proxy AND NOT {_OTHER_DECK})"


@singledispatch
def compile_predicate(predicate: Predicate) -> Fragment:
    """
    Compile a predicate into one SQL boolean expression and its positional parameters.

    A ``Not`` treats an operand that SQL evaluates to NULL as false, so negating a predicate always
    selects exactly the cards it does not.
    """
    raise TypeError(f"No SQL for {type(predicate).__name__}")


@compile_predicate.register
def compile_predicate_Nothing(predicate: Nothing) -> Fragment:
    return "FALSE", []


@compile_predicate.register
def compile_predicate_And(predicate: And) -> Fragment:
    return _join(" AND ", predicate.children)


@compile_predicate.register
def compile_predicate_Or(predicate: Or) -> Fragment:
    return _join(" OR ", predicate.children)


def _join(operator: str, children: tuple[Predicate, ...]) -> Fragment:
    compiled = [compile_predicate(child) for child in children]
    sql = operator.join(child_sql for child_sql, _ in compiled)
    return f"({sql})", [param for _, child_params in compiled for param in child_params]


@compile_predicate.register
def compile_predicate_Not(predicate: Not) -> Fragment:
    sql, params = compile_predicate(predicate.child)
    return f"NOT COALESCE({sql}, FALSE)", params


@compile_predicate.register
def compile_predicate_Contains(predicate: Contains) -> Fragment:
    pattern = f"%{escape_like(predicate.needle)}%"
    match predicate.field:
        case "bare":
            return _BARE_TEXT, [pattern] * 5
        case "name":
            # The folded name lets ASCII input find accented titles (Shime finds Shimé).
            return "c.name_normalized ILIKE %s ESCAPE '\\'", [
                f"%{escape_like(normalize_name(predicate.needle))}%"
            ]
        case "rules_text":
            return _RULES_TEXT, [pattern] * 3
        case "story":
            return "c.story ILIKE %s ESCAPE '\\'", [pattern]
        case _:
            column = _PRINT_TEXT_COLUMNS[predicate.field]
            return (
                f"c.card_id IN (SELECT card_id FROM prints WHERE {column} ILIKE %s ESCAPE '\\')",
                [pattern],
            )


@compile_predicate.register
def compile_predicate_NameIs(predicate: NameIs) -> Fragment:
    return "(lower(c.name) = lower(%s) OR c.name_normalized = %s)", [
        predicate.name,
        normalize_name(predicate.name),
    ]


@compile_predicate.register
def compile_predicate_HasKeyword(predicate: HasKeyword) -> Fragment:
    return "c.card_id IN (SELECT card_id FROM card_keywords WHERE lower(keyword) = %s)", [
        predicate.keyword
    ]


@compile_predicate.register
def compile_predicate_HasFlag(predicate: HasFlag) -> Fragment:
    return _FLAG_SQL[predicate.flag], []


@compile_predicate.register
def compile_predicate_TypeIs(predicate: TypeIs) -> Fragment:
    return "c.card_id IN (SELECT card_id FROM card_card_types WHERE type = %s::card_type)", [
        predicate.card_type
    ]


@compile_predicate.register
def compile_predicate_DeckIs(predicate: DeckIs) -> Fragment:
    return "c.card_id IN (SELECT card_id FROM card_decks WHERE deck = %s::deck_type)", [
        predicate.deck
    ]


@compile_predicate.register
def compile_predicate_ClanIs(predicate: ClanIs) -> Fragment:
    clans = [*predicate.clans, ALL_CLANS_MARKER.lower()]
    return "c.card_id IN (SELECT card_id FROM card_clans WHERE lower(clan) = ANY(%s))", [clans]


@compile_predicate.register
def compile_predicate_RarityIs(predicate: RarityIs) -> Fragment:
    return "c.card_id IN (SELECT card_id FROM prints WHERE rarity = ANY(%s))", [
        list(predicate.rarities)
    ]


@compile_predicate.register
def compile_predicate_StatRange(predicate: StatRange) -> Fragment:
    column = _STAT_COLUMNS[predicate.stat]
    faces, params = [], []
    for face in ("c", "back"):
        bounds, bound_params = _bounds(f"{face}.{column}", predicate.low, predicate.high)
        faces.append(bounds)
        params.extend(bound_params)
    return f"(({faces[0]}) OR ({faces[1]}))", params


@compile_predicate.register
def compile_predicate_StatIsDash(predicate: StatIsDash) -> Fragment:
    return f"c.{_STAT_COLUMNS[predicate.stat]} IS NULL", []


@compile_predicate.register
def compile_predicate_InSet(predicate: InSet) -> Fragment:
    return f"c.card_id IN ({_PRINTED_IN_SETS} WHERE s.set_name = ANY(%s))", [list(predicate.sets)]


@compile_predicate.register
def compile_predicate_SetReleased(predicate: SetReleased) -> Fragment:
    comparison = _COMPARISON_SQL[predicate.comparison]
    return (
        f"c.card_id IN ({_PRINTED_IN_SETS} WHERE s.release_date {comparison}"
        " (SELECT release_date FROM l5r_sets WHERE set_name = %s))",
        [predicate.reference],
    )


@compile_predicate.register
def compile_predicate_InFormat(predicate: InFormat) -> Fragment:
    return "c.card_id IN (SELECT card_id FROM card_legalities WHERE format_name = ANY(%s))", [
        list(predicate.formats)
    ]


@compile_predicate.register
def compile_predicate_FormatTimeline(predicate: FormatTimeline) -> Fragment:
    comparison = _COMPARISON_SQL[predicate.comparison]
    return (
        f"c.card_id IN ({_LEGAL_IN_FORMATS} WHERE f.legal_from {comparison}"
        " (SELECT legal_from FROM formats WHERE name = %s))",
        [predicate.reference],
    )


@compile_predicate.register
def compile_predicate_ReleaseYear(predicate: ReleaseYear) -> Fragment:
    bounds, params = _bounds("EXTRACT(YEAR FROM s.release_date)", predicate.low, predicate.high)
    return f"c.card_id IN ({_PRINTED_IN_SETS} WHERE {bounds})", params


def _bounds(expression: str, low: int | None, high: int | None) -> Fragment:
    conditions, params = [], []
    if low is not None:
        conditions.append(f"{expression} >= %s")
        params.append(low)
    if high is not None:
        conditions.append(f"{expression} <= %s")
        params.append(high)
    return " AND ".join(conditions) or "TRUE", params
