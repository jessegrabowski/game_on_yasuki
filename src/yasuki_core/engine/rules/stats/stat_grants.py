from collections.abc import Callable, Iterator, Sequence
from typing import NamedTuple

from yasuki_core.engine.registrar import HandlerRegistry
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.stat_limits import (
    PROVINCE_STRENGTH_LIMITS,
    STAT_LIMITS,
    CardStatLimit,
    ProvinceStrengthLimit,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Stat
from yasuki_core.engine.table import ZoneKey
from yasuki_core.game_pieces.cards import L5RCard


# What a card in play gives a card or a Province for a stat by its own text, read off the board on
# every stat read and gone the moment the granting card leaves play. The handler decides whom it
# reaches: itself ("While opposed, Tashiko has a Force bonus..."), the Personality it hangs on
# ("This Personality has +1PH"), the Province it is attached to ("This Province has +3PS"), or any
# card the text names. ``@card_stat_grant`` records a text that gives to cards, whose handler is
# handed a card and the stat being read. ``@province_stat_grant`` records one that gives to
# Provinces, whose handler is handed a Province, since a Province's one stat is its strength. It
# returns one amount per clause of the text that gives the stat, in print order, zero for a clause
# that gives this holder nothing, and nothing at all for a holder no clause reaches: a bonus and a
# penalty from one text stay two changes, which a negation of one of them tells apart (CR, Bonuses
# and Penalties). Keyed by printed id like the other per-card registries.
CardStatGrant = Callable[[GameState, L5RCard, L5RCard, Stat], tuple[int, ...]]
ProvinceStrengthGrant = Callable[[GameState, L5RCard, ZoneKey], tuple[int, ...]]
STAT_GRANTS: HandlerRegistry[CardStatGrant] = HandlerRegistry(
    "stat grants", "already has a stat grant"
)
PROVINCE_STRENGTH_GRANTS: HandlerRegistry[ProvinceStrengthGrant] = HandlerRegistry(
    "Province strength grants", "already has a Province strength grant"
)
card_stat_grant = STAT_GRANTS.make_decorator()
province_stat_grant = PROVINCE_STRENGTH_GRANTS.make_decorator()


class Granter(NamedTuple):
    """A card in play whose text gives cards stats or limits them, with the handlers that say so.

    Attributes
    ----------
    card : L5RCard
        The card in play.
    grant : callable, optional
        Its ``@card_stat_grant`` handler under the game's ruleset, or None when it has none.
    limit : callable, optional
        Its ``@card_stat_limit`` handler under the game's ruleset, or None when it has none.
    """

    card: L5RCard
    grant: CardStatGrant | None
    limit: CardStatLimit | None


class ProvinceGranter(NamedTuple):
    """A card in play whose text gives Provinces strength or limits it, with the handlers that say
    so.

    Attributes
    ----------
    card : L5RCard
        The card in play.
    grant : callable, optional
        Its ``@province_stat_grant`` handler under the game's ruleset, or None when it has none.
    limit : callable, optional
        Its ``@province_stat_limit`` handler under the game's ruleset, or None when it has none.
    """

    card: L5RCard
    grant: ProvinceStrengthGrant | None
    limit: ProvinceStrengthLimit | None


def stat_granters(game: GameState) -> tuple[Granter, ...]:
    """The cards in play whose text gives cards stats or limits them, in play order: what every
    card's stat read asks, found once for a caller reading many stats against one board."""
    ruleset_name = game.ruleset.name
    grants = STAT_GRANTS.read_under(ruleset_name)
    limits = STAT_LIMITS.read_under(ruleset_name)
    return tuple(
        Granter(card, grants.get(printed_id), limits.get(printed_id))
        for card in game.table.battlefield.cards
        if (printed_id := card.printed_id) in grants or printed_id in limits
    )


def province_granters(game: GameState) -> tuple[ProvinceGranter, ...]:
    """The cards in play whose text gives Provinces strength or limits it, in play order."""
    ruleset_name = game.ruleset.name
    grants = PROVINCE_STRENGTH_GRANTS.read_under(ruleset_name)
    limits = PROVINCE_STRENGTH_LIMITS.read_under(ruleset_name)
    return tuple(
        ProvinceGranter(card, grants.get(printed_id), limits.get(printed_id))
        for card in game.table.battlefield.cards
        if (printed_id := card.printed_id) in grants or printed_id in limits
    )


def granted_stats(
    game: GameState,
    card: L5RCard,
    stat: Stat,
    *,
    granters: Sequence[Granter] | None = None,
) -> Iterator[tuple[L5RCard, int, int]]:
    """Each clause of a card in play's text that gives ``card`` something for ``stat`` right now:
    the granting card, the clause's place in its text, and the amount, in play order.

    Parameters
    ----------
    granters : sequence of Granter, optional
        What :func:`stat_granters` returns for this board, for a caller reading many cards against
        one board. Default None, read off the board here.
    """
    for granting, grant, _ in stat_granters(game) if granters is None else granters:
        if grant is None:
            continue
        for clause, amount in enumerate(grant(game, granting, card, stat)):
            if amount:
                yield granting, clause, amount
