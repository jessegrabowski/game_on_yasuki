from collections.abc import Iterator
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date
from typing import Literal

from yasuki_core.search.vocabulary import PROXY_FORMAT

TextField = Literal["bare", "name", "rules_text", "artist", "flavor", "story"]
Flag = Literal["unique", "banned", "flip", "errata"]
Stat = Literal[
    "gold_cost",
    "focus",
    "force",
    "chi",
    "honor_requirement",
    "personal_honor",
    "gold_production",
    "province_strength",
    "starting_honor",
    "experience",
]
Comparison = Literal[">", ">=", "<", "<="]
IncludeCategory = Literal["tokens", "all"]


@dataclass(frozen=True)
class And:
    children: tuple["Predicate", ...]


@dataclass(frozen=True)
class Or:
    children: tuple["Predicate", ...]


@dataclass(frozen=True)
class Not:
    child: "Predicate"


@dataclass(frozen=True)
class Nothing:
    """Matched by no card. The parser makes it the whole predicate of a query with problems."""


@dataclass(frozen=True)
class Contains:
    """
    A case-insensitive substring of one of a card's text fields, as typed. ``bare`` searches the
    title, id and rules text together. ``name`` compares with accents folded on both sides, so
    ``Attache`` finds ``Attaché``.
    """

    field: TextField
    needle: str


@dataclass(frozen=True)
class NameIs:
    """The card's title, or its title with subtitle, equals ``name`` (case-insensitive)."""

    name: str


@dataclass(frozen=True)
class HasKeyword:
    """Carries ``keyword``, which is lowercased and compared case-insensitively."""

    keyword: str


@dataclass(frozen=True)
class HasFlag:
    flag: Flag


@dataclass(frozen=True)
class TypeIs:
    """Has ``card_type``, spelled as the database spells it."""

    card_type: str


@dataclass(frozen=True)
class ClanIs:
    """
    Belongs to one of ``clans``, the lowercased names of a clan and its aliases, compared
    case-insensitively. A card of the All Clans marker belongs to every clan.
    """

    clans: tuple[str, ...]


@dataclass(frozen=True)
class DeckIs:
    """Belongs to ``deck``, spelled as the database spells it."""

    deck: str


@dataclass(frozen=True)
class RarityIs:
    """Has a printing at one of ``rarities``, spelled as the database spells them."""

    rarities: tuple[str, ...]


@dataclass(frozen=True)
class StatRange:
    """Either face prints ``stat`` within the closed range; a None bound is open."""

    stat: Stat
    low: int | None
    high: int | None


@dataclass(frozen=True)
class StatIsDash:
    """The card prints a dash, not a number, for ``stat``."""

    stat: Stat


@dataclass(frozen=True)
class InSet:
    """Printed in one of ``sets``, named as the database names them."""

    sets: tuple[str, ...]


@dataclass(frozen=True)
class SetReleased:
    """Printed in a set released on the ``comparison`` side of ``release_date``."""

    comparison: Comparison
    release_date: date


@dataclass(frozen=True)
class InFormat:
    """Legal in one of ``formats``, named as the database names them."""

    formats: tuple[str, ...]


@dataclass(frozen=True)
class FormatTimeline:
    """Legal in a format that became legal on the ``comparison`` side of ``legal_from``."""

    comparison: Comparison
    legal_from: date


@dataclass(frozen=True)
class ReleaseYear:
    """Printed in a set released within the closed year range; a None bound is open."""

    low: int | None
    high: int | None


Predicate = (
    Nothing
    | And
    | Or
    | Not
    | Contains
    | NameIs
    | HasKeyword
    | HasFlag
    | TypeIs
    | ClanIs
    | DeckIs
    | RarityIs
    | StatRange
    | StatIsDash
    | InSet
    | SetReleased
    | InFormat
    | FormatTimeline
    | ReleaseYear
)


@dataclass(frozen=True)
class SearchQuery:
    """
    A parsed search: the predicate a card must satisfy and the settings that apply to the whole
    query.

    Parameters
    ----------
    predicate : instance or None
        The condition on each card, built from the predicate classes in this module. None places
        no condition.
    includes : frozenset of str
        Cards to show that a search hides by default. Proxies and cards of the Other deck are
        hidden. ``tokens`` shows the Other deck, and ``all`` shows both.
    active_format : str or None
        The format whose arc picks each card's default printing.
    problems : tuple of str
        Why the query is invalid. The parser pairs problems with a ``Nothing`` predicate.
    """

    predicate: Predicate | None = None
    includes: frozenset[IncludeCategory] = field(default_factory=frozenset)
    active_format: str | None = None
    problems: tuple[str, ...] = ()


def all_of(*predicates: Predicate | None) -> Predicate | None:
    """AND the predicates that place a condition, or None when none does."""
    return _group(And, predicates)


def any_of(*predicates: Predicate | None) -> Predicate | None:
    """OR the predicates that place a condition, or None when none does."""
    return _group(Or, predicates)


def negate(predicate: Predicate | None) -> Predicate | None:
    return None if predicate is None else Not(predicate)


def _group(
    kind: type[And] | type[Or], predicates: tuple[Predicate | None, ...]
) -> Predicate | None:
    present = tuple(predicate for predicate in predicates if predicate is not None)
    if not present:
        return None
    if len(present) == 1:
        return present[0]
    return kind(present)


def pinned_format(predicate: Predicate | None) -> str | None:
    """
    The format a query pins: the first single-format ``InFormat`` term every match satisfies, one
    reached through ``And`` alone.
    """
    return next(
        (
            term.formats[0]
            for term in _required_terms(predicate)
            if isinstance(term, InFormat) and len(term.formats) == 1
        ),
        None,
    )


def implied_includes(predicate: Predicate | None) -> frozenset[IncludeCategory]:
    """
    The hidden cards a query shows without asking: a required ``InFormat`` term naming the proxy
    format shows every card, because that format holds only hidden ones.
    """
    names_proxy_format = any(
        isinstance(term, InFormat) and PROXY_FORMAT in term.formats
        for term in _required_terms(predicate)
    )
    return frozenset({"all"}) if names_proxy_format else frozenset()


def _required_terms(predicate: Predicate | None) -> Iterator[Predicate]:
    if isinstance(predicate, And):
        for child in predicate.children:
            yield from _required_terms(child)
    elif predicate is not None:
        yield predicate


def predicate_json(predicate: Predicate | None) -> dict | None:
    """
    Encode a predicate as JSON-ready data that a backend outside Python evaluates.

    Each predicate becomes an object whose ``type`` names its class and whose other keys are its
    fields. Child predicates nest, tuples become lists and dates become ISO strings.
    """
    if predicate is None:
        return None
    encoded = {item.name: _json_value(getattr(predicate, item.name)) for item in fields(predicate)}
    return {"type": type(predicate).__name__, **encoded}


def _json_value(value):
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value):
        return predicate_json(value)
    return value


def combine(*queries: SearchQuery) -> SearchQuery:
    """
    AND several queries into one.

    The first query with an active format sets it, so a caller lists the search box before the
    dialog filters it narrows. Includes and problems accumulate.
    """
    return SearchQuery(
        predicate=all_of(*(query.predicate for query in queries)),
        includes=frozenset().union(*(query.includes for query in queries)),
        active_format=next((q.active_format for q in queries if q.active_format), None),
        problems=tuple(problem for query in queries for problem in query.problems),
    )
