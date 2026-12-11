from typing import NamedTuple


class FormatMetadata(NamedTuple):
    arc: str | None
    block: str
    aliases: tuple[str, ...] = ()


# The one curated source mapping each legality format to its story arc and the names a search may
# call it by. `arc` joins to l5r_sets.arc so the format's chronological position derives from the
# arc's earliest set release (no dates are hardcoded here); arc=None marks formats outside the
# storyline timeline. `block` is the single-word alias (`format:diamond`), and `aliases` are the
# other names players use: the arc's story name and its edition name. An alias may name more than
# one format, and a search for it matches all of them.
FORMAT_METADATA: dict[str, FormatMetadata] = {
    "Clan Wars (Imperial)": FormatMetadata(
        "Clan Wars", "imperial", ("Clan Wars", "Imperial Edition")
    ),
    "Hidden Emperor (Jade)": FormatMetadata(
        'Hidden Emperor - "Jade"', "jade", ("Hidden Emperor", "Jade Edition")
    ),
    "Four Winds (Gold)": FormatMetadata(
        'Four Winds - "Gold"', "gold", ("Four Winds", "Gold Edition")
    ),
    "Rain of Blood (Diamond)": FormatMetadata(
        'Rain of Blood - "Diamond"', "diamond", ("Rain of Blood", "Diamond Edition")
    ),
    "Age of Enlightenment (Lotus)": FormatMetadata(
        'Age of Enlightenment - "Lotus"', "lotus", ("Age of Enlightenment", "Lotus Edition")
    ),
    "Race for the Throne (Samurai)": FormatMetadata(
        'Race for the Throne - "Samurai"', "samurai", ("Race for the Throne", "Samurai Edition")
    ),
    "Destroyer War (Celestial)": FormatMetadata(
        'Destroyer War - "Celestial"', "celestial", ("Destroyer War", "Celestial Edition")
    ),
    "Age of Conquest (Emperor)": FormatMetadata(
        'Age of Conquest - "Emperor"', "emperor", ("Age of Conquest", "Emperor Edition")
    ),
    "A Brother's Destiny (Ivory Edition)": FormatMetadata(
        'A Brother\'s Destiny - "Ivory"', "ivory", ("A Brother's Destiny", "Ivory Edition")
    ),
    "A Brother's Destiny (Twenty Festivals)": FormatMetadata(
        'A Brother\'s Destiny - "Ivory"', "20f", ("A Brother's Destiny", "Twenty Festivals")
    ),
    "War of the Seals (Onyx Edition)": FormatMetadata(
        "Onyx Edition", "onyx", ("War of the Seals", "Onyx Edition")
    ),
    "Shattered Empire": FormatMetadata("Shattered Empire", "shattered"),
    "Three Dynasties": FormatMetadata("Three Dynasties", "3d"),
    "Modern": FormatMetadata(None, "modern"),
    "Legacy": FormatMetadata(None, "legacy"),
    "Not Legal (Proxy)": FormatMetadata(None, "proxy"),
    "Unreleased": FormatMetadata(None, "unreleased"),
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
