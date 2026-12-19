import datetime
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, NotRequired, Required, TypedDict

import psycopg
from psycopg.types.json import Json

from yasuki_core.game_pieces.counters import ALL_COUNTERS
from yasuki_core.install.format_metadata import (
    FORMAT_METADATA,
    arc_closes,
    populate_format_metadata,
)
from yasuki_core import card_identity
from yasuki_core.card_identity import card_slug
from yasuki_core.install.card_index import LOCAL_SET_SUFFIX
from yasuki_core.install.card_state import (
    NEWEST_PRINTING,
    CardState,
    Erratum,
    Printing,
    PrintingRule,
    resolve_card_state,
)
from yasuki_core.install.documents_to_sql import Document, validate_documents
from yasuki_core.install.sets_to_sql import SetRow, coerce_date, set_slug
from yasuki_core.game_pieces.text_split import ability_keywords, split_text_box
from yasuki_core.yaml_io import read_yaml
from yasuki_core.install.utils import normalize_name

_COUNTER_KEYS = frozenset(counter.key for counter in ALL_COUNTERS)

logger = logging.getLogger(__name__)

# YAML stat field == card column name. A value that is a clean integer fills the column; a
# meaningful non-integer (a follower modifier like "+2", a variable "*") is kept under
# "<col>_raw" in extra.
STAT_FIELDS = (
    "gold_cost",
    "focus",
    "force",
    "chi",
    "honor_requirement",
    "personal_honor",
    "province_strength",
    "starting_honor",
    "gold_production",
)


def parse_collector_numbers(raw: str | None) -> list[tuple[str | None, int]]:
    """Split a collector-number string into (subset, number) pairs, in order."""
    if not raw:
        return []
    entries: list[tuple[str | None, int]] = []
    for part in (p.strip() for p in raw.split(",")):
        m = re.match(r"^([A-Za-z ]*?)\s*([0-9]+)$", part)
        if m:
            entries.append((m.group(1).strip() or None, int(m.group(2))))
    return entries


# Cards-table column order. The row _card_columns builds matches it positionally, and the INSERT is
# generated from it, so the back_card_id position the link pass writes to is derived here rather
# than hand-counted.
_CARD_COLUMN_NAMES = (
    "card_id",
    "slug",
    "name",
    "extended_title",
    "name_normalized",
    "rules_text",
    "gold_cost",
    "focus",
    "force",
    "chi",
    "honor_requirement",
    "personal_honor",
    "province_strength",
    "starting_honor",
    "gold_production",
    "back_card_id",
    "is_back",
    "is_unique",
    "is_proxy",
    "is_banned",
    "errata_text",
    "story",
    "notes",
    "extra",
    "experience",
)
_BACK_CARD_ID_COL = _CARD_COLUMN_NAMES.index("back_card_id")
_RULES_TEXT_COL = _CARD_COLUMN_NAMES.index("rules_text")
_STAT_COL = {col: _CARD_COLUMN_NAMES.index(col) for col in STAT_FIELDS}


class CardEntry(TypedDict, total=False):
    """One entry of a set file's ``cards:`` list: a single printing of a card.

    A stat is an integer, or a string such as ``"+2"`` or ``"*"`` that has no integer value.
    """

    title: Required[str]
    id: str
    subtitle: str
    text: str
    print_text: str
    flavor_text: str
    rarity: str
    back_title: str
    back_flavor: str
    artist: str
    designer: str
    collector_number: str
    publisher: str
    publisher_url: str
    errata_text: str
    story: str
    notes: str
    legal_date: str | datetime.date
    is_back: bool
    is_unique: bool
    is_proxy: bool
    is_banned: bool
    doublesided: bool
    gold_cost: int | str
    focus: int | str
    force: int | str
    chi: int | str
    honor_requirement: int | str
    personal_honor: int | str
    province_strength: int | str
    starting_honor: int | str
    gold_production: int | str
    clans: list[str]
    types: list[str]
    decks: list[str]
    keywords: list[str]
    legality: list[str]
    creates: list[str]
    grants: list[str]


class CardFile(TypedDict):
    set: str
    cards: NotRequired[list[CardEntry]]


class PrintRow(NamedTuple):
    card_id: str
    printing_id: str
    set_name: str
    subtitle: str | None
    rarity: str | None
    flavor_text: str | None
    rules_text: str | None
    back_title: str | None
    back_flavor: str | None
    artist: str | None
    designer: str | None
    collector_number_raw: str | None
    publisher: str | None
    publisher_url: str | None
    doublesided: bool
    legal_date: datetime.date | None
    title: str
    entry_text: str | None
    gold_cost: int | None
    focus: int | None
    force: int | None
    chi: int | None
    honor_requirement: int | None
    personal_honor: int | None
    province_strength: int | None
    starting_honor: int | None
    gold_production: int | None
    is_unique: bool
    story: str | None
    notes: str | None
    errata_text: str | None
    extra: Json


