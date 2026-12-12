import pytest

from yasuki_core.paths import DATABASE_DIR, RULEBOOK_ICONS_DIR
from yasuki_core.rulebook import (
    ICON,
    ICONS,
    LINK,
    Rulebook,
    RuleSection,
    available_rulebooks,
    compare_rulebooks,
    load_rulebook,
    plain_text,
    rulebook_versions,
    separate_edition_changes,
    version_key,
)


def section(id, title, parent=None, number=None, text=""):
    return RuleSection(id=id, number=number, title=title, parent=parent, page=1, text=text)


def rulebook(version, *sections):
    return Rulebook(
        name="test", title="Rules", version=version, status=None, date="", sections=sections
    )


def test_plain_text_keeps_link_wording_drops_emphasis_and_labels_icons():
    text = "see [Control](#glossary-c16) or [Rulebook Favor Open :favor:](#xi-3-1-4); Open::bow::"

    assert LINK.findall(text) == [
        ("Control", "glossary-c16"),
        ("Rulebook Favor Open :favor:", "xi-3-1-4"),
    ]
    assert plain_text(text) == "see Control or Rulebook Favor Open [Favor]; Open:[bow]:"
    assert plain_text(":fire_disc: :fire: and :not_an_icon:") == "[Fire] [Fire] and :not_an_icon:"
    assert plain_text("*Example: **Open:** a 3\\*F bonus*") == "Example: Open: a 3*F bonus"


def test_every_icon_in_a_committed_version_has_an_image():
    images = {path.stem for path in RULEBOOK_ICONS_DIR.glob("*.webp")}
    for version in rulebook_versions("three_dynasties"):
        book = load_rulebook("three_dynasties", version)
        text = " ".join(f"{section.title} {section.text}" for section in book.sections)

        assert set(ICON.findall(text)) <= set(ICONS)
    assert images == set(ICONS)


@pytest.mark.parametrize(
    "set_file", sorted((DATABASE_DIR / "sets").glob("*.yaml")), ids=lambda path: path.stem
)
def test_every_icon_in_card_text_has_an_image(set_file):
    assert set(ICON.findall(set_file.read_text(encoding="utf-8"))) <= set(ICONS)


def test_every_committed_version_links_only_to_its_own_sections():
    assert "three_dynasties" in available_rulebooks()
    for version in rulebook_versions("three_dynasties"):
        book = load_rulebook("three_dynasties", version)
        ids = {section.id for section in book.sections}
        targets = {target for section in book.sections for _, target in LINK.findall(section.text)}

        assert book.version == version
        assert targets <= ids
        assert {section.parent for section in book.sections} - {None} <= ids


def test_versions_sort_by_number_and_unknown_ones_are_not_found():
    assert sorted(["0.10", "1.0", "0.9"], key=version_key) == ["0.9", "0.10", "1.0"]
    assert rulebook_versions("no_such_rulebook") == ()
    with pytest.raises(FileNotFoundError):
        load_rulebook("three_dynasties", "0.0")


def test_sections_pair_across_versions_by_title_when_removal_renumbers_them():
    chapter = section("ch-vii", "Actions", number="VII")
    old = rulebook(
        "0.7",
        chapter,
        section("vii-1", "Interrupt", "ch-vii", "VII.1", "Gone."),
        section("vii-2", "Reaction", "ch-vii", "VII.2", "See [Interrupt](#vii-1)."),
        section("vii-3", "Sequence", "ch-vii", "VII.3", "Steps."),
    )
    new = rulebook(
        "0.8",
        chapter,
        section("vii-1", "Reaction", "ch-vii", "VII.1", "See [Interrupt](#vii-1)."),
        section("vii-2", "Sequence", "ch-vii", "VII.2", "New steps."),
        section("vii-3", "Responses", "ch-vii", "VII.3", "Added."),
    )

    changes = compare_rulebooks(old, new)

    assert [section.title for section in changes.removed] == ["Interrupt"]
    assert [section.title for section in changes.added] == ["Responses"]
    assert [(r.old.id, r.new.id) for r in changes.revised] == [
        ("vii-2", "vii-1"),
        ("vii-3", "vii-2"),
    ]


def test_edition_changes_come_apart_from_the_rules_with_their_items():
    book = rulebook(
        "0.8",
        section("whats-new", "Changes from Onyx"),
        section("whats-new-reactions", "Reactions", "whats-new"),
        section("ch-i", "Cardinal Rules", number="I"),
        section("i-1", "Cardinal Rule 1", "ch-i", "I.1"),
    )

    rules, changes = separate_edition_changes(book)
    whole, none = separate_edition_changes(rules)

    assert [section.id for section in rules.sections] == ["ch-i", "i-1"]
    assert [section.id for section in changes] == ["whats-new", "whats-new-reactions"]
    assert (whole, none) == (rules, ())
