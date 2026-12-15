import datetime
from collections.abc import Mapping
from itertools import zip_longest
from typing import NamedTuple

from yasuki_core.formats import Format
from yasuki_core.install.card_state import NEWEST_PRINTING, PrintingRule


class FormatMetadata(NamedTuple):
    arc: str | None
    block: str
    printing_rule: PrintingRule
    aliases: tuple[str, ...] = ()


ONYX_LIVES = "Onyx Lives"


def _newest_legal_in(*formats: Format, publisher: str | None = None) -> PrintingRule:
    return PrintingRule(legal_in=frozenset(formats), publisher=publisher)


# The one curated source mapping each legality format to its story arc, its Cardinal Rule 2 and the
# names a search may call it by. `arc` joins to l5r_sets.arc so the format's chronological position
# derives from the arc's earliest set release (no dates are hardcoded here); arc=None marks formats
# outside the storyline timeline. `printing_rule` is the rule that edition's rulebook gives for
# which printing of a card prevails. `block` is the single-word alias (`format:diamond`), and
# `aliases` are the other names players use: the arc's story name and its edition name. An alias may
# name more than one format, and a search for it matches all of them.
FORMAT_METADATA: dict[Format, FormatMetadata] = {
    Format.IMPERIAL: FormatMetadata(
        arc="Clan Wars",
        block="imperial",
        printing_rule=NEWEST_PRINTING,
        aliases=("Clan Wars", "Imperial Edition"),
    ),
    Format.JADE: FormatMetadata(
        arc='Hidden Emperor - "Jade"',
        block="jade",
        printing_rule=NEWEST_PRINTING,
        aliases=("Hidden Emperor", "Jade Edition"),
    ),
    Format.GOLD: FormatMetadata(
        arc='Four Winds - "Gold"',
        block="gold",
        printing_rule=NEWEST_PRINTING,
        aliases=("Four Winds", "Gold Edition"),
    ),
    Format.DIAMOND: FormatMetadata(
        arc='Rain of Blood - "Diamond"',
        block="diamond",
        printing_rule=NEWEST_PRINTING,
        aliases=("Rain of Blood", "Diamond Edition"),
    ),
    Format.LOTUS: FormatMetadata(
        arc='Age of Enlightenment - "Lotus"',
        block="lotus",
        printing_rule=NEWEST_PRINTING,
        aliases=("Age of Enlightenment", "Lotus Edition"),
    ),
    Format.SAMURAI: FormatMetadata(
        arc='Race for the Throne - "Samurai"',
        block="samurai",
        printing_rule=NEWEST_PRINTING,
        aliases=("Race for the Throne", "Samurai Edition"),
    ),
    Format.CELESTIAL: FormatMetadata(
        arc='Destroyer War - "Celestial"',
        block="celestial",
        printing_rule=NEWEST_PRINTING,
        aliases=("Destroyer War", "Celestial Edition"),
    ),
    Format.EMPEROR: FormatMetadata(
        arc='Age of Conquest - "Emperor"',
        block="emperor",
        printing_rule=_newest_legal_in(Format.EMPEROR),
        aliases=("Age of Conquest", "Emperor Edition"),
    ),
    Format.IVORY: FormatMetadata(
        arc='A Brother\'s Destiny - "Ivory"',
        block="ivory",
        printing_rule=_newest_legal_in(Format.IVORY),
        aliases=("A Brother's Destiny", "Ivory Edition"),
    ),
    Format.TWENTY_FESTIVALS: FormatMetadata(
        arc='A Brother\'s Destiny - "Ivory"',
        block="20f",
        printing_rule=_newest_legal_in(Format.IVORY),
        aliases=("A Brother's Destiny", "Twenty Festivals"),
    ),
    Format.ONYX: FormatMetadata(
        arc="Onyx Edition",
        block="onyx",
        printing_rule=_newest_legal_in(Format.ONYX, Format.SHATTERED_EMPIRE, publisher=ONYX_LIVES),
        aliases=("War of the Seals", "Onyx Edition"),
    ),
    Format.SHATTERED_EMPIRE: FormatMetadata(
        arc="Shattered Empire",
        block="shattered",
        printing_rule=_newest_legal_in(Format.ONYX, Format.SHATTERED_EMPIRE, publisher=ONYX_LIVES),
    ),
    Format.THREE_DYNASTIES: FormatMetadata(
        arc="Three Dynasties",
        block="3d",
        printing_rule=_newest_legal_in(Format.THREE_DYNASTIES, publisher=ONYX_LIVES),
    ),
    Format.MODERN: FormatMetadata(arc=None, block="modern", printing_rule=NEWEST_PRINTING),
    Format.LEGACY: FormatMetadata(arc=None, block="legacy", printing_rule=NEWEST_PRINTING),
    Format.NOT_LEGAL: FormatMetadata(arc=None, block="proxy", printing_rule=NEWEST_PRINTING),
    Format.UNRELEASED: FormatMetadata(arc=None, block="unreleased", printing_rule=NEWEST_PRINTING),
}


def arc_closes(opened: Mapping[str, datetime.date]) -> dict[str, datetime.date | None]:
    """
    The day each format's arc closes, which is the day the next arc opens.

    Parameters
    ----------
    opened : mapping of str to date
        Each arc's earliest set release. Arcs no format names are ignored.

    Returns
    -------
    dict of str to date or None
        One entry per arc in ``opened`` that a format names, in the order the arcs opened. The
        newest arc has not closed, and maps to None.
    """
    arcs = {meta.arc for meta in FORMAT_METADATA.values()}
    in_order = sorted((arc for arc in opened if arc in arcs), key=opened.__getitem__)
    return {
        arc: None if following is None else opened[following]
        for arc, following in zip_longest(in_order, in_order[1:])
    }


def search_names(name: str, meta: FormatMetadata) -> list[str]:
    """Every name a ``format:`` search accepts for the format, lowercased and without repeats."""
    return list(dict.fromkeys(n.lower() for n in (name, meta.block, *meta.aliases)))


def populate_format_metadata(cur) -> None:
    """Fill each format's metadata columns from FORMAT_METADATA and the loaded set release dates.

    ``arc``, ``block`` and ``search_names`` come from FORMAT_METADATA. ``legal_from`` is the
    earliest ``release_date`` among the arc's sets (NULL for non-arc formats), so the chronology
    stays sourced from set metadata rather than hardcoded here. Idempotent: re-running refreshes
    the columns. Requires ``l5r_sets`` to be populated first.
    """
    for name, meta in FORMAT_METADATA.items():
        cur.execute(
            "UPDATE formats SET arc = %s, block = %s, search_names = %s,"
            " legal_from = (SELECT MIN(release_date) FROM l5r_sets WHERE arc = %s)"
            " WHERE name = %s",
            (meta.arc, meta.block, search_names(name, meta), meta.arc, name),
        )