# The prints insert takes a PrintRow as is, so its column list follows the tuple's field order.
# The row names its set, which the insert resolves to the set's id.
_PRINT_COLUMNS = ", ".join("set_id" if field == "set_name" else field for field in PrintRow._fields)
_PRINT_VALUES = ", ".join(
    "(SELECT set_id FROM l5r_sets WHERE set_name = %s)" if field == "set_name" else "%s"
    for field in PrintRow._fields
)


class RevisionRow(NamedTuple):
    card_id: str
    revision_index: int
    effective_date: datetime.date | None
    document_id: str | None
    rules_text: str
    stats: Json
    keywords: list[str] | None
    image_path: str | None
    notes: str | None


class StagedPrinting(NamedTuple):
    printing_id: str
    entry: CardEntry


class CardStateRow(NamedTuple):
    card_id: str
    format_name: str
    printing_id: str
    rules_text: str
    gold_cost: int | None
    focus: int | None
    force: int | None
    chi: int | None
    honor_requirement: int | None
    personal_honor: int | None
    province_strength: int | None
    starting_honor: int | None
    gold_production: int | None


class AbilityRow(NamedTuple):
    card_id: str
    format_name: str
    position: int
    designators: list[str]
    keywords: list[str]
    modifiers: list[str]
    cost: str | None
    rules_text: str


class CardRevision(NamedTuple):
    revision_index: int
    effective_date: datetime.date | None
    document_id: str | None
    rules_text: str
    stats: dict[str, int]
    keywords: list[str] | None
    image_path: str | None
    notes: str | None


class Amendment(NamedTuple):
    """One document entry, resolved against the printing it names.

    ``image_path`` is the entry's render under that printing's set, and ``home_text`` and
    ``home_keywords`` are that printing's own text and keywords.
    """

    document_id: str
    effective_date: datetime.date
    rules_text: str
    stats: dict[str, int]
    keywords: list[str] | None
    image_path: str | None
    notes: str | None
    home_text: str
    home_keywords: list[str]


def build_revisions(original_text: str, amendments: list[Amendment]) -> list[CardRevision]:
    """Build a card's ordered revision list from its original rules text and its amendments.

    Revision 0 is the original text, with the keywords of the printing the oldest amendment names.
    Amendments follow sorted by effective date, so the last element is the current version.

    Parameters
    ----------
    original_text : str
        The card's rules text before any amendment.
    amendments : list of Amendment
        The amendments collected for the card, in any order. At least one.

    Returns
    -------
    revisions : list of CardRevision
        Revisions ordered oldest to newest, with the original at index 0.
    """
    ordered = sorted(amendments, key=lambda amendment: amendment.effective_date)
    original = CardRevision(
        revision_index=0,
        effective_date=None,
        document_id=None,
        rules_text=original_text,
        stats={},
        keywords=ordered[0].home_keywords,
        image_path=None,
        notes=None,
    )
    return [original] + [
        CardRevision(
            revision_index=index,
            effective_date=amendment.effective_date,
            document_id=amendment.document_id,
            rules_text=amendment.rules_text,
            stats=amendment.stats,
            keywords=amendment.keywords,
            image_path=amendment.image_path,
            notes=amendment.notes,
        )
        for index, amendment in enumerate(ordered, start=1)
    ]


def _revision_baseline(amendments: list[Amendment], fallback: str) -> str:
    """The text for revision 0: the ``home_text`` of the oldest amendment, the text on the printing
    that amendment names, so the compare diffs against the right prior wording even when that
    printing is not the card's first-seen entry. Falls back to ``fallback`` when that printing
    carries no text."""
    oldest = min(amendments, key=lambda amendment: amendment.effective_date)
    return oldest.home_text or fallback


