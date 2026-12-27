from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.rulebook.favor_payment import DISCARD_THE_FAVOR, favor_payer
from yasuki_core.engine.rules.abilities.activation import action_targets
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.rules.abilities.idioms import register_entry
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, Interrupt
from yasuki_core.engine.rules.abilities.registry import (
    is_printed_ability,
    is_printed_interrupt,
    register_ability,
    tireless_grant,
)
from yasuki_core.engine.rules.action_record import action_keywords
from yasuki_core.engine.rules.board.queries import has_keyword, owned_personalities
from yasuki_core.engine.rules.duel.procedure import challenge_cost
from yasuki_core.engine.rules.stats.stat_grants import card_stat_grant
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, ActivateAbility
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    Bow,
    Choose,
    DiscardFavor,
    DiscardFromHand,
    DrawCard,
    Effect,
    GainHonor,
    GrantAdditionalUse,
    Move,
    Straighten,
)
from yasuki_core.engine.rules.vocabulary.game_events import CardDiscarded
from yasuki_core.engine.rules.legality import has_wind
from yasuki_core.engine.rules.rulebook.equip import attach_restriction
from yasuki_core.engine.rules.units.membership import attached_to, attachments_of
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.triggers import at_cap, choice_resolver
from yasuki_core.engine.rules.board.queries import opposing_units_in_battle
from yasuki_core.engine.rules.board.seats import seat_stronghold
from yasuki_core.engine.table import Location, controller_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.counters import WEALTH


# --- Act With Authority ---

# "Open: Put this Edict into play." Its granted Favor ability has no handler yet.
register_entry("act_with_authority", clears=keywords.EDICT, ruleset=ruleset.SHATTERED_EMPIRE.name)


# --- Asceticism ---

# "Open: Put this Edict into play." Its Equip surcharge has no handler yet.
register_entry("asceticism", clears=keywords.EDICT, ruleset=ruleset.SHATTERED_EMPIRE.name)


# --- Caravansary ---

WEALTH_CAP = 3


def _caravansary_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Itself, once the action just resolved was its controller's and discarded a Fate card.

    Reads the action rather than the board: nothing on the board says whose action discarded
    the card.
    """
    if at_cap(source, WEALTH, WEALTH_CAP):
        return []
    answered = node.answers
    if answered is None:
        return []
    mine = any(
        event.side is Side.FATE and event.cause is source.owner
        for event in answered.did(CardDiscarded)
    )
    return [source.id] if mine else []


def _caravansary_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [AdjustCounter(source.id, WEALTH, 1)]


register_ability(
    "caravansary",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_caravansary_targets,
        effects=_caravansary_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hida Gojiro, Tetsubo Master (Experienced) ---

GOJIRO_TETSUBO_FORCE = 1


def _hida_gojiro_tetsubo_master_experienced_has_a_tetsubo(game: GameState, gojiro: L5RCard) -> bool:
    return any(has_keyword(game, card, keywords.TETSUBO) for card in attachments_of(game, gojiro))


@card_stat_grant("hida_gojiro_tetsubo_master_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _hida_gojiro_tetsubo_master_experienced_stat_grant(
    game: GameState, gojiro: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """ "While Gojiro has a Tetsubo, he has +1F." """
    if stat is not Stat.FORCE or card is not gojiro:
        return ()
    has_one = _hida_gojiro_tetsubo_master_experienced_has_a_tetsubo(game, gojiro)
    return (GOJIRO_TETSUBO_FORCE if has_one else 0,)


@challenge_cost("hida_gojiro_tetsubo_master_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _hida_gojiro_tetsubo_master_experienced_challenge_cost(
    game: GameState, gojiro: L5RCard, challenger: L5RCard, challenged: L5RCard
) -> list[Effect]:
    """ "While Gojiro has a Tetsubo, players must discard a card to have their Personality
    challenge him." The challenger's player picks the card."""
    if challenged is not gojiro:
        return []
    if not _hida_gojiro_tetsubo_master_experienced_has_a_tetsubo(game, gojiro):
        return []
    seat = challenger.owner
    return [DiscardFromHand(seat, 1, seat, seat)]


def _hida_gojiro_tetsubo_master_experienced_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Gojiro's Heavy Weapons."""
    return [
        card.id
        for card in attachments_of(game, source)
        if has_keyword(game, card, keywords.HEAVY_WEAPON)
    ]


def _hida_gojiro_tetsubo_master_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "You may use its printed abilities one additional time. If the target is a Tetsubo,
    straighten it." """
    again = GrantAdditionalUse(source.id, target.id, Duration.UNTIL_END_OF_TURN)
    if not has_keyword(game, target, keywords.TETSUBO):
        return [again]
    return [again, Straighten(target.id)]


