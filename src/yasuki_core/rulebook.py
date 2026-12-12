import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cache

from yasuki_core.paths import RULEBOOKS_DIR
from yasuki_core.yaml_io import read_yaml


# The id of the chapter that lists what the book changed from the edition before it.
WHATS_NEW = "whats-new"
# Section text marks the source's cross-references as Markdown links to section ids:
# ``see [Control](#glossary-c16)``. Link text may hold a bracketed word the source prints, so one
# level of nested brackets is allowed.
LINK = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(#([a-z0-9-]+)\)")

# The images the rulebook prints inline in its text, by the token section text writes for each,
# ``:favor:``, with the label the source prints over it. The tokens are the card text's where it
# has one. Where the rulebook prints both a keyword's black silhouette and its colored disc, the
# silhouette takes the plain token and the disc adds ``_disc``.
ICONS: dict[str, str] = {
    "bow": "bow",
    "favor": "Favor",
    "fear": "Fear",
    "melee": "Melee",
    "ranged": "Ranged",
    "g0": "0 Gold",
    "g1": "1 Gold",
    "g2": "2 Gold",
    "g3": "3 Gold",
    "g4": "4 Gold",
    "g5": "5 Gold",
    "g6": "6 Gold",
    "g7": "7 Gold",
    "g8": "8 Gold",
    "g9": "9 Gold",
    "g10": "10 Gold",
    "gstar": "* Gold",
    "air": "Air",
    "air_disc": "Air",
    "earth": "Earth",
    "earth_disc": "Earth",
    "fire": "Fire",
    "fire_disc": "Fire",
    "void": "Void",
    "void_disc": "Void",
    "water": "Water",
    "water_disc": "Water",
    "jade": "Jade",
    "jade_disc": "Jade",
    "maho": "Maho",
    "maho_disc": "Maho",
    "pearl": "Pearl",
    "pearl_disc": "Pearl",
    "thunder": "Thunder",
    "thunder_disc": "Thunder",
    "shadowlands": "Shadowlands",
    "shadowlands_disc": "Shadowlands",
    "tengoku": "Tengoku",
    "tengoku_disc": "Tengoku",
    "crab": "Crab",
    "crane": "Crane",
    "dragon": "Dragon",
    "lion": "Lion",
    "phoenix": "Phoenix",
    "scorpion": "Scorpion",
    "unicorn": "Unicorn",
    "mca": "MCA",
    "unaligned": "Unaligned",
    "usagi_emao": "Usagi Emao",
}
ICON = re.compile(r":([a-z0-9_]+):")
# Text the source sets bold or italic is marked with Markdown's delimiters, each a switch: ``**``
# turns bold on or off, ``*`` italic, and ``***`` both, so ``*Example: **Open:** Bow*`` nests.
# Emphasis never runs across a link's edge. An asterisk the source prints is written ``\*``.
EMPHASIS = re.compile(r"(?<!\\)\*{1,3}")
# A list item is a paragraph opening with ``- `` or a printed number or letter, after two spaces for
# each level it is nested below the first.
LIST_ITEM = re.compile(
    r"^(?P<indent>(?:  )*)(?:-|(?P<number>\d+)\.|(?P<letter>[A-Z])\.) (?P<text>.*)$", re.S
)


def icon_label(match: re.Match[str]) -> str:
    """The bracketed label the source prints over a matched icon token, or the match unchanged."""
    label = ICONS.get(match.group(1))
    return match.group(0) if label is None else f"[{label}]"


def without_emphasis(text: str) -> str:
    """``text`` with its bold and italic marks removed and its printed asterisks unescaped."""
    return EMPHASIS.sub("", text).replace("\\*", "*")


def plain_text(text: str) -> str:
    """
    ``text`` with its links reduced to their wording, its emphasis removed and its icons reduced to
    their labels.
    """
    return ICON.sub(icon_label, without_emphasis(LINK.sub(r"\1", text)))


@dataclass(frozen=True)
class RuleSection:
    id: str
    number: str | None
    title: str
    parent: str | None
    page: int
    text: str


@dataclass(frozen=True)
class Rulebook:
    name: str
    title: str
    version: str
    status: str | None
    date: str
    sections: tuple[RuleSection, ...]


@dataclass(frozen=True)
class Revision:
    old: RuleSection
    new: RuleSection


@dataclass(frozen=True)
class RulebookChanges:
    """
    What one version of a rulebook changed from an earlier one.

    ``revised`` holds the sections both versions have whose number or wording differs. A link that
    only follows its target's new number is not a change of wording.
    """

    old: Rulebook
    new: Rulebook
    added: tuple[RuleSection, ...]
    removed: tuple[RuleSection, ...]
    revised: tuple[Revision, ...]


def available_rulebooks() -> tuple[str, ...]:
    """The names of the committed rulebooks, sorted."""
    return tuple(sorted(path.name for path in RULEBOOKS_DIR.iterdir() if path.is_dir()))


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def rulebook_versions(name: str) -> tuple[str, ...]:
    """The committed versions of rulebook ``name``, oldest first; empty if there is none."""
    return tuple(
        sorted((path.stem for path in (RULEBOOKS_DIR / name).glob("*.yaml")), key=version_key)
    )


@cache
def load_rulebook(name: str, version: str) -> Rulebook:
    """
    Read version ``version`` of the committed rulebook ``name``.

    Raises
    ------
    FileNotFoundError
        If that version of that rulebook is not committed.
    """
    document = read_yaml(RULEBOOKS_DIR / name / f"{version}.yaml")
    return Rulebook(
        name=name,
        title=document["title"],
        version=document["version"],
        status=document.get("status"),
        date=document["date"],
        sections=tuple(
            RuleSection(
                id=record["id"],
                number=record.get("number"),
                title=record["title"],
                parent=record.get("parent"),
                page=record["page"],
                text=record["text"],
            )
            for record in document["sections"]
        ),
    )


def separate_edition_changes(rulebook: Rulebook) -> tuple[Rulebook, tuple[RuleSection, ...]]:
    """
    Split ``rulebook`` into its rules and its chapter of changes from the edition before it.

    The chapter and its items keep their order. A book without the chapter comes back whole, with
    no changes.
    """
    chapter: set[str] = set()
    for section in rulebook.sections:
        if section.id == WHATS_NEW or section.parent in chapter:
            chapter.add(section.id)
    rules = tuple(section for section in rulebook.sections if section.id not in chapter)
    changes = tuple(section for section in rulebook.sections if section.id in chapter)
    return replace(rulebook, sections=rules), changes


def title_paths(sections: Sequence[RuleSection]) -> dict[str, tuple[str, ...]]:
    """Each section's title preceded by its ancestors' titles, from the top of the outline."""
    paths: dict[str, tuple[str, ...]] = {}
    for section in sections:
        parent = paths[section.parent] if section.parent is not None else ()
        paths[section.id] = (*parent, section.title)
    return paths


def compare_rulebooks(old: Rulebook, new: Rulebook) -> RulebookChanges:
    """
    Pair the sections of two versions of a rulebook by their title paths, and report the rest.

    Ids are positions in the outline: removing a rule renumbers the ones after it, so the same id
    can name different rules in two versions. Titles survive renumbering, so they are the identity,
    and a retitled section shows as one removed and one added.
    """
    unmatched: dict[tuple[str, ...], list[RuleSection]] = {}
    old_paths = title_paths(old.sections)
    for section in old.sections:
        unmatched.setdefault(old_paths[section.id], []).append(section)
    added = []
    revised = []
    new_paths = title_paths(new.sections)
    for section in new.sections:
        candidates = unmatched.get(new_paths[section.id])
        if not candidates:
            added.append(section)
            continue
        previous = candidates.pop(0)
        if previous.number != section.number or plain_text(previous.text) != plain_text(
            section.text
        ):
            revised.append(Revision(old=previous, new=section))
    left = {id(section) for sections in unmatched.values() for section in sections}
    return RulebookChanges(
        old=old,
        new=new,
        added=tuple(added),
        removed=tuple(section for section in old.sections if id(section) in left),
        revised=tuple(revised),
    )