def _amendments(
    documents: list[Document], homes: dict[tuple[str, str], tuple[str, str, list[str]]]
) -> dict[str, list[Amendment]]:
    """Group every document entry by the card it amends.

    Parameters
    ----------
    documents : list of Document
        The documents, already checked by
        :func:`~yasuki_core.install.documents_to_sql.validate_documents`.
    homes : dict of (str, str) to (str, str, list of str)
        The set slug, the text and the keywords of every staged printing, keyed
        ``(card_id, printing_id)``.

    Returns
    -------
    amendments : dict of str to list of Amendment
        Each amended card's amendments, in document order.

    Raises
    ------
    ValueError
        If an entry changes something that is not a stat column, gives a stat a value that is
        not an integer, or gives keywords that are not a list of strings.
    """
    amendments: dict[str, list[Amendment]] = {}
    for document in documents:
        for entry in document.entries:
            bad_stats = {
                stat: value
                for stat, value in entry.stats.items()
                # A YAML boolean is an int to isinstance.
                if stat not in STAT_FIELDS or type(value) is not int
            }
            if bad_stats:
                raise ValueError(
                    f"document {document.document_id} gives {entry.card_id} stat changes that are "
                    f"not integer stats: {bad_stats}"
                )
            if entry.keywords is not None and not (
                isinstance(entry.keywords, list)
                and all(isinstance(keyword, str) for keyword in entry.keywords)
            ):
                raise ValueError(
                    f"document {document.document_id} gives {entry.card_id} keywords that are not "
                    f"a list of strings: {entry.keywords!r}"
                )
            slug, home_text, home_keywords = homes[entry.card_id, entry.printing_id]
            amendments.setdefault(entry.card_id, []).append(
                Amendment(
                    document_id=document.document_id,
                    effective_date=document.effective_date,
                    rules_text=entry.rules_text,
                    stats=entry.stats,
                    keywords=entry.keywords,
                    image_path=f"sets/{slug}/{entry.art}" if entry.art else None,
                    notes=entry.notes,
                    home_text=home_text,
                    home_keywords=home_keywords,
                )
            )
    return amendments


def _format_rules(sets: dict[str, SetRow]) -> dict[str, tuple[PrintingRule, datetime.date | None]]:
    """Each format's Cardinal Rule 2 and the day its arc closes, None for a format with no arc and
    for the newest arc."""
    opened: dict[str, datetime.date] = {}
    for row in sets.values():
        if row.arc and row.release_date:
            opened[row.arc] = min(row.release_date, opened.get(row.arc, row.release_date))
    closes = arc_closes(opened)
    return {
        name: (meta.printing_rule, closes.get(meta.arc) if meta.arc else None)
        for name, meta in FORMAT_METADATA.items()
    }


def _revision_rows(card_id: str, revisions: list[CardRevision]) -> list[RevisionRow]:
    return [
        RevisionRow(
            card_id=card_id,
            revision_index=revision.revision_index,
            effective_date=revision.effective_date,
            document_id=revision.document_id,
            rules_text=revision.rules_text,
            stats=Json(revision.stats),
            keywords=revision.keywords,
            image_path=revision.image_path,
            notes=revision.notes,
        )
        for revision in revisions
    ]


def _experience_level(extended_title: str) -> int:
    """Rank a personality's experience version for ordering within a name: Inexperienced (-1), base
    (0), Experienced (1), Experienced 2 (2), ... A set-code variant (e.g. 'Experienced 2CW') shares
    its number's rank."""
    lowered = extended_title.lower()
    if "inexperienced" in lowered:
        return -1
    match = re.search(r"experienced\s*(\d*)", lowered)
    if match:
        return int(match.group(1)) if match.group(1) else 1
    return 0


def _card_columns(
    card_id: str, extended_title: str, entry: CardEntry
) -> tuple[list[Any], dict[str, str]]:
    """Build the cards-table row for an entry, plus the `extra` payload for non-integer stats."""
    title = entry["title"]
    stats, extra = _split_stats(entry)
    row = [
        card_id,
        card_slug(extended_title),
        title,
        extended_title,
        normalize_name(card_identity.subtitled_title(entry)),
        entry.get("text", "") or "",
        stats["gold_cost"],
        stats["focus"],
        stats["force"],
        stats["chi"],
        stats["honor_requirement"],
        stats["personal_honor"],
        stats["province_strength"],
        stats["starting_honor"],
        stats["gold_production"],
        None,  # back_card_id, filled in by _link_and_validate_back_faces
        bool(entry.get("is_back")),
        bool(entry.get("is_unique")),
        bool(entry.get("is_proxy")),
        bool(entry.get("is_banned")),
        entry.get("errata_text"),
        entry.get("story"),
        entry.get("notes"),
        Json(extra),
        _experience_level(extended_title),
    ]
    return row, extra


