import datetime
from collections.abc import Mapping, Sequence
from typing import NamedTuple


class PrintingRule(NamedTuple):
    """Which of a card's printings a format follows (CR, Cardinal Rule 2).

    The newest printing legal in one of ``legal_in`` prevails, counting only ``publisher``'s
    printings when one is named. A card with no such printing follows its newest printing, and so
    does every card when ``legal_in`` is empty.
    """

    legal_in: frozenset[str]
    publisher: str | None


NEWEST_PRINTING = PrintingRule(legal_in=frozenset(), publisher=None)


class Printing[T](NamedTuple):
    """One printing of a card, with ``source`` the record it was read from."""

    released: datetime.date | None
    publisher: str | None
    legal_in: frozenset[str]
    text: str
    stats: Mapping[str, int | None]
    keywords: Sequence[str]
    source: T


class Erratum(NamedTuple):
    """One document entry amending a card: its new text, the stats it changes, and the card's
    whole keyword list when it changes that, else None."""

    effective_date: datetime.date
    rules_text: str
    stats: Mapping[str, int]
    keywords: Sequence[str] | None


class CardState[T](NamedTuple):
    """A card as a format reads it: the printing it follows, and that printing's text, stats and
    keywords after errata."""

    printing: Printing[T]
    text: str
    stats: dict[str, int | None]
    keywords: tuple[str, ...]


def select_printing[T](
    *, printings: Sequence[Printing[T]], rule: PrintingRule, closes: datetime.date | None
) -> Printing[T] | None:
    """
    The printing of a card that a format follows.

    Parameters
    ----------
    printings : sequence of Printing
        Every printing of one card. An undated printing counts as the oldest, and of two printings
        released the same day the earlier in the sequence prevails.
    rule : PrintingRule
        The format's Cardinal Rule 2.
    closes : date or None
        The day the format's arc closes. A printing released on or after it is not considered.
        None considers every printing.

    Returns
    -------
    Printing or None
        The prevailing printing, or None when the card has no printing before ``closes``.
    """
    in_window = [
        printing
        for printing in printings
        if closes is None or printing.released is None or printing.released < closes
    ]
    preferred = [
        printing
        for printing in in_window
        if printing.legal_in & rule.legal_in and rule.publisher in (None, printing.publisher)
    ]
    return max(
        preferred or in_window,
        key=lambda printing: printing.released or datetime.date.min,
        default=None,
    )


def resolve_card_state[T](
    *,
    printings: Sequence[Printing[T]],
    errata: Sequence[Erratum],
    rule: PrintingRule,
    closes: datetime.date | None,
) -> CardState[T] | None:
    """
    A card's state in a format: the printing the format follows, amended by the errata in force.

    The newest erratum in force gives the text. Stat changes accumulate in date order, so a stat an
    earlier erratum changed holds until a later one changes it again. The newest erratum in force
    that lists keywords gives the whole keyword list.

    Parameters
    ----------
    printings : sequence of Printing
        Every printing of one card, as :func:`select_printing` takes them.
    errata : sequence of Erratum
        Every erratum issued for the card, in any order.
    rule : PrintingRule
        The format's Cardinal Rule 2.
    closes : date or None
        The day the format's arc closes. A printing released, or an erratum dated, on or after it
        is not considered. None considers everything.

    Returns
    -------
    CardState or None
        The card's state, or None when the card has no printing before ``closes``.
    """
    printing = select_printing(printings=printings, rule=rule, closes=closes)
    if printing is None:
        return None

    in_force = sorted(
        (erratum for erratum in errata if closes is None or erratum.effective_date < closes),
        key=lambda erratum: erratum.effective_date,
    )
    stats = dict(printing.stats)
    keywords = printing.keywords
    for erratum in in_force:
        stats.update(erratum.stats)
        if erratum.keywords is not None:
            keywords = erratum.keywords

    return CardState(
        printing=printing,
        text=in_force[-1].rules_text if in_force else printing.text,
        stats=stats,
        keywords=tuple(keywords),
    )
