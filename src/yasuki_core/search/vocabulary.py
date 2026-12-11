from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

ALL_CLANS_MARKER = "All Clans"
PROXY_FORMAT = "Not Legal (Proxy)"
# The rarities that rank one another, scarcest last. Fixed, Promo and Premium say how a card was
# distributed, so they have no place on it.
RARITY_LADDER = ("Common", "Uncommon", "Rare")

# Clans L5R renamed over its history, and short names a search may use. A filter on any name in a
# group matches the whole group, and the first name is the one the deck-builder dropdown shows.
CLAN_ALIAS_GROUPS = (
    ("Naga", "Akasha"),
    ("Minor Clan Alliance", "MCA", "Minor"),
    (ALL_CLANS_MARKER, "All"),
)
CLAN_CANONICAL = {name.lower(): group[0] for group in CLAN_ALIAS_GROUPS for name in group[1:]}


@dataclass(frozen=True)
class Vocabulary:
    """
    The names a search may use, read from the card database, so that a term naming something that
    does not exist is reported to the searcher.

    Every key is lowercased.

    Parameters
    ----------
    card_types : mapping of str to str
        Card type to its database spelling.
    decks : mapping of str to str
        Deck to its database spelling.
    clans : mapping of str to tuple of str
        Clan, or any name in its alias group, to the lowercased names of the whole group.
    keywords : frozenset of str
        Every keyword a card carries.
    rarities : mapping of str to str
        Rarity, or a first letter only one rarity starts with, to its database spelling.
    sets : mapping of str to tuple of str
        Set name or code to the names of the sets it names, earliest release first. Several sets
        share a code.
    set_release_dates : mapping of str to date
        Set name to its release date, for every dated set, which a ``set>`` comparison can
        reference.
    formats : mapping of str to tuple of str
        Any name a format answers to, to the formats it names, earliest on the arc timeline first.
    format_legal_from : mapping of str to date
        Format name to the date it became legal, for every format on the arc timeline, which a
        ``format>`` comparison can reference.
    """

    card_types: Mapping[str, str]
    decks: Mapping[str, str]
    clans: Mapping[str, tuple[str, ...]]
    keywords: frozenset[str]
    rarities: Mapping[str, str]
    sets: Mapping[str, tuple[str, ...]]
    set_release_dates: Mapping[str, date]
    formats: Mapping[str, tuple[str, ...]]
    format_legal_from: Mapping[str, date]


def clan_groups(clans: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """
    Map every clan, and every alias of one, to the lowercased names of its alias group.

    Parameters
    ----------
    clans : iterable of str
        The clans cards carry.
    """
    groups: dict[str, tuple[str, ...]] = {clan.lower(): (clan.lower(),) for clan in clans}
    for group in CLAN_ALIAS_GROUPS:
        names = tuple(name.lower() for name in group)
        if any(name in groups for name in names):
            groups.update(dict.fromkeys(names, names))
    return groups


def rarity_names(rarities: Iterable[str]) -> dict[str, str]:
    """
    Map every rarity, and every first letter only one rarity starts with, to the rarity.

    Parameters
    ----------
    rarities : iterable of str
        The rarities printings carry, as the database spells them.
    """
    names = {rarity.lower(): rarity for rarity in rarities}
    by_letter: dict[str, list[str]] = {}
    for rarity in names.values():
        by_letter.setdefault(rarity[0].lower(), []).append(rarity)
    shorthands = {letter: found[0] for letter, found in by_letter.items() if len(found) == 1}
    return shorthands | names