def _split_stats(entry: CardEntry) -> tuple[dict[str, int | None], dict[str, str]]:
    """Split an entry's stats into integer column values and the ``extra`` payload.

    Returns
    -------
    stats : dict of str to int or None
        Every name in ``STAT_FIELDS``, None where the entry has no integer value for it.
    extra : dict of str to str
        ``<col>_raw`` for each stat the entry gives a non-integer value.
    """
    stats: dict[str, int | None] = {}
    extra: dict[str, str] = {}
    for col in STAT_FIELDS:
        value = entry.get(col)
        if isinstance(value, int):
            stats[col] = value
        else:
            stats[col] = None
            if value is not None:
                extra[f"{col}_raw"] = str(value)
    return stats, extra


def _print_columns(entry: CardEntry, card_id: str, printing_id: str, set_name: str) -> PrintRow:
    """Build the prints-table row for one YAML entry (one printing of a card).

    ``print_text`` is this printing's own rules wording, authored only where it differs from the
    card's canonical text. When absent the column is None and readers fall back to
    ``cards.rules_text`` (the most-recent-printing + errata standard).

    The title, printed text, stats, uniqueness, story and notes are the entry's own, read from no
    other printing of the card.

    Parameters
    ----------
    entry : CardEntry
        A single card entry from a set's YAML ``cards`` list.
    card_id : str
        The card's canonical id.
    printing_id : str
        Within-card printing key (set slug, suffixed for repeats in one set).
    set_name : str
        The printing's set, which the insert resolves to its ``l5r_sets`` id.

    Returns
    -------
    row : PrintRow
        The values for the ``prints`` insert.
    """
    stats, extra = _split_stats(entry)
    return PrintRow(
        card_id=card_id,
        printing_id=printing_id,
        set_name=set_name,
        subtitle=entry.get("subtitle"),
        rarity=entry.get("rarity"),
        flavor_text=entry.get("flavor_text"),
        rules_text=entry.get("print_text"),
        back_title=entry.get("back_title"),
        back_flavor=entry.get("back_flavor"),
        artist=entry.get("artist"),
        designer=entry.get("designer"),
        collector_number_raw=entry.get("collector_number"),
        publisher=entry.get("publisher"),
        publisher_url=entry.get("publisher_url"),
        doublesided=bool(entry.get("doublesided")),
        legal_date=coerce_date(entry.get("legal_date")),
        title=entry["title"],
        entry_text=entry.get("text"),
        **stats,
        is_unique=bool(entry.get("is_unique")),
        story=entry.get("story"),
        notes=entry.get("notes"),
        errata_text=entry.get("errata_text"),
        extra=Json(extra),
    )


def _validate_creates(cards: dict[str, list[Any]], creates_links: set[tuple[str, str]]) -> None:
    """Check every `creates:` edge before inserting it. Both endpoints must be loaded cards and a
    card may not create itself. A dangling id is a curation error in the source YAML, so fail loudly
    rather than silently dropping the edge."""
    dangling = {
        cid for creator, created in creates_links for cid in (creator, created) if cid not in cards
    }
    if dangling:
        raise ValueError(f"`creates:` references unknown card ids: {sorted(dangling)}")
    self_edges = {creator for creator, created in creates_links if creator == created}
    if self_edges:
        raise ValueError(f"`creates:` has self-referential edges: {sorted(self_edges)}")


def _validate_grants(cards: dict[str, list[Any]], grants_links: set[tuple[str, str]]) -> None:
    """Check every `grants:` edge before inserting it: the creator must be a loaded card and the
    counter key must be in the catalogue, so a typo fails the load rather than a dangling FK."""
    bad_creators = {creator for creator, _ in grants_links if creator not in cards}
    if bad_creators:
        raise ValueError(f"`grants:` from unknown card ids: {sorted(bad_creators)}")
    bad_keys = {key for _, key in grants_links if key not in _COUNTER_KEYS}
    if bad_keys:
        raise ValueError(f"`grants:` references unknown counter keys: {sorted(bad_keys)}")


def _link_and_validate_back_faces(
    cards: dict[str, list[Any]], card_names: dict[str, str], back_ids: set[str]
) -> None:
    """Point each front row at its back face. Every is_back card must have a front (is_back=False)
    card of the same name. The link is derived from that shared name, so its absence is a fatal
    data error, not something to paper over."""
    front_names = {card_names[c] for c in cards if c not in back_ids}
    for back_id in back_ids:
        name = card_names[back_id]
        if name not in front_names:
            raise ValueError(
                f"Back-face card {back_id!r} ({name!r}) has no front (is_back=False) card "
                "of the same name"
            )
        front_id = back_id.removesuffix("__back")
        if front_id not in cards:
            raise ValueError(f"Back-face card {back_id!r} has no front card {front_id!r}")
        cards[front_id][_BACK_CARD_ID_COL] = back_id


