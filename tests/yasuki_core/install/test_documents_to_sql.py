import datetime

import pytest

from yasuki_core.install.documents_to_sql import (
    Document,
    DocumentEntry,
    read_documents,
    validate_documents,
)

_ERRATA_SHEET = """\
title: July Errata
issuer: The Rules Team
date: 2026-07-01
url: https://example.com/july-errata
entries:
- card: iron_mine
  printing: imperial_edition
  text: new wording
  stats:
    gold_cost: 3
  keywords:
  - Mine
  art: iron_mine__errata.jpg
- card: border_keep
  printing: emerald_edition
  text: other wording
"""


def test_read_documents_reads_one_document_per_file(tmp_path):
    (tmp_path / "july_errata.yaml").write_text(_ERRATA_SHEET)

    assert read_documents(tmp_path) == [
        Document(
            document_id="july_errata",
            title="July Errata",
            issuer="The Rules Team",
            effective_date=datetime.date(2026, 7, 1),
            url="https://example.com/july-errata",
            entries=(
                DocumentEntry(
                    card_id="iron_mine",
                    printing_id="imperial_edition",
                    rules_text="new wording",
                    stats={"gold_cost": 3},
                    keywords=["Mine"],
                    art="iron_mine__errata.jpg",
                    notes=None,
                ),
                DocumentEntry(
                    card_id="border_keep",
                    printing_id="emerald_edition",
                    rules_text="other wording",
                    stats={},
                    keywords=None,
                    art=None,
                    notes=None,
                ),
            ),
        )
    ]


def test_read_documents_reads_a_bare_stats_key_as_no_stat_changes(tmp_path):
    (tmp_path / "sheet.yaml").write_text(
        "title: Sheet\n"
        "issuer: The Rules Team\n"
        "date: 2026-07-01\n"
        "entries:\n"
        "- card: iron_mine\n"
        "  printing: imperial_edition\n"
        "  text: new wording\n"
        "  stats:\n"
    )

    (document,) = read_documents(tmp_path)

    assert document.entries[0].stats == {}


def test_read_documents_orders_documents_by_file_name(tmp_path):
    for stem in ("b_sheet", "a_sheet"):
        (tmp_path / f"{stem}.yaml").write_text(
            "title: Sheet\nissuer: The Rules Team\ndate: 2026-07-01\nentries: []\n"
        )

    assert [document.document_id for document in read_documents(tmp_path)] == ["a_sheet", "b_sheet"]


def test_read_documents_finds_none_where_no_directory_exists(tmp_path):
    assert read_documents(tmp_path / "documents") == []


@pytest.mark.parametrize("date_line", ["", "date: sometime in July\n"], ids=["missing", "garbled"])
def test_read_documents_refuses_a_document_without_a_usable_date(tmp_path, date_line):
    (tmp_path / "undated.yaml").write_text(
        f"title: Sheet\nissuer: The Rules Team\n{date_line}entries: []\n"
    )

    with pytest.raises(ValueError, match="undated.yaml"):
        read_documents(tmp_path)


def _document_naming(card_id: str, printing_id: str) -> Document:
    entry = DocumentEntry(
        card_id=card_id,
        printing_id=printing_id,
        rules_text="wording",
        stats={},
        keywords=None,
        art=None,
        notes=None,
    )
    return Document(
        document_id="sheet",
        title="Sheet",
        issuer="The Rules Team",
        effective_date=datetime.date(2026, 7, 1),
        url=None,
        entries=(entry,),
    )


_PRINTS = {("iron_mine", "imperial_edition"), ("iron_mine", "emerald_edition")}


def test_validate_documents_accepts_an_entry_naming_a_staged_printing():
    validate_documents([_document_naming("iron_mine", "emerald_edition")], _PRINTS)


def test_validate_documents_refuses_an_unknown_card_id():
    with pytest.raises(ValueError, match=r"unknown card ids: \['iron_mien'\]"):
        validate_documents([_document_naming("iron_mien", "imperial_edition")], _PRINTS)


def test_validate_documents_refuses_a_printing_the_card_does_not_have():
    with pytest.raises(ValueError, match="unknown printings.*jade_edition"):
        validate_documents([_document_naming("iron_mine", "jade_edition")], _PRINTS)


def test_validate_documents_refuses_a_document_naming_one_card_twice():
    once = _document_naming("iron_mine", "imperial_edition")
    twice = once._replace(
        entries=once.entries + _document_naming("iron_mine", "emerald_edition").entries
    )

    with pytest.raises(ValueError, match=r"sheet names cards more than once: \['iron_mine'\]"):
        validate_documents([twice], _PRINTS)


def test_validate_documents_accepts_two_documents_naming_the_same_card():
    earlier = _document_naming("iron_mine", "imperial_edition")
    later = earlier._replace(document_id="later_sheet")

    validate_documents([earlier, later], _PRINTS)
