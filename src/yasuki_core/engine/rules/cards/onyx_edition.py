from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.rulebook.lobby import register_may_not_lobby
from yasuki_core.engine.rules.abilities.costs import bow_cost
from yasuki_core.engine.rules.abilities.idioms import (
    register_entry,
    register_event_entry,
    register_ring,
    enemy_units_ever_present,
    register_trait_entry,
    resolved_favor_actions,
)
from yasuki_core.engine.rules.abilities.model import (
    InterruptLimit,
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    itself,
)
from yasuki_core.engine.rules.abilities.registry import (
    printed_line_without_cost,
    register_interrupt,
)
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, BattleDesignator
from yasuki_core.engine.rules.effects import (
    DelayedEffect,
    Destroy,
    DiscardFromHand,
    DrawCard,
    Effect,
    Evaluate,
    Move,
    Negated,
    Straighten,
)
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    BattleResolved,
)
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.interrupts import held_action_timings
from yasuki_core.engine.rules.turn.structure import END_OF_BATTLE
from yasuki_core.engine.rules.units.membership import attached_to, attachments_of
from yasuki_core.engine.rules.triggers import TriggerContext, choice_resolver
from yasuki_core.engine.rules.board.counts_as import Asking
from yasuki_core.engine.rules.board.queries import (
    opposing_units_in_battle,
    owned_personalities,
    rings_in_play,
)
from yasuki_core.engine.rules.board.seats import cards_in_hand, cards_in_play
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.table import Location, controller_of, location_of
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import (
    AttachmentPrint,
    PersonalityPrint,
    StrongholdPrint,
)


# --- Daytiba ---

# "Daytiba cannot Lobby." His other line, that Favor actions cannot target him, has no handler yet.
register_may_not_lobby("daytiba", ruleset=ruleset.ONYX.name)


# --- Death of the Mantis Clan ---

register_event_entry("death_of_the_mantis_clan", ruleset=ruleset.ONYX.name)


# --- Ring of Air ---

# "Play after you resolve two or more Favor actions in one turn."
register_trait_entry(
    "ring_of_air", ActionResolved, resolved_favor_actions(2), ruleset=ruleset.ONYX.name
)


def _ring_of_air_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [
        card.id
        for card in cards_in_play(game, source.owner)
        if card.bowed and isinstance(card.printed, PersonalityPrint | AttachmentPrint)
    ]


def _ring_of_air_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Straighten(target.id)]


register_ring(
    "ring_of_air",
    ability=Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        cost=bow_cost,
        targets=_ring_of_air_targets,
        effects=_ring_of_air_effects,
        key="air",
        keywords=frozenset({keywords.AIR}),
        repeatable=True,
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.ONYX.name,
)


# --- Ring of Earth ---

# The pitch is the Interrupt taken from hand, which the Interrupt step plays as a Strategy.


def _ring_of_earth_condition(ctx: TriggerContext) -> bool:
    """ "Play after a battle resolves at your Province, if it was not destroyed and any enemy units
    were ever at its battlefield." """
    event = ctx.event
    if not isinstance(event, BattleResolved) or event.province_destroyed:
        return False
    owner = ctx.card.owner
    return event.defender is owner and enemy_units_ever_present(event, owner)


register_trait_entry(
    "ring_of_earth", BattleResolved, _ring_of_earth_condition, ruleset=ruleset.ONYX.name
)


def _ring_of_earth_applies(game: GameState, source: L5RCard, effect: Move) -> bool:
    """The Battle action's moving of a Personality, read off the unit the Move names a card in."""
    if ActionTiming.BATTLE not in held_action_timings(game):
        return False
    card = game.table.cards_by_id.get(effect.card_id)
    if card is None:
        return False
    return isinstance(card.printed, PersonalityPrint) or attached_to(game, card) is not None


def _ring_of_earth_interrupt(game: GameState, source: L5RCard, effect: Move) -> Interruption:
    return Interruption(Negated(effect))


register_interrupt(
    "ring_of_earth",
    Interrupt(
        answers=Move,
        interrupt=_ring_of_earth_interrupt,
        applies=_ring_of_earth_applies,
        located_at=(CardLocation.HAND, CardLocation.BATTLEFIELD),
        cost=bow_cost,
        answers_every=True,
        limit=InterruptLimit.ONCE_PER_ACTION,
        keywords=frozenset({keywords.EARTH}),
        ruleset=ruleset.ONYX.name,
    ),
)


# --- Ring of Fire ---

# "Play after you win a duel during a battle, if your Personality did not enter the duel with
# higher Chi than the other." The entry has no handler: DuelDeclared records the duel stats the
# Personalities entered on, and a card can make that stat something other than Chi.


def _ring_of_fire_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [
        card.id
        for card in game.table.battlefield.cards
        if card.owner is not source.owner
        and not isinstance(card.printed, StrongholdPrint)
        and not attachments_of(game, card)
    ]