def ability_rows(card_id: str, format_name: str, text: str) -> list[AbilityRow]:
    """The ``card_abilities`` rows for a card's rules text in one format, one per printed ability.

    Parameters
    ----------
    card_id : str
        The card the abilities belong to.
    format_name : str
        The format whose state of the card carries ``text``.
    text : str
        The card's rules text in that format.

    Returns
    -------
    rows : list of AbilityRow
        One row per ability, in printed order. Empty when the text prints no ability.
    """
    return [
        AbilityRow(
            card_id=card_id,
            format_name=format_name,
            position=position,
            designators=list(ability.designators),
            keywords=list(ability.keywords),
            modifiers=list(ability.modifiers),
            cost=ability.cost,
            rules_text=ability.text,
        )
        for position, ability in enumerate(split_text_box(text).abilities)
    ]


def _register_local_set(cur, set_name: str) -> None:
    """Give a local-only set its own ``l5r_sets`` row.

    Filed under a ``Local`` arc and marked digital, which keeps it out of the arc-ordered format
    lists a real set appears in.
    """
    cur.execute(
        """
        INSERT INTO l5r_sets (set_name, set_slug, arc, digital)
        VALUES (%s, %s, 'Local', TRUE)
        ON CONFLICT (set_name) DO UPDATE SET set_slug = EXCLUDED.set_slug
        """,
        (set_name, set_slug(set_name)),
    )


@dataclass
class StagedCards:
    """Every row the card tables receive, built from the YAML without touching the database."""

    cards: dict[str, list[Any]] = field(default_factory=dict)
    local_sets: list[str] = field(default_factory=list)
    clan_links: set[tuple[str, str]] = field(default_factory=set)
    type_links: set[tuple[str, str]] = field(default_factory=set)
    deck_links: set[tuple[str, str]] = field(default_factory=set)
    keywords: set[str] = field(default_factory=set)
    keyword_links: set[tuple[str, str]] = field(default_factory=set)
    inherited_links: set[tuple[str, str]] = field(default_factory=set)
    creates_links: set[tuple[str, str]] = field(default_factory=set)
    grants_links: set[tuple[str, str]] = field(default_factory=set)
    formats: set[str] = field(default_factory=set)
    legality_links: set[tuple[str, str]] = field(default_factory=set)
    print_rows: list[PrintRow] = field(default_factory=list)
    print_clan_links: set[tuple[str, str, str]] = field(default_factory=set)
    print_type_links: set[tuple[str, str, str]] = field(default_factory=set)
    print_deck_links: set[tuple[str, str, str]] = field(default_factory=set)
    print_keyword_links: set[tuple[str, str, str]] = field(default_factory=set)
    print_legality_links: set[tuple[str, str, str]] = field(default_factory=set)
    number_map: dict[tuple[str, str], list[tuple[str | None, int]]] = field(default_factory=dict)
    state_rows: list[CardStateRow] = field(default_factory=list)
    state_inherited_links: set[tuple[str, str, str]] = field(default_factory=set)
    revision_rows: list[RevisionRow] = field(default_factory=list)
    ability_table: list[AbilityRow] = field(default_factory=list)
    set_count: int = 0