register_ability(
    "hida_gojiro_tetsubo_master_experienced",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_hida_gojiro_tetsubo_master_experienced_targets,
        targeting_message="one of Gojiro's Heavy Weapons",
        effects=_hida_gojiro_tetsubo_master_experienced_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Honor Your Oaths ---

OATHS_HONOR = 1
DECLINE_SECOND_CLAUSE = "Take neither"


def _honor_your_oaths_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The enemy Personalities at the battle, offered only while you control the Favor.

    Controlling it is a condition rather than a cost: nothing here spends it, and the clause below
    is the only part of the card that can.
    """
    if game.favor_holder is not source.owner:
        return []
    return list(opposing_units_in_battle(game, source.owner))


def _honor_your_oaths_bowable_yojimbo(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    return tuple(
        card.id
        for card in owned_personalities(game, seat)
        if not card.bowed and keywords.YOJIMBO in effective_keywords(game, card)
    )


def _honor_your_oaths_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Move the target home, then offer the clause that buys an honor and a card.

    The two ways to buy it are offered together and only when each can actually be met, so a seat
    with no Yojimbo and no Favor is never asked a question it cannot answer. The discard is an
    effect rather than a cost, so nothing may pay it in the Favor's place: "discarding the Favor
    can happen only if you control it" (CR, Imperial Favor).
    """
    seat = source.owner
    moved = [Move(target.id, Location.home(controller_of(game.table, target)))]
    yojimbo = _honor_your_oaths_bowable_yojimbo(game, seat)
    favor = (DISCARD_THE_FAVOR,) if game.favor_holder is seat else ()
    if not yojimbo and not favor:
        return moved
    return [
        *moved,
        Choose(
            seat,
            yojimbo,
            minimum=1,
            maximum=1,
            resolver="honor_your_oaths_second_clause",
            source_id=source.id,
            options=(*favor, DECLINE_SECOND_CLAUSE),
        ),
    ]


def _honor_your_oaths_reward(seat: PlayerId) -> list[Effect]:
    return [GainHonor(seat, OATHS_HONOR), DrawCard(seat)]


@choice_resolver(
    "honor_your_oaths_second_clause",
    prompt="Gain 1 Honor and draw a card by paying which?",
    pick="Bow this Yojimbo",
)
def _resolve_honor_your_oaths_second_clause(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Resolve whichever half the seat named. Neither makes this a Favor action: the Favor icon is
    a cost only in an action's cost block, and here it is in the effect text (ShE datasheet, The
    Favor Icon)."""
    (answer,) = chosen
    if answer == DECLINE_SECOND_CLAUSE:
        return []
    if answer == DISCARD_THE_FAVOR:
        return [DiscardFavor(seat), *_honor_your_oaths_reward(seat)]
    return [Bow(answer), *_honor_your_oaths_reward(seat)]


register_ability(
    "honor_your_oaths",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=no_cost,
        targets=_honor_your_oaths_targets,
        targeting_message="an enemy Personality",
        effects=_honor_your_oaths_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Latest Fashions ---

FASHIONS_HONOR = 1


@attach_restriction("latest_fashions", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _latest_fashions_attach_restriction(
    game: GameState, personality: L5RCard, card: L5RCard
) -> bool:
    """A Personality may only attach one Kimono."""
    return not any(
        keywords.KIMONO in effective_keywords(game, attached)
        for attached in attachments_of(game, personality)
    )


def _latest_fashions_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Itself, once the action just resolved was Political and targeted or was from the Personality
    wearing it."""
    answered = node.answers
    if answered is None or keywords.POLITICAL not in action_keywords(game, answered):
        return []
    wearer = attached_to(game, source)
    if wearer is None:
        return []
    action = answered.action
    from_wearer = isinstance(action, ActivateAbility) and action.card_id == wearer.id
    return [source.id] if from_wearer or wearer.id in action_targets(answered) else []


def _latest_fashions_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [GainHonor(source.owner, FASHIONS_HONOR)]


register_ability(
    "latest_fashions",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_latest_fashions_targets,
        effects=_latest_fashions_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Manjodh ---


@favor_payer("manjodh", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _manjodh_favor_payer(game: GameState, card: L5RCard) -> list[Effect] | None:
    """ "Political Interrupt, :bow:: If you have no Wind, pay the action's :favor: cost."

    Implemented as a payer priced at bowing rather than as the printed Interrupt, offered wherever
    every other payer is offered. The printed timing cannot be honored: costs are paid at step B of
    the Action Sequence and Interrupts are played at D, so the window opens two steps after the cost
    it names.
    """
    if card.bowed or has_wind(game, card.owner):
        return None
    return [Bow(card.id)]


# --- Rumormongering ---

# "Political Open: Put this Edict into play." Its Favor-discard reaction has no handler yet.
register_entry(
    "rumormongering",
    clears=keywords.EDICT,
    ability_keywords=frozenset({keywords.POLITICAL}),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Shrine to Inari ---


@tireless_grant("shrine_to_inari", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _shrine_to_inari_tireless_grant(
    game: GameState, source: L5RCard, card: L5RCard, ability: Ability | Interrupt
) -> bool:
    """Your Stronghold's printed abilities have Tireless while this Holding is unbowed."""
    if source.bowed or card is not seat_stronghold(game, controller_of(game.table, source)):
        return False
    if isinstance(ability, Ability):
        return is_printed_ability(card, ability)
    return is_printed_interrupt(card, ability)