def _ring_of_fire_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    evaluation = Evaluate("ring_of_fire", source.id, source.owner, (target.id,))
    return [DelayedEffect(evaluation, END_OF_BATTLE)]


@choice_resolver("ring_of_fire")
def _resolve_ring_of_fire(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """After the battle resolves, destroy the target if ``seat`` lost. A tie is not a loss."""
    outcome = game.attack.battlefields[game.attack.current].outcome
    lost = outcome.winner is not None and outcome.winner is not seat
    return [Destroy(chosen[0], seat)] if lost else []


register_ring(
    "ring_of_fire",
    ability=Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_ring_of_fire_targets,
        effects=_ring_of_fire_effects,
        key="fire",
        keywords=frozenset({keywords.FIRE}),
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.ONYX.name,
)


# --- Ring of the Void ---

VOID_RINGS_ALLOWED = 2


def _ring_of_the_void_condition(game: GameState, source: L5RCard) -> bool:
    """ "Play if you have two or fewer Rings in play." """
    return len(rings_in_play(game, source.owner, Asking.action(source))) <= VOID_RINGS_ALLOWED


def _ring_of_the_void_entry_effects(game: GameState, source: L5RCard) -> list[Effect]:
    """ "Discard your hand." The Ring itself has entered play by the time these resolve, so it is
    left out of what was in hand."""
    held = tuple(card.id for card in cards_in_hand(game, source.owner) if card.id != source.id)
    return [DiscardFromHand(source.owner, len(held), source.owner, source.owner, candidates=held)]


register_entry(
    "ring_of_the_void",
    timing=ActionTiming.LIMITED,
    condition=_ring_of_the_void_condition,
    extra_effects=_ring_of_the_void_entry_effects,
    key="enter",
    ruleset=ruleset.ONYX.name,
)


def _ring_of_the_void_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner), Evaluate("ring_of_the_void", source.id, source.owner)]


@choice_resolver("ring_of_the_void")
def _resolve_ring_of_the_void(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """After the draw, discard a card if the hand is now larger than every other player's."""
    hands = {
        each: tuple(card.id for card in cards_in_hand(game, each)) for each in game.table.seats
    }
    mine = hands.pop(seat)
    if len(mine) <= max((len(theirs) for theirs in hands.values()), default=0):
        return []
    return [DiscardFromHand(seat, 1, seat, seat)]


register_ring(
    "ring_of_the_void",
    ability=Ability(
        printed_index=1,
        timings=(ActionTiming.LIMITED,),
        cost=bow_cost,
        targets=itself,
        effects=_ring_of_the_void_effects,
        hits_every_target=True,
        key="void",
        keywords=frozenset({keywords.VOID}),
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.ONYX.name,
)


# --- Ring of Water ---


def _ring_of_water_condition(ctx: TriggerContext) -> bool:
    """ "Play after a battle resolves in which you played a Terrain, destroyed a Terrain, and
    destroyed any cards or provinces during resolution." Resolution's destruction belongs to the
    seat whose enemy army it destroys, and a Province's to the Attacker (CR, Battle Resolution)."""
    event = ctx.event
    if not isinstance(event, BattleResolved):
        return False
    owner = ctx.card.owner
    played = any(seat is owner for seat, _ in event.terrains_played)
    destroyed_terrain = any(seat is owner for seat, _ in event.terrains_destroyed)
    destroyed_in_resolution = (event.province_destroyed and event.attacker is owner) or any(
        seat is not owner for seat in event.destroyed_controllers
    )
    return played and destroyed_terrain and destroyed_in_resolution


register_trait_entry(
    "ring_of_water",
    BattleResolved,
    _ring_of_water_condition,
    ruleset=ruleset.ONYX.name,
)


def _ring_of_water_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your Personalities at the current battlefield, to move home, and, while an enemy unit is
    there to oppose him, your Personalities anywhere else, to move to it."""
    attack = game.attack
    if attack is None or attack.current is None:
        return []
    here, elsewhere = [], []
    for card in owned_personalities(game, source.owner):
        at_battle = location_of(game.table, card).battlefield == attack.current
        (here if at_battle else elsewhere).append(card.id)
    if not opposing_units_in_battle(game, source.owner):
        return here
    return here + elsewhere


def _ring_of_water_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    current = game.attack.current
    if location_of(game.table, target).battlefield == current:
        return [Move(target.id, Location.home(controller_of(game.table, target)))]
    return [Move(target.id, Location.at_battlefield(current))]


register_ring(
    "ring_of_water",
    ability=Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_ring_of_water_targets,
        effects=_ring_of_water_effects,
        battle_designators=frozenset({BattleDesignator.ABSENT}),
        targets_any_location=True,
        key="water",
        keywords=frozenset({keywords.WATER}),
        repeatable=True,
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.ONYX.name,
)