def stage_cards(cards_dir: Path, sets: dict[str, SetRow], documents: list[Document]) -> StagedCards:
    """
    Build every card-table row from the per-set YAML files.

    Cards are identified by their explicit `id` or, failing that, a slug of the extended title, and
    deduplicated across the sets they appear in. Each YAML entry contributes one printing. A card
    with several printings in one set gets suffixed printing ids. A file whose set is not in
    ``sets`` is skipped, unless it is a local set, which :func:`write_cards` registers.

    A card also gets one state for each format any of its printings is legal in: the printing that
    format's Cardinal Rule 2 selects, amended by the documents dated before the format's arc
    closed. A card with no printing released before that day takes its cards row as its state.

    Parameters
    ----------
    cards_dir : path
        Directory of per-set YAML files.
    sets : dict of str to ~yasuki_core.install.sets_to_sql.SetRow
        The sets from :func:`~yasuki_core.install.sets_to_sql.read_sets`, keyed by name.
    documents : list of ~yasuki_core.install.documents_to_sql.Document
        The documents from :func:`~yasuki_core.install.documents_to_sql.read_documents`. Their
        entries become each amended card's revisions.

    Returns
    -------
    staged : StagedCards
        The rows, ready for :func:`write_cards`.

    Raises
    ------
    ValueError
        If a document entry names a card id or printing the set files lack, changes something
        that is not an integer stat, or gives keywords that are not a list of strings. Also if a
        printing is legal in a format FORMAT_METADATA does not describe.
    """
    yaml_files = sorted(cards_dir.glob("*.yaml"))
    if not yaml_files:
        raise ValueError(f"No YAML files found in {cards_dir}")

    staged = StagedCards(set_count=len(yaml_files))
    cards = staged.cards
    card_names: dict[str, str] = {}
    back_ids: set[str] = set()
    homes: dict[tuple[str, str], tuple[str, str, list[str]]] = {}

    printings: dict[str, list[Printing[StagedPrinting]]] = {}

    for yaml_file in yaml_files:
        data: CardFile = read_yaml(yaml_file)
        set_name = data["set"]
        if set_name in sets:
            slug, set_date = sets[set_name].set_slug, sets[set_name].release_date
        elif yaml_file.name.endswith(LOCAL_SET_SUFFIX):
            staged.local_sets.append(set_name)
            slug, set_date = set_slug(set_name), None
        else:
            logger.warning("Set %r not in set_info; skipping %s", set_name, yaml_file.name)
            continue

        printings_seen: dict[str, int] = {}
        for entry in data.get("cards", []):
            card_id = card_identity.card_id(entry)
            n = printings_seen.get(card_id, 0)
            printings_seen[card_id] = n + 1
            printing_id = slug if n == 0 else f"{slug}_{n + 1}"
            printings.setdefault(card_id, []).append(
                Printing(
                    released=set_date,
                    publisher=entry.get("publisher"),
                    legal_in=frozenset(entry.get("legality", [])),
                    text=entry.get("text") or "",
                    stats=_split_stats(entry)[0],
                    keywords=entry.get("keywords", []),
                    source=StagedPrinting(printing_id=printing_id, entry=entry),
                )
            )

            for fmt in entry.get("legality", []):
                staged.formats.add(fmt)
                staged.legality_links.add((card_id, fmt))

            # `creates:` (spawns a real card) and `grants:` (applies a counter) are card-level
            # but unioned across printings so they load regardless of which printing carries
            # them.
            staged.creates_links.update((card_id, tok) for tok in entry.get("creates", []))
            staged.grants_links.update((card_id, key) for key in entry.get("grants", []))

            staged.print_rows.append(_print_columns(entry, card_id, printing_id, set_name))
            homes[card_id, printing_id] = (
                slug,
                entry.get("text") or "",
                entry.get("keywords", []),
            )
            staged.number_map[(card_id, printing_id)] = parse_collector_numbers(
                entry.get("collector_number")
            )
            _stage_print_links(staged, entry, card_id, printing_id)

    validate_documents(documents, set(homes))
    amendments = _amendments(documents, homes)
    format_rules = _format_rules(sets)

    # The cards row is the card under no format: its newest printing, amended by every document.
    for card_id, card_printings in printings.items():
        card_amendments = amendments.get(card_id, [])
        errata = [
            Erratum(
                effective_date=amendment.effective_date,
                rules_text=amendment.rules_text,
                stats=amendment.stats,
                keywords=amendment.keywords,
            )
            for amendment in card_amendments
        ]
        state = resolve_card_state(
            printings=card_printings, errata=errata, rule=NEWEST_PRINTING, closes=None
        )
        assert state is not None

        entry = state.printing.source.entry
        row, _ = _card_columns(card_id, card_identity.extended_title(entry), entry)
        row[_RULES_TEXT_COL] = state.text
        for col, value in state.stats.items():
            row[_STAT_COL[col]] = value
        cards[card_id] = row

        card_names[card_id] = entry["title"]
        if entry.get("is_back"):
            back_ids.add(card_id)
        staged.clan_links.update((card_id, c) for c in entry.get("clans", []))
        staged.type_links.update((card_id, t) for t in entry.get("types", []))
        staged.deck_links.update((card_id, d) for d in entry.get("decks", []))
        for kw in state.keywords:
            staged.keywords.add(kw)
            staged.keyword_links.add((card_id, kw))

        if card_amendments:
            baseline = _revision_baseline(card_amendments, state.printing.text)
            staged.revision_rows.extend(
                _revision_rows(card_id, build_revisions(baseline, card_amendments))
            )

        _stage_card_states(
            staged,
            card_id=card_id,
            printings=card_printings,
            errata=errata,
            format_rules=format_rules,
            unformatted=state,
        )

    _link_and_validate_back_faces(cards, card_names, back_ids)
    _validate_creates(cards, staged.creates_links)
    _validate_grants(cards, staged.grants_links)

    # The CR reads a Strategy with a Political ability as a Political Strategy, so an ability's
    # keyword classifies its card. Read from the same amended text, and kept apart from the
    # printed keywords.
    for card_id, columns in cards.items():
        for kw in ability_keywords(columns[_RULES_TEXT_COL] or ""):
            staged.keywords.add(kw)
            staged.inherited_links.add((card_id, kw))

    return staged


