import datetime
from pathlib import Path
from typing import NamedTuple

from yasuki_core.install.sets_to_sql import coerce_date
from yasuki_core.yaml_io import read_yaml


class DocumentEntry(NamedTuple):
    """What one document says about one card.

    ``printing_id`` names the printing the document amends, whose text is the card's wording before
    the change. ``stats`` holds only the stats the document changes.
    """

    card_id: str
    printing_id: str
    rules_text: str
    stats: dict[str, int]
    art: str | None
    notes: str | None


class Document(NamedTuple):
    """A published source that changes cards without printing them, such as an errata sheet."""

    document_id: str
    title: str
    issuer: str
    effective_date: datetime.date
    url: str | None
    entries: tuple[DocumentEntry, ...]


def read_documents(documents_dir: Path) -> list[Document]:
    """
    Read every document file in a directory, one document per YAML file.

    Parameters
    ----------
    documents_dir : path
        Directory of document files. A file's stem is its document id.

    Returns
    -------
    documents : list of Document
        The documents in file-name order. Empty when the directory holds no document file.

    Raises
    ------
    ValueError
        If a document's ``date`` is missing or unparseable.
    """
    return [_read_document(path) for path in sorted(documents_dir.glob("*.yaml"))]


def _read_document(path: Path) -> Document:
    data = read_yaml(path)
    effective_date = coerce_date(data.get("date"))
    if effective_date is None:
        raise ValueError(f"document {path.name} has a missing or unparseable date")
    return Document(
        document_id=path.stem,
        title=data["title"],
        issuer=data["issuer"],
        effective_date=effective_date,
        url=data.get("url"),
        entries=tuple(
            DocumentEntry(
                card_id=entry["card"],
                printing_id=entry["printing"],
                rules_text=entry["text"],
                stats=entry.get("stats") or {},
                art=entry.get("art"),
                notes=entry.get("notes"),
            )
            for entry in data["entries"]
        ),
    )


def validate_documents(documents: list[Document], prints: set[tuple[str, str]]) -> None:
    """
    Check that every document entry names a printing the set files hold.

    Parameters
    ----------
    documents : list of Document
        The documents from :func:`read_documents`.
    prints : set of (str, str)
        The ``(card_id, printing_id)`` of every staged printing.

    Raises
    ------
    ValueError
        If an entry names a card id no set file holds, or a printing its card does not have.
    """
    card_ids = {card_id for card_id, _ in prints}
    named = {
        (entry.card_id, entry.printing_id) for document in documents for entry in document.entries
    }
    unknown_cards = {card_id for card_id, _ in named if card_id not in card_ids}
    if unknown_cards:
        raise ValueError(f"documents name unknown card ids: {sorted(unknown_cards)}")
    unknown_prints = named.difference(prints)
    if unknown_prints:
        raise ValueError(f"documents name unknown printings: {sorted(unknown_prints)}")
