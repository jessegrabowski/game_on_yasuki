from yasuki_core.engine.rules.rulebook.favor_payment import favor_payer
from yasuki_core import ruleset
from dataclasses import replace

from yasuki_core.engine.players import PlayerId, Trait
from yasuki_core.engine.rules.board.counts_as import Asking, counts_as
from yasuki_core.engine.rules.board.seats import (
    cards_in_hand,
    cards_in_play,
    cards_named,
    has_compassion,
)
from yasuki_core.engine.rules.abilities.costs import (
    bow_cost,
    declare_amount,
    declared_amount,
    declared_options,
    no_cost,
)
from yasuki_core.engine.rules.abilities.idioms import declarable_gold, register_event_entry
from yasuki_core.engine.rules.abilities.model import (
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    TargetGroup,
    itself,
)
from yasuki_core.engine.rules.abilities.registry import (
    abilities_for,
    register_ability,
    register_interrupt,
)
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
    ActivateAbility,
    BattleDesignator,
)
from yasuki_core.engine.rules.gold.producers import reachable_gold
from yasuki_core.engine.rules.gold.self_grants import register_self_grant, SELF_GRANT
from yasuki_core.engine.rules.effects import (
    AttachCard,
    AdditionalAction,
    AdjustCounter,
    AskOption,
    AttackEffect,
    Bow,
    Choose,
    CreateToken,
    DeclareOptions,
    DelayedEffect,
    Destroy,
    Discard,
    Effect,
    Evaluate,
    Fear,
    GainHonor,
    GrantDuelStat,
    GrantModifier,
    MeleeAttack,
    Move,
    MoveToHand,
    Negated,
    PayGold,
    PlaceInProvince,
    RangedAttack,
    Recruit,
    Simultaneously,
    Straighten,
    To,
    seppuku,
)
from yasuki_core.engine.rules.rulebook.discipline import disciplined, register_discipline
from yasuki_core.engine.rules.rulebook.equip import (
    creation_targets,
    equip_discount_onto,
    equips_from_discard,
    may_attach,
)
from yasuki_core.engine.rules.vocabulary.game_events import (
    Bowed,
    Destroyed,
    Dishonored,
    EnteredPlay,
    ProducedGold,
    ProducingGold,
)
from yasuki_core.engine.rules.board.queries import (
    ATTACK_TARGET,
    attack_targets,
    attack_targets_at,
    has_keyword,
    honorably_dead,
    opposed_units_in_battle,
    opposing_units_in_battle,
    owned_holdings,
    followers_in_play,
    owned_personalities,
    personalities_in_play,
    province_key_holding,
)
from yasuki_core.engine.rules.gold.cost import effective_gold_cost, unit_gold_cost
from yasuki_core.engine.rules.stats.card_values import effective_chi, effective_force
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.units.composition import followers_of, is_follower
from yasuki_core.engine.rules.vocabulary.decisions import (
    PickedTargets,
    PickLimit,
    TotalAtMost,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.gold.payment import offer_self_grant
from yasuki_core.engine.rules.state import GameState, claim_once_per_turn, used_this_turn
from yasuki_core.engine.rules.triggers import TriggerContext, choice_resolver, on
from yasuki_core.engine.rules.duel.focus_effects import focus_effect
from yasuki_core.engine.rules.duel.procedure import duel_in_progress, decided_duel
from yasuki_core.engine.rules.turn.structure import DUEL_CONSEQUENCES
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.units.membership import unit_of
from yasuki_core.engine.table import (
    DeckKey,
    Location,
    ZoneKey,
    ZoneRole,
    controller_of,
    location_of,
)
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.counters import MINUS_1F
from yasuki_core.engine.rules.rulebook.recruit import (
    meets_honor_requirement,
    recruit_effects,
    recruit_gold,
)
from yasuki_core.game_pieces.prints import (
    AttachmentPrint,
    HoldingPrint,
    PersonalityPrint,
    RingPrint,
)


# --- Commanding Favor ---


@favor_payer("commanding_favor", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _commanding_favor_favor_payer(game: GameState, card: L5RCard) -> list[Effect] | None:
    """ "Interrupt: Discard this Event from play to pay the action's :favor: cost."

    Implemented as a payer priced at discarding itself rather than as the printed Interrupt. The
    printed timing cannot be honored: costs are paid at step B of the Action Sequence and Interrupts
    are played at D. It pays the cost outright rather than substituting for a discard, so it is
    offered to a seat that holds no Favor at all.
    """
    return [Discard(card.id, card.owner)]


register_event_entry(
    "commanding_favor",
    timing=ActionTiming.DYNASTY,
    ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
)


# --- Desperate Melee ---

DESPERATE_MELEE_MOST_FOLLOWERS = 2
DESPERATE_MELEE_MOST_FOR_A_BERSERKER = 5


def _desperate_melee_targets(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Target your Personality": the one whose Gold Cost bounds what the melee reaches."""
    return [card.id for card in owned_personalities(game, source.owner)]


def _desperate_melee_followers(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Target and destroy ... enemy Followers": the Followers carried by the units facing you."""
    by_id = game.table.cards_by_id
    return [
        follower.id
        for enemy_id in opposing_units_in_battle(game, source.owner)
        for follower in followers_of(game, by_id[enemy_id])
    ]


def _desperate_melee_personality(game: GameState, picked: PickedTargets) -> L5RCard:
    """The Personality the first phrase targeted, whose Berserker keyword and Gold Cost the second
    phrase is read against."""
    return game.table.cards_by_id[picked[0][0]]


def _desperate_melee_count(
    game: GameState,
    node: ActionNode,
    source: L5RCard,
    picked: PickedTargets,
    offered: tuple[str, ...],
) -> tuple[int, int]:
    """ "one to two enemy Followers, or one to five enemy Followers if your Personality is a
    Berserker"."""
    personality = _desperate_melee_personality(game, picked)
    berserker = keywords.BERSERKER in effective_keywords(game, personality)
    return 1, DESPERATE_MELEE_MOST_FOR_A_BERSERKER if berserker else DESPERATE_MELEE_MOST_FOLLOWERS


def _desperate_melee_limits(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> tuple[PickLimit, ...]:
    """ "with total Gold Cost less than your Personality's"."""
    bound = effective_gold_cost(game, _desperate_melee_personality(game, picked)) - 1
    weights = tuple(
        (follower_id, effective_gold_cost(game, game.table.cards_by_id[follower_id]))
        for follower_id in _desperate_melee_followers(game, node, source, picked)
    )
    return (TotalAtMost(weights, bound, unit="GC"),)


def _desperate_melee_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """The enemy Followers die together, and then your Personality's own, which the card destroys
    whether or not the melee reached anything."""
    (personality,), followers = groups
    seat = source.owner
    dying = (followers, followers_of(game, personality))
    return [
        Simultaneously(tuple(Destroy(follower.id, seat) for follower in dead))
        for dead in dying
        if dead
    ]


register_ability(
    "desperate_melee",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_desperate_melee_targets,
                targeting_message="your Personality",
            ),
            TargetGroup(
                candidates=_desperate_melee_followers,
                count=_desperate_melee_count,
                limits=_desperate_melee_limits,
                targeting_message="the enemy Followers",
            ),
        ),
        effects_for_groups=_desperate_melee_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Dull Tanto ---


def _dull_tanto_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Every Personality on the board. The card says "a target Personality" and narrows it no
    further, so the controller's own are legal targets."""
    return [card.id for card in personalities_in_play(game)]


def _dull_tanto_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Two -1F tokens on the target, then destroy this Item. Two separate tokens rather than one
    worth -2F, so an effect that removes a single token removes only 1 Force."""
    return [
        AdjustCounter(target.id, MINUS_1F, 2),
        Destroy(source.id, source.owner),
    ]


register_ability(
    "dull_tanto",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_dull_tanto_targets,
        targeting_message="a Personality",
        effects=_dull_tanto_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Grim Reality ---

GRIM_REALITY_FORCE_PENALTY = 3

register_discipline(
    "grim_reality", disciplined(2), ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name)
)


def _grim_reality_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [
        card.id
        for card in (*personalities_in_play(game), *followers_in_play(game))
        if card.owner is not source.owner
    ]


def _grim_reality_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Evaluate("grim_reality", source.id, source.owner, (target.id,))]


@choice_resolver("grim_reality")
def _resolve_grim_reality(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "If its Force is 0, bow it; otherwise, give it -3F", read as the effect resolves."""
    (target_id,) = chosen
    if effective_force(game, game.table.cards_by_id[target_id]) == 0:
        return [Bow(target_id)]
    penalty = -GRIM_REALITY_FORCE_PENALTY
    return [GrantModifier(source_id, target_id, Stat.FORCE, penalty, Duration.UNTIL_END_OF_TURN)]


register_ability(
    "grim_reality",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_grim_reality_targets,
        targeting_message="an enemy Follower or Personality",
        effects=_grim_reality_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Houhou (Experienced) ---


HOUHOU_RANGED = 3
HOUHOU_HONOR = 2


def _houhou_experienced_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """Her Recruit's Gold, paid up front as the cost block. The Recruit it funds adds no charge of
    its own."""
    return recruit_gold(game, node, source)


def _houhou_experienced_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Herself, and only while she lies honorably dead and her Honor Requirement would let her
    back. A Houhou discarded out of a Province never died, and one who fell in disgrace died the
    wrong way."""
    if not honorably_dead(game, source) or not meets_honor_requirement(game, source):
        return []
    return [source.id]


def _houhou_experienced_shots(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """What her arrival may shoot: an attack's ordinary targets, asked of each other player's home
    rather than of an army. "Another player's home" is plural, so every other seat answers."""
    return tuple(
        target_id
        for other in game.table.seats
        if other is not seat
        for target_id in attack_targets_at(game, None, other)
    )


def _houhou_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Recruit her out of the discard, then shoot. The shot is evaluated rather than built here,
    because it reads the homes as they stand once she has arrived."""
    arrival = Recruit(source.id, from_province=None)
    return [
        *recruit_effects(game, arrival),
        Evaluate("houhou_experienced_shot", source.id, source.owner),
    ]


@choice_resolver("houhou_experienced_shot")
def _resolve_houhou_experienced_shot(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Offer the Ranged 3 she arrives with, which her controller may decline ("which may target").
    Nothing to shoot is no question, and neither is a Houhou who never arrived: the shot is what
    follows her entering play, so a Recruit that did not happen fires nothing."""
    houhou = game.table.cards_by_id[source_id]
    if not any(held is houhou for held in game.table.battlefield.cards):
        return []
    shots = _houhou_experienced_shots(game, seat)
    if not shots:
        return []
    return [Choose(seat, shots, 1, 1, "houhou_experienced_target", source_id, declinable=True)]


@choice_resolver("houhou_experienced_target", prompt="Choose what Houhou's Ranged 3 attacks")
def _resolve_houhou_experienced_target(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The shot, and after it the Honor it may earn. The target rides along, so the Honor answers
    for what this attack killed rather than for anything else the action destroyed."""
    if not chosen:
        return []
    return [
        RangedAttack(HOUHOU_RANGED, chosen[0], seat),
        Evaluate("houhou_experienced_honor", source_id, seat, (chosen[0],)),
    ]


@choice_resolver("houhou_experienced_honor")
def _resolve_houhou_experienced_honor(
    game: GameState,
    node: ActionNode,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Two Honor if the shot killed its target, read once it has resolved. A Personality takes his
    unit with him, so the one target answers "any cards"."""
    (target_id,) = chosen
    if not any(event.card_id == target_id for event in node.did(Destroyed)):
        return []
    return [GainHonor(seat, HOUHOU_HONOR, source_id=source_id)]


register_ability(
    "houhou_experienced",
    Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        cost=_houhou_experienced_cost,
        targets=_houhou_experienced_targets,
        effects=_houhou_experienced_effects,
        hits_every_target=True,
        located_at=(CardLocation.DISCARD,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- "Is That All?" ---


def _is_that_all_yours(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [card.id for card in owned_personalities(game, source.owner) if card.bowed]


def _is_that_all_feared(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return attack_targets(game, source, Fear)


def _is_that_all_fear_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "If this bowed an enemy Personality, straighten your Personality": the straightening
    follows the Fear's bow only if that bow happened."""
    (yours,), (feared,) = groups
    if not isinstance(feared.printed, PersonalityPrint):
        return [Fear(0, feared.id, source.owner, force_of=yours.id)]
    outcome = (To(Bow(feared.id), (Straighten(yours.id),)),)
    return [Fear(0, feared.id, source.owner, outcome=outcome, force_of=yours.id)]


def _is_that_all_destroy_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The attachment the action was from, while it is in play with 0 Gold Cost."""
    match node.answers:
        case ActionNode(action=ActivateAbility(card_id=card_id)):
            card = game.table.cards_by_id.get(card_id)
        case _:
            return []
    if card is None or not any(held is card for held in game.table.battlefield.cards):
        return []
    if not isinstance(card.printed, AttachmentPrint) or effective_gold_cost(game, card) != 0:
        return []
    return [card.id]


def _is_that_all_destroy_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Destroy(target.id, source.owner)]


register_ability(
    "is_that_all",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_is_that_all_yours, targeting_message="your bowed Personality"),
            TargetGroup(candidates=_is_that_all_feared, targeting_message=ATTACK_TARGET),
        ),
        effects_for_groups=_is_that_all_fear_effects,
        located_at=(CardLocation.HAND,),
        key="fear",
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)
register_ability(
    "is_that_all",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_is_that_all_destroy_targets,
        effects=_is_that_all_destroy_effects,
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
        key="destroy",
        printed_index=1,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Kakita Harudei, Drunkard ---

HARUDEI_USES_WITH_COMPASSION = 2


def _kakita_harudei_drunkard_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Enemy Personalities opposing Harudei with lower Chi than his."""
    own_chi = effective_chi(game, source)
    return [
        card_id
        for card_id in opposing_units_in_battle(game, source.owner)
        if effective_chi(game, game.table.cards_by_id[card_id]) < own_chi
    ]


def _kakita_harudei_drunkard_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Bow(target.id)]


def _kakita_harudei_drunkard_uses_per_turn(game: GameState, source: L5RCard) -> int:
    """Compassion: You may use Harudei's printed ability an additional time per turn."""
    return HARUDEI_USES_WITH_COMPASSION if has_compassion(game, source.owner, source) else 1


register_ability(
    "kakita_harudei_drunkard",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.IAIJUTSU}),
        cost=no_cost,
        targets=_kakita_harudei_drunkard_targets,
        targeting_message="an enemy Personality with lower Chi",
        effects=_kakita_harudei_drunkard_effects,
        uses_per_turn=_kakita_harudei_drunkard_uses_per_turn,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Kitsune Rumiko ---

RUMIKO_HONOR = 1
RUMIKO_HONOR_WITH_BEIKO = 2
BEIKO_SENSEI = "beiko_sensei"


@on(Dishonored, "kitsune_rumiko", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _kitsune_rumiko_dishonored(ctx: TriggerContext) -> list[Effect]:
    """If Rumiko is ever dishonorable, she commits seppuku. "If ever" is timed after the
    dishonoring (CR, "If" Triggers), and the seppuku is her own trait's doing."""
    if ctx.event.card_id != ctx.card.id:
        return []
    return seppuku(ctx.card.id, Trait(ctx.card.id))


def _kitsune_rumiko_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """Bow Rumiko, a cost Compassion has her ignore."""
    return [] if has_compassion(game, source.owner, source) else bow_cost(game, node, source)


def _kitsune_rumiko_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Gain 1 Honor, or 2 Honor if your Sensei is Beiko Sensei."""
    amount = (
        RUMIKO_HONOR_WITH_BEIKO if cards_named(game, source.owner, BEIKO_SENSEI) else RUMIKO_HONOR
    )
    return [GainHonor(source.owner, amount, personalities=(source.id,))]


register_ability(
    "kitsune_rumiko",
    Ability(
        timings=(ActionTiming.LIMITED,),
        cost=_kitsune_rumiko_cost,
        targets=itself,
        effects=_kitsune_rumiko_effects,
        hits_every_target=True,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Like a Twig ---

LIKE_A_TWIG_HONOR_LOSS = 3


@focus_effect("like_a_twig", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _like_a_twig_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, both Personalities use their Force as their duel stat, and the loser
    is destroyed." The CR names the duel stat per Personality, so each duelist is told to compare
    it (CR, Duel Stat)."""
    duel = duel_in_progress(game)
    return [
        *(
            GrantDuelStat(card.id, duel.duelist_of(seat), Stat.FORCE, DUEL_CONSEQUENCES)
            for seat in (duel.challenger, duel.challenged)
        ),
        DelayedEffect(Evaluate("like_a_twig_loser", card.id, card.owner), DUEL_CONSEQUENCES),
    ]


@choice_resolver("like_a_twig_loser")
def _resolve_like_a_twig_loser(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """A tie is lost by both duelists, so both are destroyed then."""
    duel = decided_duel(game)
    if duel is None:
        return []
    return [Destroy(duel.duelist_of(loser), seat) for loser in duel.outcome.losers]


def _like_a_twig_yours(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [card.id for card in owned_personalities(game, source.owner)]


def _like_a_twig_theirs(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """Enemy Personalities whose unit costs less in all than your targeted Personality's."""
    yours = unit_gold_cost(game, game.table.cards_by_id[picked[0][0]])
    return [
        card.id
        for card in personalities_in_play(game)
        if controller_of(game.table, card) is not source.owner
        and unit_gold_cost(game, card) < yours
    ]


def _like_a_twig_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "Bow your target Personality's unit to destroy ...": the destruction depends on every card
    of the unit actually bowing (CR, Independence of Effects), read once the bows have resolved.
    The Honor is lost whatever else happens."""
    (yours,), (theirs,) = groups
    seat = source.owner
    unit = tuple(card.id for card in unit_of(game, yours))
    return [
        *(Bow(card_id) for card_id in unit),
        Evaluate("like_a_twig_bowed", source.id, seat, (theirs.id, *unit)),
        GainHonor(seat, -LIKE_A_TWIG_HONOR_LOSS, source_id=source.id),
    ]


@choice_resolver("like_a_twig_bowed")
def _resolve_like_a_twig_bowed(
    game: GameState,
    node: ActionNode,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Destroy the enemy unit once every card of yours has bowed. Whether it carries an attachment
    of 1 or higher Gold Cost is read before it is destroyed, and your unit straightens only if the
    destruction happened."""
    theirs, *yours = chosen
    bowed = {event.card_id for event in node.did(Bowed)}
    if not bowed.issuperset(yours):
        return []
    personality, *attachments = unit_of(game, game.table.cards_by_id[theirs])
    unit = (personality, *attachments)
    destroyed = Simultaneously(tuple(Destroy(card.id, seat) for card in unit))
    if any(effective_gold_cost(game, card) >= 1 for card in attachments):
        return [destroyed]
    straighten = Evaluate("like_a_twig_destroyed", source_id, seat, (theirs, *yours))
    return [destroyed, straighten]


@choice_resolver("like_a_twig_destroyed")
def _resolve_like_a_twig_destroyed(
    game: GameState,
    node: ActionNode,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "If the destroyed unit had no attachments in it with 1 or higher Gold Cost, straighten
    your unit." """
    theirs, *yours = chosen
    if not any(event.card_id == theirs for event in node.did(Destroyed)):
        return []
    return [Straighten(card_id) for card_id in yours]


register_ability(
    "like_a_twig",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_like_a_twig_yours, targeting_message="your Personality"),
            TargetGroup(
                candidates=_like_a_twig_theirs,
                targeting_message="an enemy Personality whose unit costs less",
            ),
        ),
        effects_for_groups=_like_a_twig_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Outlying Farms ---


OUTLYING_FARMS_GRANT = 2

register_self_grant(
    "outlying_farms",
    OUTLYING_FARMS_GRANT,
    ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
)


@on(ProducingGold, "outlying_farms", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _outlying_farms_producing_gold(ctx: TriggerContext) -> list[Effect]:
    """ "Before this Holding bows to produce Gold, you may give it +2GP." Offered in the window, so
    the grant is inside the yield the bow reads."""
    return offer_self_grant(
        ctx,
        f"Give Outlying Farms +{OUTLYING_FARMS_GRANT}GP? It is destroyed after it bows.",
        "outlying_farms_grant",
    )


@choice_resolver("outlying_farms_grant")
def _resolve_outlying_farms_grant(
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
            card.id,
            card.id,
            Stat.GOLD_PRODUCTION,
            OUTLYING_FARMS_GRANT,
            Duration.UNTIL_END_OF_TURN,
        )
    ]


@on(ProducedGold, "outlying_farms", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _outlying_farms_produced_gold(ctx: TriggerContext) -> list[Effect]:
    """ "...if you did, destroy it after it bows." The price waits for the bow, so the Gold the
    grant bought reaches the pool before the card leaves play."""
    if ctx.event.card_id != ctx.card.id or not used_this_turn(ctx.game, ctx.card, SELF_GRANT):
        return []
    return [Destroy(ctx.card.id, Trait(ctx.card.id))]


# --- Repairing the Ruins ---


def _repairing_the_ruins_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Non-Unique Holdings in the seat's Dynasty deck or discard pile that they control no copy
    of."""
    seat = source.owner
    held = {card.printed_id for card in owned_holdings(game, seat)}
    searched = [
        *game.table.decks[DeckKey(seat, Side.DYNASTY)].cards,
        *game.table.zones[ZoneKey(seat, ZoneRole.DYNASTY_DISCARD)].cards,
    ]
    return [
        card.id
        for card in searched
        if isinstance(card.printed, HoldingPrint)
        and not card.printed.is_unique
        and card.printed_id not in held
    ]


def _repairing_the_ruins_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Discard the Event and put the found Holding in the Province it vacated, permanently +1 Gold
    Cost unless it came from the discard pile."""
    province = province_key_holding(game, source.owner, source.id)
    if province is None:
        return []
    # The discard is an effect rather than a cost: a cost resolves first, and the Province is read
    # off the Event, which by then is no longer in one.
    effects = [Discard(source.id, source.owner), PlaceInProvince(target.id, province)]
    discard = game.table.zones[ZoneKey(source.owner, ZoneRole.DYNASTY_DISCARD)]
    from_discard = any(card.id == target.id for card in discard.cards)
    if not from_discard:
        effects.append(GrantModifier(source.id, target.id, Stat.GOLD_COST, 1, Duration.PERMANENT))
    return effects


register_ability(
    "repairing_the_ruins",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.ECONOMIC}),
        cost=no_cost,
        targets=_repairing_the_ruins_targets,
        targeting_message="a non-Unique Holding of which you do not control any copies",
        effects=_repairing_the_ruins_effects,
        located_at=(CardLocation.PROVINCE,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Siege of the Great Wall ---

register_event_entry(
    "siege_of_the_great_wall", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name)
)


# --- Tao Defenders ---


@equips_from_discard("tao_defenders", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _tao_defenders_equips_from_discard(game: GameState, card: L5RCard) -> bool:
    """Compassion: The rulebook Equip ability may target this Follower in the discard pile."""
    return has_compassion(game, card.owner, card)


def _tao_defenders_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The non-Shadowlands Rings in your discard pile, as the Follower's action counts them."""
    asking = Asking.action(source)
    return [
        card.id
        for card in game.table.zones[ZoneKey(source.owner, ZoneRole.FATE_DISCARD)].cards
        if counts_as(game, card, RingPrint, asking)
        and keywords.SHADOWLANDS not in effective_keywords(game, card)
    ]


def _tao_defenders_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [MoveToHand(target.id, source.owner), Destroy(source.id, source.owner)]


register_ability(
    "tao_defenders",
    Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        cost=no_cost,
        targets=_tao_defenders_targets,
        targeting_message="a non-Shadowlands Ring in your discard pile",
        effects=_tao_defenders_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- The Forgotten ---


FORGOTTEN_DEAD = "zombie_follower_rtr"
FORGOTTEN_HONOR_LOSS = 2


def _the_forgotten_entered_play_or_destroyed(ctx: TriggerContext) -> list[Effect]:
    """Lose 2 Honor and Equip another of the dead to a Personality.

    The Honor is lost whether or not there is anyone left to carry them, since the card asks for no
    target before charging it.
    """
    if ctx.event.card_id != ctx.card.id:
        return []
    seat = ctx.card.owner
    dead = ctx.game.table.creatable_tokens[FORGOTTEN_DEAD]
    effects: list[Effect] = [GainHonor(seat, -FORGOTTEN_HONOR_LOSS, source_id=ctx.card.id)]
    bearers = tuple(bearer.id for bearer in creation_targets(ctx.game, seat, dead))
    if bearers:
        effects.append(Choose(seat, bearers, 1, 1, "the_forgotten", ctx.card.id))
    return effects


# "After this Follower enters play or is destroyed" is one clause, so one handler on both events.
on(EnteredPlay, "the_forgotten", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))(
    _the_forgotten_entered_play_or_destroyed
)
on(Destroyed, "the_forgotten", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))(
    _the_forgotten_entered_play_or_destroyed
)


@choice_resolver("the_forgotten", prompt="Attach the Undead Follower to your target Personality")
def _resolve_the_forgotten(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [CreateToken(FORGOTTEN_DEAD, seat, source_id, attach_to=chosen[0])]


# --- The Hida Ryokans ---

RYOKANS_COURAGE_DISCOUNT = 2


def _the_hida_ryokans_price(game: GameState, follower: L5RCard, personality: L5RCard) -> int:
    """The amount the Ryokans has to pay for ``follower`` to be Equipped to ``personality``: the
    Follower's Gold Cost less the Equip discount either card's text grants, "paying :g2: less if
    the Follower has Courage or the Personality has another Courage Follower attached". An Equip
    used as an effect checks the Gold Cost against what its action paid (CR, Equip), so a seat's
    discount on Equip actions does not apply."""
    others = (card for card in followers_of(game, personality) if card is not follower)
    courage = has_keyword(game, follower, keywords.COURAGE) or any(
        has_keyword(game, other, keywords.COURAGE) for other in others
    )
    discount = equip_discount_onto(game, personality, follower)
    if courage:
        discount += RYOKANS_COURAGE_DISCOUNT
    return max(0, effective_gold_cost(game, follower) - discount)


def _the_hida_ryokans_pairings(
    game: GameState, source: L5RCard
) -> list[tuple[L5RCard, L5RCard, int]]:
    """Each Follower in your hand with each of your opposed Personalities who would take it, and
    what that Equip costs."""
    by_id = game.table.cards_by_id
    opposed = [by_id[card_id] for card_id in opposed_units_in_battle(game, source.owner)]
    return [
        (follower, personality, _the_hida_ryokans_price(game, follower, personality))
        for follower in cards_in_hand(game, source.owner)
        if is_follower(follower)
        for personality in opposed
        if may_attach(game, personality, follower)
    ]


def _the_hida_ryokans_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """The :X: is declared first, and the Equip it pays for is targeted against it (CR, Action
    Sequence steps B and C). Only an amount some Equip costs is offered (CR, Good Faith)."""
    reach = declarable_gold(game, source)
    amounts = sorted(
        {price for _, _, price in _the_hida_ryokans_pairings(game, source) if price <= reach}
    )
    question = "How much Gold do you spend on The Hida Ryokans?"
    return [declare_amount(game, source, tuple(amounts), question)]


def _the_hida_ryokans_followers(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A target Follower from your hand" that some opposed Personality takes for the amount."""
    paid = declared_amount(node)
    return list(
        dict.fromkeys(
            follower.id
            for follower, _, price in _the_hida_ryokans_pairings(game, source)
            if price == paid
        )
    )


def _the_hida_ryokans_personalities(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Your target opposed Personality" who takes the chosen Follower for the amount."""
    (follower_id,) = picked[0]
    paid = declared_amount(node)
    return [
        personality.id
        for follower, personality, price in _the_hida_ryokans_pairings(game, source)
        if follower.id == follower_id and price == paid
    ]


def _the_hida_ryokans_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """Equip the Follower to the Personality, its Gold Cost checked against the amount paid
    (CR, Equip)."""
    (follower,), (personality,) = groups
    if _the_hida_ryokans_price(game, follower, personality) != declared_amount(node):
        return []
    return [AttachCard(follower.id, personality.id, equip=True)]


register_ability(
    "the_hida_ryokans",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_the_hida_ryokans_cost,
        target_groups=(
            TargetGroup(
                candidates=_the_hida_ryokans_followers,
                targeting_message="a Follower from your hand",
            ),
            TargetGroup(
                candidates=_the_hida_ryokans_personalities,
                targeting_message="your opposed Personality",
            ),
        ),
        effects_for_groups=_the_hida_ryokans_effects,
        targets_after_cost=True,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- The Unicorn Expedition ---

# The two Invest traits as printed, each its price and what it adds to the move. Either may be
# paid, or both together, on top of the action (CR, Invest).
UNICORN_EXPEDITION_STRAIGHTEN = "Invest 3: Straighten the target's unit as they move."
UNICORN_EXPEDITION_FOLLOW_UP = (
    "Invest 2: Take an additional action from a card in the target's unit after they move."
)
UNICORN_EXPEDITION_INVESTS = ((UNICORN_EXPEDITION_FOLLOW_UP, 2), (UNICORN_EXPEDITION_STRAIGHTEN, 3))
UNICORN_EXPEDITION_INVEST = "the_unicorn_expedition_invest"


def _the_unicorn_expedition_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Your Personalities away from the current battlefield, while an enemy unit there would
    oppose them."""
    attack = game.attack
    if attack is None or attack.current is None or not opposing_units_in_battle(game, source.owner):
        return []
    return [
        card.id
        for card in owned_personalities(game, source.owner)
        if location_of(game.table, card).battlefield != attack.current
    ]


def _the_unicorn_expedition_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """If they would be opposed, move the target to the current battlefield, with what each Invest
    the action was paid with adds. Both depend on the move happening, and the straightening is part
    of the same occurrence as the move."""
    if not opposing_units_in_battle(game, source.owner):
        return []
    invested = declared_options(node)
    straighten = UNICORN_EXPEDITION_STRAIGHTEN in invested
    unit = unit_of(game, target)
    move = Move(target.id, Location.at_battlefield(game.attack.current))
    contingent: list[Effect] = []
    if straighten:
        contingent.extend(Straighten(card.id) for card in unit)
    if UNICORN_EXPEDITION_FOLLOW_UP in invested:
        follow_ups = frozenset(
            ActivateAbility(card.id, ability.key)
            for card in unit
            for ability in abilities_for(game, card)
        )
        contingent.append(AdditionalAction(source.owner, source.id, follow_ups))
    if not contingent:
        return [move]
    moved = To(move, tuple(contingent))
    return [Simultaneously((moved,))] if straighten else [moved]


def _the_unicorn_expedition_invest_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """Ask which Invests to pay on top of the action, offering only what the seat can raise: each
    one it can afford, and both when it can afford the two together."""
    reach = reachable_gold(game, source.owner)
    affordable = tuple(line for line, price in UNICORN_EXPEDITION_INVESTS if price <= reach)
    both = sum(price for _, price in UNICORN_EXPEDITION_INVESTS) <= reach
    return [
        AskOption(
            source.owner,
            affordable,
            "Which Invests do you pay?",
            UNICORN_EXPEDITION_INVEST,
            source.id,
            maximum=2 if both else 1,
        )
    ]


@choice_resolver(UNICORN_EXPEDITION_INVEST)
def _the_unicorn_expedition_invest_paid(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Declare the Invests ticked, and pay them as one payment."""
    invested = sum(price for line, price in UNICORN_EXPEDITION_INVESTS if line in chosen)
    name = game.table.cards_by_id[source_id].name
    return [DeclareOptions(chosen), PayGold(seat, invested, f"{name} Invest")]


_THE_UNICORN_EXPEDITION = Ability(
    timings=(ActionTiming.BATTLE,),
    cost=no_cost,
    targets=_the_unicorn_expedition_targets,
    targeting_message="your Personality at any location",
    effects=_the_unicorn_expedition_effects,
    battle_designators=frozenset({BattleDesignator.ABSENT}),
    targets_any_location=True,
    located_at=(CardLocation.HAND,),
    key="battle",
    ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
)

register_ability("the_unicorn_expedition", _THE_UNICORN_EXPEDITION)
register_ability(
    "the_unicorn_expedition",
    replace(
        _THE_UNICORN_EXPEDITION,
        key="invest",
        label="Invest",
        cost=_the_unicorn_expedition_invest_cost,
    ),
)


# --- Unity of Spirit ---

UNITY_BONUS = 2
UNITY_FORCE = f"+{UNITY_BONUS}F"
UNITY_CHI = f"+{UNITY_BONUS}C"


def _unity_of_spirit_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return list(opposed_units_in_battle(game, source.owner))


def _unity_of_spirit_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Straighten the target, and offer a Yojimbo +2F or +2C."""
    straightened: list[Effect] = [Straighten(target.id)]
    if keywords.YOJIMBO not in effective_keywords(game, target):
        return straightened
    offer = AskOption(
        source.owner,
        (UNITY_FORCE, UNITY_CHI),
        f"Give {target.name} which?",
        "unity_of_spirit_bonus",
        source.id,
        resolver_context=(target.id,),
    )
    return [*straightened, offer]


@choice_resolver("unity_of_spirit_bonus")
def _resolve_unity_of_spirit_bonus(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    if not chosen:
        return []
    stat = Stat.FORCE if chosen[0] == UNITY_FORCE else Stat.CHI
    yojimbo_id = resolver_context[0]
    return [GrantModifier(source_id, yojimbo_id, stat, UNITY_BONUS, Duration.UNTIL_END_OF_TURN)]


register_ability(
    "unity_of_spirit",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_unity_of_spirit_targets,
        targeting_message="your opposed Personality",
        effects=_unity_of_spirit_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


def _unity_of_spirit_applies(game: GameState, source: L5RCard, effect: AttackEffect) -> bool:
    """The attack targets your Yojimbo and you control a Courtier or Shugenja."""
    target = game.table.cards_by_id.get(effect.target_id)
    return (
        target is not None
        and target in owned_personalities(game, source.owner)
        and keywords.YOJIMBO in effective_keywords(game, target)
        and any(
            has_keyword(game, card, keywords.COURTIER) or has_keyword(game, card, keywords.SHUGENJA)
            for card in owned_personalities(game, source.owner)
        )
    )


def _unity_of_spirit_interrupt(
    game: GameState, source: L5RCard, effect: AttackEffect
) -> Interruption:
    return Interruption(Negated(effect))


register_interrupt(
    "unity_of_spirit",
    Interrupt(
        printed_index=1,
        answers=MeleeAttack | RangedAttack,
        interrupt=_unity_of_spirit_interrupt,
        applies=_unity_of_spirit_applies,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Verdant Wilds ---


def _verdant_wilds_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The controller's own bowed cards in play: "your target card" is one this seat owns.

    Narrowed to the bowed because straightening presupposes one, and no further. A card another card
    forbids to straighten stays on the list, since that prohibition is the other card's to enforce
    when the effect resolves, not this one's to read while choosing targets.
    """
    return [card.id for card in cards_in_play(game, source.owner) if card.bowed]


def _verdant_wilds_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Straighten(target.id)]


register_ability(
    "verdant_wilds",
    Ability(
        printed_index=1,
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_verdant_wilds_targets,
        targeting_message="your card",
        effects=_verdant_wilds_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)
