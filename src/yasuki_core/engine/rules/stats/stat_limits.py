from collections.abc import Callable
from typing import NamedTuple

from yasuki_core.engine.registrar import HandlerRegistry
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.vocabulary.modifiers import Stat
from yasuki_core.engine.table import ZoneKey
from yasuki_core.game_pieces.cards import L5RCard


class Limits(NamedTuple):
    """The minimum and the maximum a card's text puts on a stat (CR, Minimums and Maximums).

    Attributes
    ----------
    minimum : int, optional
        The lowest the stat may read. Default None, for no minimum.
    maximum : int, optional
        The highest the stat may read. Default None, for no maximum.
    """

    minimum: int | None = None
    maximum: int | None = None


NO_LIMITS = Limits()

# The minimum or maximum a card in play puts on a stat by its own text, read off the board on every
# stat read and gone the moment the card leaves play: "Your Stronghold has a minimum Gold Production
# of 3." The handler decides whom it reaches, as a stat grant's does, and returns ``NO_LIMITS`` for
# a holder or a stat its text does not reach. ``@card_stat_limit`` records a text that limits a
# card's stat, whose handler is handed a card and the stat being read. ``@province_stat_limit``
# records one that limits a Province's strength, whose handler is handed a Province. A minimum or
# maximum an action gives for a duration is a recorded :class:`~.Minimum` instead, since the card
# that gave it need not stay in play.
CardStatLimit = Callable[[GameState, L5RCard, L5RCard, Stat], Limits]
ProvinceStrengthLimit = Callable[[GameState, L5RCard, ZoneKey], Limits]
STAT_LIMITS: HandlerRegistry[CardStatLimit] = HandlerRegistry(
    "stat limits", "already has a stat limit"
)
PROVINCE_STRENGTH_LIMITS: HandlerRegistry[ProvinceStrengthLimit] = HandlerRegistry(
    "Province strength limits", "already has a Province strength limit"
)
card_stat_limit = STAT_LIMITS.make_decorator()
province_stat_limit = PROVINCE_STRENGTH_LIMITS.make_decorator()