def _stage_card_states(
    staged: StagedCards,
    *,
    card_id: str,
    printings: list[Printing[StagedPrinting]],
    errata: list[Erratum],
    format_rules: dict[str, tuple[PrintingRule, datetime.date | None]],
    unformatted: CardState[StagedPrinting],
) -> None:
    """Stage one card's state in each format a printing of it is legal in, with the abilities and
    inherited keywords of each state.

    ``unformatted`` is the card under no format, which stands in where the card has no printing
    released before a format's arc closed.
    """
    for format_name in sorted(frozenset().union(*(printing.legal_in for printing in printings))):
        if format_name not in format_rules:
            raise ValueError(
                f"{card_id} is legal in {format_name!r}, which FORMAT_METADATA does not describe"
            )
        rule, closes = format_rules[format_name]
        state = (
            resolve_card_state(printings=printings, errata=errata, rule=rule, closes=closes)
            or unformatted
        )
        selected = state.printing.source

        staged.state_rows.append(
            CardStateRow(
                card_id=card_id,
                format_name=format_name,
                printing_id=selected.printing_id,
                rules_text=state.text,
                **state.stats,
            )
        )
        staged.ability_table.extend(ability_rows(card_id, format_name, state.text))
        for kw in ability_keywords(state.text):
            if kw not in state.keywords:
                staged.keywords.add(kw)
                staged.state_inherited_links.add((card_id, format_name, kw))


def _stage_print_links(
    staged: StagedCards, entry: CardEntry, card_id: str, printing_id: str
) -> None:
    """Stage what one entry lists for its own printing, keyed ``(card_id, printing_id, value)``.

    Every keyword the entry lists also joins ``staged.keywords``, which ``print_keywords``
    references.
    """
    staged.print_clan_links.update((card_id, printing_id, c) for c in entry.get("clans", []))
    staged.print_type_links.update((card_id, printing_id, t) for t in entry.get("types", []))
    staged.print_deck_links.update((card_id, printing_id, d) for d in entry.get("decks", []))
    staged.print_legality_links.update(
        (card_id, printing_id, fmt) for fmt in entry.get("legality", [])
    )
    for kw in entry.get("keywords", []):
        staged.keywords.add(kw)
        staged.print_keyword_links.add((card_id, printing_id, kw))


def write_cards(staged: StagedCards, cur: psycopg.Cursor) -> None:
    """
    Insert staged card rows, after the sets they print in are loaded.

    Parameters
    ----------
    staged : StagedCards
        The rows from :func:`stage_cards`.
    cur : psycopg.Cursor
        Cursor inside the installer's transaction, which commits.

    Raises
    ------
    ValueError
        If a printing's set is not in ``l5r_sets``.
    """
    for set_name in staged.local_sets:
        _register_local_set(cur, set_name)
    cur.execute("SELECT set_name FROM l5r_sets")
    loaded = {set_name for (set_name,) in cur.fetchall()}
    if missing := sorted({row.set_name for row in staged.print_rows} - loaded):
        raise ValueError(f"Cards print in sets l5r_sets does not have: {', '.join(missing)}")
    _insert_all(cur, staged)
    logger.info(
        "Loaded %d cards, %d printings, %d format states, %d revisions, %d abilities from %d sets",
        len(staged.cards),
        len(staged.print_rows),
        len(staged.state_rows),
        len(staged.revision_rows),
        len(staged.ability_table),
        staged.set_count,
    )


