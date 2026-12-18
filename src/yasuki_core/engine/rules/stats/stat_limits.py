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
# of 3." The handler decides whom it reaches, as a ``@stat_grant`` handler does, and returns
# ``NO_LIMITS`` for a holder or a stat its text does not reach. It is handed a Province only for
# Province Strength. A minimum or maximum an action gives for a duration is a recorded
# :class:`~.Minimum` instead, since the card that gave it need not stay in play.
StatLimitHandler = Callable[[GameState, L5RCard, L5RCard | ZoneKey, Stat], Limits]
STAT_LIMITS: HandlerRegistry[StatLimitHandler] = HandlerRegistry(
    "stat limits", "already has a stat limit"
)
stat_limit = STAT_LIMITS.make_decorator()
