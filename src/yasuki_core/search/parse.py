import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import get_close_matches
from typing import get_args

from yasuki_core.search.query import (
    And,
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
    RarityIs,
    ReleaseYear,
    SearchQuery,
    SetReleased,
    Stat,
    StatIsDash,
    StatRange,
    TextField,
    TypeIs,
    all_of,
    any_of,
    implied_includes,
    negate,
    pinned_format,
)
from yasuki_core.search.vocabulary import RARITY_LADDER, Vocabulary

FIELD_ALIASES = {
    "o": "text",
    "oracle": "text",
    "title": "name",
    "t": "type",
    "c": "clan",
    "s": "set",
    "f": "force",
    "arc": "format",
    "r": "rarity",
    "a": "artist",
    "ft": "flavor",
    "side": "deck",
    "has": "is",
    "yr": "year",
    # Stat abbreviations. The single-letter namespace is taken (t/c/s/f/r/a), so every stat gets a
    # two-letter code; force keeps its established "f".
    "gold": "gold_cost",
    "gc": "gold_cost",
    "gp": "gold_production",
    "fc": "focus",
    "ch": "chi",
    "ph": "personal_honor",
    "hr": "honor_requirement",
    "province": "province_strength",
    "ps": "province_strength",
    "startinghonor": "starting_honor",
    "sh": "starting_honor",
    "fh": "starting_honor",
    "exp": "experience",
    "xp": "experience",
}

TEXT_FIELDS: dict[str, TextField] = {
    "name": "name",
    "text": "rules_text",
    "artist": "artist",
    "flavor": "flavor",
    "story": "story",
}
STATS: frozenset[Stat] = frozenset(get_args(Stat))
FLAGS: frozenset[Flag] = frozenset(get_args(Flag))
INCLUDE_CATEGORIES: frozenset[IncludeCategory] = frozenset(get_args(IncludeCategory))
NAMED_FIELDS = frozenset({"is", "type", "deck", "clan", "include"})

_TERM = re.compile(r"^([a-zA-Z_]+)(>=|<=|=>|=<|!=|>|<|:|=)(.+)$")
# A closed range such as `force:2-4`. Non-negative bounds only, so it never collides with a
# negative value like `exp:-1`.
_RANGE = re.compile(r"^(\d+)-(\d+)$")
_INTEGER = re.compile(r"^-?\d+$")


def parse_query(text: str, vocabulary: Vocabulary) -> SearchQuery:
    """
    Parse a search-box query.

    Terms side by side are ANDed, ``OR`` combines alternatives, and ``-`` or ``NOT`` negates the
    term or ``(group)`` after it. ``AND`` binds tighter than ``OR``. The words ``AND``, ``OR`` and
    ``NOT`` are operators in any case, so a phrase containing one is searched quoted. Unbalanced
    parentheses and an unclosed quote are closed at the end, and a stray ``-`` is dropped.

    Parameters
    ----------
    text : str
        The query as typed.
    vocabulary : Vocabulary
        The names that exist, which every term's value is checked against.

    Returns
    -------
    query : SearchQuery
        The parsed query. A term naming anything that does not exist adds a problem, and a query
        with problems has the predicate ``Nothing``.
    """
    parser = _Parser(tokenize(text), vocabulary)
    groups = [parser.parse_or()]
    while parser.has_tokens():
        parser.skip_unmatched_close()
        groups.append(parser.parse_or())
    return parser.finish(all_of(*groups))


def field_query(field: str, value: str, vocabulary: Vocabulary) -> SearchQuery:
    """
    Parse a single ``field:value`` term, as a form control that filters one field supplies it.

    Parameters
    ----------
    field : str
        A field name or alias, such as ``clan`` or ``format``.
    value : str
        The value, taken whole: it is not split on ``|`` or ``&``.
    vocabulary : Vocabulary
        The names that exist.
    """
    parser = _Parser([], vocabulary)
    canonical = FIELD_ALIASES.get(field.lower(), field.lower())
    return parser.finish(
        parser.lower_one(canonical, ":", value.strip(), typed=f"{field}:{value}", field=field)
    )


def tokenize(text: str) -> list[str]:
    """
    Split a query into terms and parentheses.

    Whitespace separates terms, a quoted phrase stays inside its term, and each parenthesis outside
    quotes is its own token. An unclosed quote is closed at the end of the query.
    """
    tokens: list[str] = []
    current: list[str] = []
    in_quotes = False
    for char in text:
        if char == '"':
            in_quotes = not in_quotes
            current.append(char)
        elif not in_quotes and char in "()":
            if current:
                tokens.append("".join(current))
                current = []
            tokens.append(char)
        elif not in_quotes and char.isspace():
            if current:
                tokens.append("".join(current))
                current = []
        else:
            current.append(char)
    if in_quotes:
        current.append('"')
    if current:
        tokens.append("".join(current))
    return tokens


def _split_outside_quotes(value: str, separator: str) -> list[str]:
    """Split ``value`` on ``separator`` wherever it falls outside a quoted phrase."""
    parts: list[str] = []
    current: list[str] = []
    in_quotes = False
    for char in value:
        if char == '"':
            in_quotes = not in_quotes
        if char == separator and not in_quotes:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _unquote(value: str) -> str:
    """Strip one pair of surrounding quotes and the whitespace they enclosed."""
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    return value.strip()


