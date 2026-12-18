from collections.abc import Sequence

from yasuki_core.engine.rules.vocabulary.modifiers import Stat
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.calculation import effective_stat
from yasuki_core.engine.rules.stats.stat_grants import Granter, ProvinceGranter
from yasuki_core.engine.table import ZoneKey
from yasuki_core.game_pieces.cards import L5RCard


def effective_force(game: GameState, card: L5RCard) -> int:
    """``card``'s Force right now, counters and granted modifiers included."""
    return effective_stat(game, card, Stat.FORCE)


def effective_chi(
    game: GameState, card: L5RCard, *, granters: Sequence[Granter] | None = None
) -> int:
    """``card``'s Chi right now, counters and granted modifiers included. Zero is a meaningful
    answer for a Personality rather than merely a floor: the Chi Death Rule destroys one whose Chi
    is ever zero.

    Parameters
    ----------
    granters : sequence of Granter, optional
        The board's :func:`~.stat_granters`, for a caller reading many cards against one board.
        Default None, read off the board here.
    """
    return effective_stat(game, card, Stat.CHI, granters=granters)


def effective_personal_honor(game: GameState, card: L5RCard) -> int:
    """``card``'s Personal Honor right now, what Proclaiming him gains, and what an effect reading
    his honor sees. The +1PH and +2PH counters carry their delta here."""
    return effective_stat(game, card, Stat.PERSONAL_HONOR)


def effective_weapon_limit(game: GameState, card: L5RCard) -> int:
    """How many Weapon Items may be attached to ``card`` (CR, Weapon). One by default, two for a
    Kensai, and whatever a card's own modifiers make it."""
    return effective_stat(game, card, Stat.WEAPON_LIMIT)


def effective_province_strength(
    game: GameState,
    province: ZoneKey,
    *,
    granters: Sequence[Granter] | None = None,
    province_granters: Sequence[ProvinceGranter] | None = None,
) -> int:
    """How strong ``province`` is right now: the strength its owner's Stronghold has, with the
    counters on the slot, what the text of the cards in play gives it and the recorded modifiers on
    it.

    Parameters
    ----------
    granters : sequence of Granter, optional
        The board's :func:`~.stat_granters`, for a caller reading many Provinces against one board.
        Default None, read off the board here.
    province_granters : sequence of ProvinceGranter, optional
        The board's :func:`~.province_granters`, for the same caller. Default None, read off the
        board here.
    """
    return effective_stat(
        game,
        province,
        Stat.PROVINCE_STRENGTH,
        granters=granters,
        province_granters=province_granters,
    )
