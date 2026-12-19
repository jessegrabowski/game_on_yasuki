import datetime
import logging
from pathlib import Path
from typing import NamedTuple

import psycopg

from yasuki_core.install.sets_to_sql import coerce_date
from yasuki_core.yaml_io import read_yaml

logger = logging.getLogger(__name__)


class DocumentEntry(NamedTuple):
    """What one document says about one card.

    ``printing_id`` names the printing the document amends, whose text is the card's wording before
    the change. ``stats`` holds only the stats the document changes. ``keywords`` is the card's
    whole keyword list after the change, or None when the document leaves the keywords alone.
    """

    card_id: str
    printing_id: str
    rules_text: str
    stats: dict[str, int]
    keywords: list[str] | None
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
                keywords=entry.get("keywords"),
                art=entry.get("art"),
                notes=entry.get("notes"),
            )
            for entry in data["entries"]
        ),
    )


def validate_documents(documents: list[Document], prints: set[tuple[str, str]]) -> None:
    """
    Check that every document entry names a printing the set files hold, once per document.

    Parameters
    ----------
    documents : list of Document
        The documents from :func:`read_documents`.
    prints : set of (str, str)
        The ``(card_id, printing_id)`` of every staged printing.

    Raises
    ------
    ValueError
        If an entry names a card id no set file holds, or a printing its card does not have, or if
        one document names the same card twice.
    """
    for document in documents:
        amended = [entry.card_id for entry in document.entries]
        repeated = {card_id for card_id in amended if amended.count(card_id) > 1}
        if repeated:
            raise ValueError(
                f"document {document.document_id} names cards more than once: {sorted(repeated)}"
            )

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


def load_documents(documents: list[Document], cur: psycopg.Cursor) -> None:
    """
    Upsert one ``documents`` row per document.

    Parameters
    ----------
    documents : list of Document
        The documents from :func:`read_documents`.
    cur : psycopg.Cursor
        Cursor inside the installer's transaction, which commits.
    """
    cur.executemany(
        """
        INSERT INTO documents (document_id, title, issuer, effective_date, url)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (document_id) DO UPDATE SET
          title = EXCLUDED.title, issuer = EXCLUDED.issuer,
          effective_date = EXCLUDED.effective_date, url = EXCLUDED.url
        """,
        [
            (
                document.document_id,
                document.title,
                document.issuer,
                document.effective_date,
                document.url,
            )
            for document in documents
        ],
    )
    logger.info("Loaded %d documents", len(documents))
