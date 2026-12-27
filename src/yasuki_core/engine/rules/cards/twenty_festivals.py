from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.board.seats import went_second
from yasuki_core.engine.rules.effects import DelayStraighten, GainHonor
from yasuki_core.engine.rules.gold.payment import offer_self_grant
from yasuki_core.engine.rules.gold.self_grants import SELF_GRANT, register_self_grant, self_grant
from yasuki_core.engine.rules.state import claim_once_per_turn
from yasuki_core.engine.rules.triggers import TriggerContext, choice_resolver, on
from yasuki_core.engine.rules.vocabulary.game_events import ProducingGold
from yasuki_core import ruleset
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.model import Ability
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.rules.board.queries import (
    has_keyword,
    opposed_units_in_battle,
    outnumbered_at,
)
from yasuki_core.engine.rules.effects import (
    Effect,
    GrantModifier,
    Simultaneously,
    Straighten,
)
from yasuki_core.engine.rules.stats.card_values import effective_personal_honor
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.game_pieces.cards import L5RCard


# --- Jade Mine ---

JADE_MINE_GRANT = 1

register_self_grant("jade_mine", JADE_MINE_GRANT, ruleset=ruleset.ONYX.name)


@on(ProducingGold, "jade_mine", ruleset=ruleset.ONYX.name)
def _jade_mine_producing_gold(ctx: TriggerContext) -> list[Effect]:
    """ "When this Holding produces Gold, you may give it +1GP. If you do, it will not straighten
    until after your next Action Phase." """
    return offer_self_grant(
        ctx,
        f"Give Jade Mine +{JADE_MINE_GRANT}GP (this turn)? "
        "It will not straighten until after your next Action Phase.",
        "jade_mine_grant",
    )


@choice_resolver("jade_mine_grant")
def _resolve_jade_mine_grant(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str | None,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return []
    card = game.table.cards_by_id[chosen[0]]
    claim_once_per_turn(game, card, SELF_GRANT)
    return [
        GrantModifier(
            card.id, card.id, Stat.GOLD_PRODUCTION, JADE_MINE_GRANT, Duration.UNTIL_END_OF_TURN
        ),
        DelayStraighten(card.id),
    ]


# --- Slave Pits ---

SLAVE_PITS_GRANT = 1
SLAVE_PITS_HONOR_COST = 2


@self_grant("slave_pits", ruleset=ruleset.ONYX.name)
def _slave_pits_gold(card: L5RCard, game: GameState, seat: PlayerId) -> int:
    """Courtesy offers nothing to the player who went first, so affordability must not count it for
    them, since a grant it counted and the window then withheld would strand the purchase."""
    return SLAVE_PITS_GRANT if went_second(game, seat) else 0


@on(ProducingGold, "slave_pits", ruleset=ruleset.ONYX.name)
def _slave_pits_producing_gold(ctx: TriggerContext) -> list[Effect]:
    """ "Courtesy: When this Holding produces Gold, you may give it +1GP and lose 2 Honor." """
    return offer_self_grant(
        ctx,
        f"Give Slave Pits +{SLAVE_PITS_GRANT}GP (this turn) "
        f"and lose {SLAVE_PITS_HONOR_COST} Honor?",
        "slave_pits_grant",
    )


@choice_resolver("slave_pits_grant")
def _resolve_slave_pits_grant(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str | None,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return []
    card = game.table.cards_by_id[chosen[0]]
    claim_once_per_turn(game, card, SELF_GRANT)
    return [
        GrantModifier(
            card.id, card.id, Stat.GOLD_PRODUCTION, SLAVE_PITS_GRANT, Duration.UNTIL_END_OF_TURN
        ),
        GainHonor(seat, -SLAVE_PITS_HONOR_COST, source_id=card.id),
    ]


# --- The Grand Halls of the Lion ---

GRAND_HALLS_LABEL = (
    "Battle: Give your target opposed Samurai a Force bonus equal to his Personal Honor"
)


def _the_grand_halls_of_the_lion_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    return [
        card_id
        for card_id in opposed_units_in_battle(game, source.owner)
        if has_keyword(game, game.table.cards_by_id[card_id], keywords.SAMURAI)
    ]


def _the_grand_halls_of_the_lion_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        GrantModifier(
            source.id,
            target.id,
            Stat.FORCE,
            effective_personal_honor(game, target),
            Duration.UNTIL_END_OF_TURN,
        )
    ]


register_ability(
    "the_grand_halls_of_the_lion",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_the_grand_halls_of_the_lion_targets,
        effects=_the_grand_halls_of_the_lion_effects,
    ),
)


# --- The Grand Halls of the Lion (back) ---

register_ability(
    "the_grand_halls_of_the_lion__back",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_the_grand_halls_of_the_lion_targets,
        effects=_the_grand_halls_of_the_lion_effects,
        tireless=True,
    ),
)


# --- The Unassailable Fortress of the Crab ---

UNASSAILABLE_FORTRESS_LABEL = (
    "Battle: Straighten your target opposed Personality, and his attachments if your army has "
    "fewer units than the opposing army"
)


def _the_unassailable_fortress_of_the_crab_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    return list(opposed_units_in_battle(game, source.owner))


def _the_unassailable_fortress_of_the_crab_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Straighten your target opposed Personality. Straighten his attachments if your army has
    fewer units than the opposing army." """
    effects: list[Effect] = [Straighten(target.id)]
    attack = game.attack
    if attack is None or attack.current is None:
        return effects
    if outnumbered_at(game, attack.current, source.owner):
        attachments = attachments_of(game, target)
        effects.append(Simultaneously(tuple(Straighten(attached.id) for attached in attachments)))
    return effects


register_ability(
    "the_unassailable_fortress_of_the_crab",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_the_unassailable_fortress_of_the_crab_targets,
        effects=_the_unassailable_fortress_of_the_crab_effects,
    ),
)


# --- The Unassailable Fortress of the Crab (back) ---

register_ability(
    "the_unassailable_fortress_of_the_crab__back",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_the_unassailable_fortress_of_the_crab_targets,
        effects=_the_unassailable_fortress_of_the_crab_effects,
        tireless=True,
    ),
)