@dataclass(frozen=True)
class _Include:
    category: str
    typed: str


class _Parser:
    def __init__(self, tokens: list[str], vocabulary: Vocabulary):
        self.tokens = tokens
        self.position = 0
        self.vocabulary = vocabulary
        self.problems: list[str] = []

    def finish(self, root) -> SearchQuery:
        includes: set[IncludeCategory] = set()
        predicate = self._settle(root, top_level=True, includes=includes)
        problems = tuple(dict.fromkeys(self.problems))
        return SearchQuery(
            predicate=Nothing() if problems else predicate,
            includes=frozenset(includes) | implied_includes(predicate),
            active_format=pinned_format(predicate),
            problems=problems,
        )

    def _settle(self, node, *, top_level: bool, includes: set[IncludeCategory]):
        """Lift ``include:`` terms out of the tree. Only a term every match must satisfy, one
        reached through AND alone, can set a whole-query option."""
        if isinstance(node, _Include):
            if top_level:
                includes.add(node.category)
            else:
                self.problems.append(
                    f"{node.typed} applies to the whole query, not under OR or NOT"
                )
            return None
        if isinstance(node, And):
            return all_of(
                *(self._settle(c, top_level=top_level, includes=includes) for c in node.children)
            )
        if isinstance(node, Or):
            return any_of(
                *(self._settle(c, top_level=False, includes=includes) for c in node.children)
            )
        if isinstance(node, Not):
            return negate(self._settle(node.child, top_level=False, includes=includes))
        return node

    def has_tokens(self) -> bool:
        return self.position < len(self.tokens)

    def skip_unmatched_close(self) -> None:
        self.position += 1

    def _peek(self, offset: int = 0) -> str | None:
        index = self.position + offset
        return self.tokens[index] if index < len(self.tokens) else None

    def _advance(self) -> str:
        token = self.tokens[self.position]
        self.position += 1
        return token

    def parse_or(self):
        alternatives = [self._parse_and()]
        while _is_keyword(self._peek(), "OR"):
            self._advance()
            alternatives.append(self._parse_and())
        return any_of(*alternatives)

    def _parse_and(self):
        terms = []
        while (token := self._peek()) is not None and token != ")" and not _is_keyword(token, "OR"):
            if _is_keyword(token, "AND"):
                self._advance()
            elif token == "-" and self._peek(1) != "(":
                self._advance()
            else:
                terms.append(self._parse_unary())
        return all_of(*terms)

    def _parse_unary(self):
        token = self._peek()
        if token == "-" or _is_keyword(token, "NOT"):
            self._advance()
            following = self._peek()
            if following is None or following == ")":
                return None
            return negate(self._parse_unary())
        return self._parse_atom()

    def _parse_atom(self):
        token = self._advance()
        if token == "(":
            inner = self.parse_or()
            if self._peek() == ")":
                self._advance()
            return inner
        return self._lower_term(token)

    def _lower_term(self, token: str):
        if token.startswith("-") and len(token) > 1:
            return negate(self._lower_term(token[1:]))
        if token.startswith('!"'):
            name = _unquote(token[1:])
            return NameIs(name) if name else None
        if token.startswith('"'):
            phrase = _unquote(token)
            return Contains("bare", phrase) if phrase else None
        match = _TERM.match(token)
        if match is None:
            return Contains("bare", token)
        field, operator, value = match.groups()
        if operator == "!=":
            return negate(self._lower_value(field, ":", value, typed=token))
        return self._lower_value(field, operator, value, typed=token)

    def _lower_value(self, field: str, operator: str, value: str, *, typed: str):
        """Lower ``field operator value``. ``|`` between values means any of them, and ``&``
        means all of them, ``&`` binding tighter."""
        operator = {"=>": ">=", "=<": "<="}.get(operator, operator)
        canonical = FIELD_ALIASES.get(field.lower(), field.lower())
        alternatives = (
            all_of(
                *(
                    self.lower_one(canonical, operator, _unquote(part), typed=typed, field=field)
                    for part in _split_outside_quotes(alternative, "&")
                )
            )
            for alternative in _split_outside_quotes(value, "|")
        )
        return any_of(*alternatives)

    def lower_one(self, canonical: str, operator: str, value: str, *, typed: str, field: str):
        """Lower one value of one field, with no ``|`` or ``&`` left in it."""
        if not value:
            return None
        if canonical in STATS:
            return self._lower_stat(canonical, operator, value, field=field)
        if canonical == "year":
            return self._lower_year(operator, value, field=field)
        if canonical == "set":
            return self._lower_set(operator, value)
        if canonical == "format":
            return self._lower_format(operator, value)
        if canonical == "rarity":
            return self._lower_rarity(operator, value)
        if canonical not in TEXT_FIELDS and canonical not in NAMED_FIELDS:
            return self._problem(f'no field is named "{field}"')
        if operator not in (":", "="):
            return self._problem(f'{field} takes ":", not "{operator}"')
        if canonical in TEXT_FIELDS:
            return Contains(TEXT_FIELDS[canonical], value)
        return self._lower_named(canonical, value, typed=typed)

    def _lower_named(self, canonical: str, value: str, *, typed: str):
        lowered = value.lower()
        vocabulary = self.vocabulary
        match canonical:
            case "is" if lowered in FLAGS:
                return HasFlag(lowered)
            case "is" if lowered in vocabulary.keywords:
                return HasKeyword(lowered)
            case "is":
                choices = (*vocabulary.keywords, *FLAGS)
                return self._problem(
                    f'no card has the keyword "{value}"' + _closest(value, choices)
                )
            case "type" if lowered in vocabulary.card_types:
                return TypeIs(vocabulary.card_types[lowered])
            case "type":
                return self._problem(
                    f'no card type is named "{value}"' + _listed(vocabulary.card_types.values())
                )
            case "deck" if lowered in vocabulary.decks:
                return DeckIs(vocabulary.decks[lowered])
            case "deck":
                return self._problem(
                    f'no deck is named "{value}"' + _listed(vocabulary.decks.values())
                )
            case "clan" if lowered in vocabulary.clans:
                return ClanIs(vocabulary.clans[lowered])
            case "clan":
                return self._problem(
                    f'no clan is named "{value}"' + _closest(value, vocabulary.clans)
                )
            case "include" if lowered in INCLUDE_CATEGORIES:
                return _Include(lowered, typed)
            case "include":
                return self._problem(f'include: takes tokens or all, not "{value}"')
        return None

    def _lower_stat(self, stat: Stat, operator: str, value: str, *, field: str):
        if operator in (":", "=") and value == "-":
            return StatIsDash(stat)
        bounds = self._bounds(operator, value, field=field)
        return None if bounds is None else StatRange(stat, *bounds)

    def _lower_year(self, operator: str, value: str, *, field: str):
        bounds = self._bounds(operator, value, field=field)
        return None if bounds is None else ReleaseYear(*bounds)

    def _bounds(
        self, operator: str, value: str, *, field: str
    ) -> tuple[int | None, int | None] | None:
        if operator in (":", "=") and (span := _RANGE.match(value)):
            low, high = sorted((int(span.group(1)), int(span.group(2))))
            return low, high
        if not _INTEGER.match(value):
            return self._problem(f'{field} needs a number, not "{value}"')
        number = int(value)
        return {
            ":": (number, number),
            "=": (number, number),
            ">": (number + 1, None),
            ">=": (number, None),
            "<": (None, number - 1),
            "<=": (None, number),
        }[operator]

    def _lower_set(self, operator: str, value: str):
        names = self.vocabulary.sets.get(value.lower())
        if names is None:
            return self._problem(
                f'no set is named "{value}"' + _closest(value, self.vocabulary.sets)
            )
        if operator in (":", "="):
            return InSet(names)
        dated = [name for name in names if name in self.vocabulary.set_release_dates]
        if not dated:
            return self._problem(f'set "{value}" has no release date to compare against')
        return SetReleased(operator, self.vocabulary.set_release_dates[dated[0]])

    def _lower_format(self, operator: str, value: str):
        names = self.vocabulary.formats.get(value.lower())
        if names is None:
            return self._problem(
                f'no format is named "{value}"' + _closest(value, self.vocabulary.formats)
            )
        if operator in (":", "="):
            return InFormat(names)
        dated = [name for name in names if name in self.vocabulary.format_legal_from]
        if not dated:
            return self._problem(f'format "{value}" has no place on the arc timeline')
        return FormatTimeline(operator, self.vocabulary.format_legal_from[dated[0]])

    def _lower_rarity(self, operator: str, value: str):
        rarity = self.vocabulary.rarities.get(value.lower())
        if rarity is None:
            rarities = self.vocabulary.rarities.values()
            return self._problem(f'no rarity is named "{value}"' + _listed(rarities))
        if operator in (":", "="):
            return RarityIs((rarity,))
        if rarity not in RARITY_LADDER:
            return self._problem(f"{rarity} is not on the {', '.join(RARITY_LADDER)} ladder")
        rank = RARITY_LADDER.index(rarity)
        ranks = {
            ">": slice(rank + 1, None),
            ">=": slice(rank, None),
            "<": slice(None, rank),
            "<=": slice(None, rank + 1),
        }
        return RarityIs(RARITY_LADDER[ranks[operator]])

    def _problem(self, message: str) -> None:
        self.problems.append(message)
        return None


def _listed(choices: Iterable[str]) -> str:
    """Name every valid choice, for a field with few enough to read at a glance."""
    return ". Try " + ", ".join(sorted(set(choices)))


def _closest(value: str, choices: Iterable[str]) -> str:
    """Suggest the valid choices spelled most like ``value``, for a field with too many to list."""
    close = get_close_matches(value.lower(), list(choices), n=3)
    return f". Did you mean {', '.join(close)}?" if close else ""


def _is_keyword(token: str | None, word: str) -> bool:
    return token is not None and token.upper() == word
