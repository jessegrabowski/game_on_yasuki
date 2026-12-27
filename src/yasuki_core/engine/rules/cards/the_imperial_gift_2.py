from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.idioms import register_event_entry
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.vocabulary.work import ActionNode
from yasuki_core.engine.rules.effects import Effect, Move
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.board.queries import units_at
from yasuki_core.engine.table import Location, controller_of
from yasuki_core.game_pieces.cards import L5RCard


# --- Incapacitated ---


def _incapacitated_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The Defender's Personalities standing at the battle being fought: the defending army, which
    a Personality kept at home is no part of."""
    attack = game.attack
    if attack is None or attack.current is None:
        return []
    return [card.id for card in units_at(game, attack.current, attack.defender)]


def _incapacitated_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Send the target home. His unit goes with him, which is what moving a Personality means."""
    return [Move(target.id, Location.home(controller_of(game.table, target)))]


register_ability(
    "incapacitated",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_incapacitated_targets,
        targeting_message="a defending Personality",
        effects=_incapacitated_effects,
        located_at=(CardLocation.HAND,),
    ),
)


# --- Military Alliance ---

register_event_entry("military_alliance")
