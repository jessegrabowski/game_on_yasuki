from yasuki_core import ruleset
from yasuki_core.engine.rules.abilities.costs import bow_cost, no_cost
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, itself
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.rules.board.queries import owned_carrying, top_of_deck
from yasuki_core.engine.rules.effects import (
    Bow,
    Choose,
    DrawCard,
    Effect,
    GrantProvinceStrength,
    LookAtTop,
    PayGold,
)
from yasuki_core.engine.rules.rulebook.looks import TAKE_ONE_AND_SHUFFLE
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, BattleDesignator
from yasuki_core.engine.rules.vocabulary.modifiers import Duration
from yasuki_core.engine.table import DeckKey
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side


# --- Banish All Shadows ---

BANISH_ALL_SHADOWS_LOOK = 4


def _banish_all_shadows_targets(game: GameState, source: L5RCard) -> list[str]:
    """Your Monks and Shugenja, Followers among them."""
    return [
        card.id for card in owned_carrying(game, source.owner, keywords.MONK, keywords.SHUGENJA)
    ]


def _banish_all_shadows_effects(game: GameState, source: L5RCard, target: L5RCard) -> list[Effect]:
    """ "Bow your target Monk or Shugenja: Look at the top four cards": a target bowed by the time
    this resolves bows nothing, so nothing else happens (CR, To). An empty deck leaves only the
    bow."""
    if target.bowed:
        return []
    seat = source.owner
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, BANISH_ALL_SHADOWS_LOOK)
    if not seen:
        return [Bow(target.id)]
    return [
        Bow(target.id),
        LookAtTop(seat, fate, len(seen)),
        Choose(seat, seen, 1, 1, TAKE_ONE_AND_SHUFFLE, source.id),
    ]


register_ability(
    "banish_all_shadows",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.SUN}),
        cost=no_cost,
        targets=_banish_all_shadows_targets,
        targeting_message="your Monk or Shugenja",
        effects=_banish_all_shadows_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Outer Walls ---

OUTER_WALLS_STRENGTH = 3


def _outer_walls_effects(game: GameState, source: L5RCard, target: L5RCard) -> list[Effect]:
    """Strengthen the Province the battle is being fought at."""
    province = game.attack.current_province
    return [
        GrantProvinceStrength(source.id, province, OUTER_WALLS_STRENGTH, Duration.UNTIL_END_OF_TURN)
    ]


register_ability(
    "outer_walls",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=itself,
        effects=_outer_walls_effects,
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
        battle_designators=frozenset({BattleDesignator.ABSENT}),
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Traveling Peddler ---

PEDDLER_DRAW_COST = 3


def _traveling_peddler_cost(game: GameState, source: L5RCard) -> list[Effect]:
    return [
        *bow_cost(game, source),
        PayGold(source.owner, PEDDLER_DRAW_COST, source.name),
    ]


def _traveling_peddler_effects(game: GameState, source: L5RCard, target: L5RCard) -> list[Effect]:
    return [DrawCard(source.owner)]


register_ability(
    "traveling_peddler",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.SUN}),
        cost=_traveling_peddler_cost,
        targets=itself,
        effects=_traveling_peddler_effects,
        hits_every_target=True,
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)
