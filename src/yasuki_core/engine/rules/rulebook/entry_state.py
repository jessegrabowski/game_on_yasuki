from collections.abc import Callable
from dataclasses import dataclass

from yasuki_core.engine.registrar import HandlerRegistry
from yasuki_core.engine.rules.state import GameState
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import HoldingPrint


@dataclass(frozen=True, slots=True)
class EntryState:
    """The state a card is in as it enters play. Arriving in a state is not a change of state: a
    card entering play bowed did not bow (CR, Bowed and Unbowed), so nothing announces it and no
    card reacts to it.

    Attributes
    ----------
    bowed : bool or None
        Whether the card arrives bowed. None leaves whatever was decided before this one. Default
        None.
    dishonorable : bool or None
        Whether the Personality arrives dishonorable. None leaves his status as it stands, since
        entering play does not change it (CR, Honorable and Dishonorable). Default None.
    """

    bowed: bool | None = None
    dishonorable: bool | None = None

    def over(self, base: "EntryState") -> "EntryState":
        """This state laid over ``base``: every field set here wins, and the rest are ``base``'s."""
        return EntryState(
            bowed=base.bowed if self.bowed is None else self.bowed,
            dishonorable=base.dishonorable if self.dishonorable is None else self.dishonorable,
        )


# Cards whose own text says what state they enter play in ("Enters play unbowed", "Gakuya enters
# play dishonorable"). The handler answers for the card, given the game, and its answer is laid over
# the rulebook's default.
EntryStateHandler = Callable[[GameState, L5RCard], EntryState]
ENTRY_STATES: HandlerRegistry[EntryStateHandler] = HandlerRegistry(
    "entry states", "already names the state it enters play in"
)
entry_state = ENTRY_STATES.make_decorator()


def entry_state_of(game: GameState, card: L5RCard) -> EntryState:
    """The state ``card`` enters play in: the rulebook's default, a Holding bowed and anything else
    unbowed with its status unchanged, under whatever the card's own text says."""
    default = EntryState(bowed=isinstance(card.printed, HoldingPrint))
    handler = ENTRY_STATES.get(card.printed_id, ruleset_name=game.ruleset.name)
    return default if handler is None else handler(game, card).over(default)


def enter_in_entry_state(game: GameState, card: L5RCard) -> None:
    """Put ``card``, just arrived in play, face up and in the state :func:`entry_state_of` gives it.
    Direct writes, since arriving in a state is not bowing or being dishonored (CR, Bowed and
    Unbowed) and nothing is announced."""
    card.turn_face_up()
    state = entry_state_of(game, card)
    if state.bowed:
        card.bow()
    if state.dishonorable is True:
        card.dishonor()
    elif state.dishonorable is False:
        card.rehonor()
