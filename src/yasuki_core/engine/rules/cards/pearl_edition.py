from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.costs import bow_cost, no_cost
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, itself
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.rules.board.clans import is_clan
from yasuki_core.engine.rules.board.queries import (
    opposed_units_in_battle,
    opposing_units_in_battle,
    owned_carrying,
    units_at,
)
from yasuki_core.engine.rules.duel.procedure import (
    challenge_can_be_made,
    challenge_costs,
    duel_decided_by,
    duel_step_announced,
)
from yasuki_core.engine.rules.effects import (
    Bow,
    Choose,
    DelayedEffect,
    Effect,
    Evaluate,
    ExemptFromResolutionBow,
    GainHonor,
    GrantDuelStat,
    GrantKeyword,
    GrantModifier,
    StartDuel,
    Unpayable,
)
from yasuki_core.engine.rules.gold.discounts import recruit_discount
from yasuki_core.engine.rules.rulebook.lobby import register_may_not_lobby
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.triggers import choice_resolver
from yasuki_core.engine.rules.turn.structure import DUEL_CONSEQUENCES
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.vocabulary.game_events import (
    DuelDeclared,
    FocusEffectsResolved,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.game_pieces.cards import L5RCard


# --- Double Chi ---


def _double_chi_performers(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """Your unbowed Monks and Shugenja, any of which may perform the Kiho."""
    return tuple(
        card.id
        for card in owned_carrying(game, seat, keywords.MONK, keywords.SHUGENJA)
        if not card.bowed
    )


def _double_chi_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """ "Bow your performing Monk or Shugenja", the seat picking among several."""
    performers = _double_chi_performers(game, source.owner)
    if not performers:
        return [Unpayable(f"{source.owner.name} has no unbowed Monk or Shugenja")]
    if len(performers) == 1:
        return [Bow(performers[0])]
    return [Choose(source.owner, performers, 1, 1, "double_chi_performer", source.id)]


@choice_resolver(
    "double_chi_performer", prompt="Double Chi: choose your performing Monk or Shugenja to bow"
)
def _resolve_double_chi_performer(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Bow(chosen[0])]


def _double_chi_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your Personality in the duel, once it has entered and before anything else in the duel has
    happened."""
    duel = game.duel_being_fought
    if duel is None or not isinstance(duel_step_announced(game), DuelDeclared):
        return []
    if source.owner not in (duel.challenger, duel.challenged):
        return []
    return [duel.duelist_of(source.owner)]


def _double_chi_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Give him Double Chi until the duel ends." """
    return [GrantKeyword(source.id, target.id, keywords.DOUBLE_CHI, DUEL_CONSEQUENCES)]


register_ability(
    "double_chi",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        keywords=frozenset({keywords.KIHO}),
        cost=_double_chi_cost,
        targets=_double_chi_targets,
        targeting_message="your Personality in the duel",
        effects=_double_chi_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.IMPERIAL.name,
    ),
)


# --- Fantastic Gardens ---

GARDENS_HONOR = 2


@recruit_discount("fantastic_gardens", ruleset=ruleset.IMPERIAL.name)
def _fantastic_gardens_recruit_discount(card: L5RCard, game: GameState, seat: PlayerId) -> int:
    """Enters play for 2 less Gold if you are a Crane Clan player."""
    return 2 if is_clan(game, seat, ruleset.CRANE) else 0


def _fantastic_gardens_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Gain 2 Honor."""
    return [GainHonor(source.owner, GARDENS_HONOR)]


register_ability(
    "fantastic_gardens",
    Ability(
        timings=(ActionTiming.LIMITED,),
        repeatable=True,
        cost=bow_cost,
        targets=itself,
        effects=_fantastic_gardens_effects,
        hits_every_target=True,
        ruleset=ruleset.IMPERIAL.name,
    ),
)


# --- Matsu Goemon ---

# "Goemon may not Lobby." His Follower-Equip line needs no handler here.
register_may_not_lobby("matsu_goemon", ruleset=ruleset.IMPERIAL.name)


# --- Poisoned Weapon ---

POISONED_WEAPON_CHI = -3
POISONED_WEAPON_HONOR = -4


def _poisoned_weapon_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The Personality facing yours in the duel, which the card names as "the other Personality",
    once the duel has announced its Focus Effects resolved and has not yet been decided."""
    duel = game.duel_being_fought
    if duel is None or not isinstance(duel_step_announced(game), FocusEffectsResolved):
        return []
    mine = next((seat for seat in (duel.challenger, duel.challenged) if seat is source.owner), None)
    return [] if mine is None else [duel.duelist_of(duel.opponent_of(mine))]


def _poisoned_weapon_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The text gives the Chi loss no duration, so it lasts until the end of the turn (CR, Ongoing).

    Nothing here ends the duel. A Personality the Chi loss destroys leaves play, and the duel ends
    without resolution because a duelist left it, which is the rule the card's reminder restates.
    """
    return [
        GrantModifier(
            source_id=source.id,
            target_id=target.id,
            stat=Stat.CHI,
            amount=POISONED_WEAPON_CHI,
            duration=Duration.UNTIL_END_OF_TURN,
        ),
        GainHonor(source.owner, POISONED_WEAPON_HONOR),
    ]


register_ability(
    "poisoned_weapon",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_poisoned_weapon_targets,
        effects=_poisoned_weapon_effects,
        located_at=(CardLocation.HAND,),
        # "The other Personality in the duel" is not a target the player picks: the duel decides
        # which Personality it is, so the card hits it without asking.
        hits_every_target=True,
        ruleset=ruleset.IMPERIAL.name,
    ),
)


# --- Rallying Cry ---


def _rallying_cry_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Itself, in the Response Step after a battle's Resolution Segment, while its player has a
    unit at the current battlefield for the resolution to bow."""
    attack = game.attack
    if attack is None or attack.current is None:
        return []
    resolving = attack.battle_segment is BattleSegment.RESOLUTION
    return [source.id] if resolving and units_at(game, attack.current, source.owner) else []


def _rallying_cry_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "This battle's resolution does not bow your units at the current battlefield." """
    attack = game.attack
    assert attack is not None and attack.current is not None
    return [ExemptFromResolutionBow(source.owner, attack.current)]


register_ability(
    "rallying_cry",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        located_at=(CardLocation.HAND,),
        cost=no_cost,
        targets=_rallying_cry_targets,
        effects=_rallying_cry_effects,
        hits_every_target=True,
        ruleset=ruleset.IMPERIAL.name,
    ),
)


# --- Test of Might ---

TEST_OF_MIGHT_HONOR = 3


def _test_of_might_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Personalities at the battle being fought, which the card has duel the target.

    A Personality opposed at the battlefield is one performing there. Each one offered has an enemy
    there it may challenge, so the enemy the next step picks among always exists.
    """
    enemies = opposing_units_in_battle(game, source.owner)
    return [
        card_id
        for card_id in opposed_units_in_battle(game, source.owner)
        if not game.table.cards_by_id[card_id].bowed
        and any(challenge_can_be_made(game, card_id, enemy) for enemy in enemies)
    ]


def _test_of_might_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Having targeted your own duelist, pick the enemy it duels. One ability takes one target, so
    the enemy Personality is a pick of its own, and the Strategy is carried to it."""
    enemies = tuple(
        enemy
        for enemy in opposing_units_in_battle(game, source.owner)
        if challenge_can_be_made(game, target.id, enemy)
    )
    if not enemies:
        return []
    return [
        Choose(
            seat=source.owner,
            candidates=enemies,
            minimum=1,
            maximum=1,
            resolver="test_of_might_duel",
            source_id=target.id,
            resolver_context=(source.id,),
        )
    ]


@choice_resolver("test_of_might_duel", prompt="Choose the enemy Personality to duel")
def _resolve_test_of_might_duel(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """Pay what cards in play add to the cost of the challenge, then have both Personalities duel
    on Force, which the CR names per Personality rather than per duel, so each is told to compare
    it (CR, Duel Stat).

    ``source_id`` is the seat's own duelist, picked as the card's target, and ``resolver_context``
    carries the Strategy, which the duel records as its source.
    """
    (strategy,) = resolver_context
    challenger, challenged = source_id, chosen[0]
    return [
        *challenge_costs(game, challenger, challenged),
        *(
            GrantDuelStat(strategy, duelist, Stat.FORCE, DUEL_CONSEQUENCES)
            for duelist in (challenger, challenged)
        ),
        StartDuel(challenger, challenged, strategy),
        DelayedEffect(Evaluate("test_of_might_outcome", strategy, seat), DUEL_CONSEQUENCES),
    ]


@choice_resolver("test_of_might_outcome")
def _resolve_test_of_might_outcome(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Honor the winner's controller and bow the loser, both read once the duel is decided. A tie is
    lost by both Personalities and won by neither, so it bows both and honors nobody."""
    duel = duel_decided_by(game, source_id)
    if duel is None:
        return []
    outcome = duel.outcome
    return [
        *(GainHonor(winner, TEST_OF_MIGHT_HONOR) for winner in outcome.winners),
        *(Bow(duel.duelist_of(loser)) for loser in outcome.losers),
    ]


register_ability(
    "test_of_might",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_test_of_might_targets,
        targeting_message="your performing unbowed Personality",
        effects=_test_of_might_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.IMPERIAL.name,
    ),
)