def _insert_all(cur, staged: StagedCards) -> None:
    """Batch-insert the accumulated rows in dependency order, then resolve print numbers."""
    cur.executemany(
        "INSERT INTO formats (name) VALUES (%s) ON CONFLICT DO NOTHING",
        [(f,) for f in staged.formats],
    )
    cur.executemany(
        "INSERT INTO counters (key, name, force, chi, gold_production, province_strength, "
        "personal_honor) VALUES (%s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (key) DO UPDATE SET name = EXCLUDED.name, force = EXCLUDED.force, "
        "chi = EXCLUDED.chi, gold_production = EXCLUDED.gold_production, "
        "province_strength = EXCLUDED.province_strength, personal_honor = EXCLUDED.personal_honor",
        [
            (
                c.key,
                c.name,
                c.force,
                c.chi,
                c.gold_production,
                c.province_strength,
                c.personal_honor,
            )
            for c in ALL_COUNTERS
        ],
    )
    cur.executemany(
        "INSERT INTO keywords (keyword) VALUES (%s) ON CONFLICT DO NOTHING",
        [(k,) for k in staged.keywords],
    )
    columns = ", ".join(_CARD_COLUMN_NAMES)
    placeholders = ", ".join(["%s"] * len(_CARD_COLUMN_NAMES))
    cur.executemany(
        f"""
        INSERT INTO cards ({columns}) VALUES ({placeholders})
        ON CONFLICT (card_id) DO NOTHING
        """,
        list(staged.cards.values()),
    )
    cur.executemany(
        """
        INSERT INTO card_revisions
          (card_id, revision_index, effective_date, document_id, rules_text, stats, keywords,
           image_path, notes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (card_id, revision_index) DO NOTHING
        """,
        staged.revision_rows,
    )
    cur.executemany(
        "INSERT INTO card_clans (card_id, clan) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        list(staged.clan_links),
    )
    cur.executemany(
        "INSERT INTO card_card_types (card_id, type) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        list(staged.type_links),
    )
    cur.executemany(
        "INSERT INTO card_decks (card_id, deck) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        list(staged.deck_links),
    )
    cur.executemany(
        "INSERT INTO card_keywords (card_id, keyword, printed) VALUES (%s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        [(card_id, kw, True) for card_id, kw in staged.keyword_links]
        + [(card_id, kw, False) for card_id, kw in staged.inherited_links - staged.keyword_links],
    )
    cur.executemany(
        "INSERT INTO card_legalities (card_id, format_name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        list(staged.legality_links),
    )
    cur.executemany(
        "INSERT INTO card_creates (creator_card_id, created_card_id) VALUES (%s, %s) "
        "ON CONFLICT DO NOTHING",
        list(staged.creates_links),
    )
    cur.executemany(
        "INSERT INTO card_grants_counter (creator_card_id, counter_key) VALUES (%s, %s) "
        "ON CONFLICT DO NOTHING",
        list(staged.grants_links),
    )

    cur.executemany(
        f"""
        INSERT INTO prints ({_PRINT_COLUMNS}) VALUES ({_PRINT_VALUES})
        ON CONFLICT (card_id, printing_id) DO NOTHING
        """,
        staged.print_rows,
    )
    state_columns = ", ".join(CardStateRow._fields)
    state_values = ", ".join(["%s"] * len(CardStateRow._fields))
    cur.executemany(
        f"INSERT INTO card_states ({state_columns}) VALUES ({state_values}) ON CONFLICT DO NOTHING",
        staged.state_rows,
    )
    cur.executemany(
        "INSERT INTO card_state_inherited_keywords (card_id, format_name, keyword) "
        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        list(staged.state_inherited_links),
    )
    cur.executemany(
        "INSERT INTO card_abilities "
        "(card_id, format_name, position, designators, keywords, modifiers, cost, rules_text) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        staged.ability_table,
    )
    cur.execute("SELECT print_id, card_id, printing_id FROM prints")
    print_ids = {
        (card_id, printing_id): print_id for print_id, card_id, printing_id in cur.fetchall()
    }
    affected = [print_ids[key] for key in staged.number_map if key in print_ids]
    number_rows = [
        (print_ids[key], subset, value, position)
        for key, numbers in staged.number_map.items()
        if key in print_ids
        for position, (subset, value) in enumerate(numbers)
    ]
    # print_numbers has no natural key, so a plain insert would duplicate every row on re-run.
    # Clear these prints' numbers first so the load stays idempotent (it re-runs on each deploy).
    if affected:
        cur.execute("DELETE FROM print_numbers WHERE print_id = ANY(%s)", (affected,))
    if number_rows:
        cur.executemany(
            "INSERT INTO print_numbers (print_id, subset, number_int, position) "
            "VALUES (%s, %s, %s, %s)",
            number_rows,
        )

    for table, column, links in (
        ("print_clans", "clan", staged.print_clan_links),
        ("print_types", "type", staged.print_type_links),
        ("print_decks", "deck", staged.print_deck_links),
        ("print_keywords", "keyword", staged.print_keyword_links),
        ("print_legalities", "format_name", staged.print_legality_links),
    ):
        cur.executemany(
            f"INSERT INTO {table} (print_id, {column}) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            [(print_ids[card_id, printing_id], value) for card_id, printing_id, value in links],
        )

    # Sets are already loaded, so each format's arc and chronological legal_from can be resolved
    # now.
    populate_format_metadata(cur)
