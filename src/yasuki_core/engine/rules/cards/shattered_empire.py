from functools import cache
from yasuki_core.engine.rules.abilities.activation import ResolveAbility
from yasuki_core.engine.rules.abilities.costs import (
    bow_parent_cost,
    declare_amount,
    declared_amount,
    register_bow_waiver,
)
from yasuki_core.engine.rules.abilities.idioms import (
    ask_whose_honor_moves,
    clan_player,
    declarable_gold,
    one_wealth,
    register_terrain,
)
from yasuki_core.engine.rules.rulebook.entry_state import EntryState, entry_state
from yasuki_core.engine.rules.abilities.registry import (
    invest_amounts,
    printed_ability_line,
)
from yasuki_core.engine.rules.action_record import action_keywords
from yasuki_core.engine.rules.attack_effects import attack_strength_against
from yasuki_core.engine.rules.board.clans import is_clan, seat_alignment_name
from yasuki_core.engine.rules.board.queries import (
    different_elements,
    outnumbered_at,
    owned_carrying,
    owned_holdings,
    remaining_look,
    ring_elements,
    sincerity_seed_targets,
)
from yasuki_core.engine.rules.board.seats import has_compassion, opposing_seats, seat_stronghold
from yasuki_core.engine.rules.duel.procedure import (
    challenge_can_be_made,
    challenge_costs,
    challenge_is_legal,
    duel_decided_by,
)
from yasuki_core.engine.rules.effects import (
    AlternateEffects,
    Arrange,
    AskDistribution,
    AskOption,
    AttackEffect,
    Banish,
    CounterOnAttachedProvince,
    CreateBattle,
    EndDuel,
    GrantConditionalModifier,
    GrantKeyword,
    GrantMinimum,
    GrantPriority,
    GrantStatChangeNegation,
    NegateAction,
    PayFavorCost,
    PayGold,
    PlaceOnDeck,
    PutIntoPlay,
    RevokeGrants,
    SpendSeatOncePerTurn,
    StartDuel,
    TakeFavor,
    Unpayable,
    honor_loss_reduced_by,
    register_honor_loss_reduction,
)
from yasuki_core.engine.rules.gold.cost import unit_gold_cost
from yasuki_core.engine.rules.gold.payment import can_afford
from yasuki_core.engine.rules.gold.production import gold_handler
from yasuki_core.engine.rules.interrupts import held_action_targets, legal_substitutes
from yasuki_core.engine.rules.legality import location_permits
from yasuki_core.engine.rules.rulebook.equip import (
    attach_restriction,
    equip_discount,
    equips_from_discard,
)
from yasuki_core.engine.rules.rulebook.favor_payment import favor_cost
from yasuki_core.engine.rules.rulebook.kharmic import (
    KHARMIC_COST,
    KHARMIC_DRAW,
    KHARMIC_REFILL,
    is_kharmic_action,
    kharmic_ability,
)
from yasuki_core.engine.rules.rulebook.lobby import LOBBIED_TAG
from yasuki_core.engine.rules.rulebook.looks import PUT_BACK_ON_TOP, PUT_ON_BOTTOM
from yasuki_core.engine.rules.rulebook.recruit import (
    recruit_card,
    recruit_from_its_province,
    recruit_gold,
    recruitable,
    refill_face_up,
)
from yasuki_core.engine.rules.rulebook.recruit_restrictions import register_recruit_restriction
from yasuki_core.engine.rules.state import seat_once_key
from yasuki_core.engine.rules.state_based_actions import ThresholdShift, register_threshold_shift
from yasuki_core.engine.rules.stats.calculation import effective_stat
from yasuki_core.engine.rules.stats.checked import considered_stat
from yasuki_core.engine.rules.stats.conditions import condition_holds
from yasuki_core.engine.rules.turn.structure import BEGINNING_OF_COMBAT
from yasuki_core.engine.rules.units.composition import followers_of, in_a_unit, unit_force
from yasuki_core.engine.rules.units.membership import shares_unit, unit_of
from yasuki_core.engine.rules.vocabulary.game_events import (
    BattleEnded,
    CardDiscarded,
    Destroyed,
    ProvinceDestroying,
)
from yasuki_core.engine.rules.vocabulary.modifiers import (
    Condition,
    EnlightenmentExclusion,
    SeatAbilityGrant,
    StatChanges,
)
from yasuki_core.game_pieces.counters import PLUS_1F_PLUS_1C, SINCERITY, WALL, counter_from_key
from yasuki_core.game_pieces.prints import StrongholdPrint
from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId, Trait
from yasuki_core.engine.rules.abilities.costs import bow_cost, ignoring_bow_costs, no_cost
from yasuki_core.engine.rules.abilities.idioms import (
    plays_clan,
    register_condition_entry,
    YuWidening,
    register_granted_yu,
    register_entry,
    register_event_entry,
    register_ring,
    enemy_units_ever_present,
    register_trait_entry,
    register_yu_widening,
    resolved_favor_actions,
)
from yasuki_core.engine.rules.abilities.model import (
    InterruptLimit,
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    InvestAbility,
    TargetGroup,
    itself,
    once_tag,
)
from yasuki_core.engine.rules.abilities.registry import (
    before_entering_play,
    granted_ability,
    granted_interrupt,
    printed_abilities,
    printed_interrupt,
    printed_line_without_cost,
    register_ability,
    register_cannot_attack,
    register_interrupt,
    register_invest,
)
from yasuki_core.engine.rules.vocabulary.actions import (
    Action,
    ActionTiming,
    ActivateAbility,
    BattleDesignator,
    PlayInterrupt,
    PlayStrategy,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    OneGroup,
    PickedTargets,
    PickLimit,
)
from yasuki_core.engine.rules.board.clans import card_alignments
from yasuki_core.engine.rules.board.seats import (
    cards_in_hand,
    cards_in_play,
    fate_cards_in_play,
    seat_wind,
)
from yasuki_core.engine.rules.board.counts_as import (
    AskedBy,
    Asking,
    CountsAs,
    anywhere,
    counts_as,
    register_counts_as,
)
from yasuki_core.engine.rules.board.queries import (
    ATTACK_TARGET,
    army_at,
    attack_targeting,
    attack_targets,
    equipped_from_hand_since_last_turn,
    controls_terrain_at,
    followers_in_play,
    has_keyword,
    in_army_with,
    opposed_units_in_battle,
    opposing_units_in_battle,
    owned_personalities,
    personalities_in_play,
    province_zones,
    register_attacks_past_followers,
    rings_in_play,
    rings_to_search,
    top_of_deck,
    units_at,
)
from yasuki_core.engine.rules.effects import (
    Discard,
    MoveToHand,
    Show,
    AdditionalAction,
    AdjustCounter,
    Ask,
    AskAmount,
    Bow,
    Choose,
    CreateToken,
    DelayedEffect,
    DelayStraighten,
    Destroy,
    DiscardFromHand,
    Dishonor,
    DrawCard,
    Effect,
    EndLook,
    Evaluate,
    Fear,
    GainHonor,
    GrantAbility,
    GrantDuelStat,
    GrantModifier,
    GrantNegation,
    GrantSeatAbility,
    LookAtTop,
    MeleeAttack,
    Move,
    MoveToDeck,
    Negated,
    RangedAttack,
    Rehonor,
    seppuku,
    ShuffleDeck,
    Simultaneously,
    SpendOncePerTurn,
    Straighten,
    To,
)
from yasuki_core.engine.rules.gold.discounts import recruit_discount
from yasuki_core.engine.rules.rulebook.lobby import lobby_bar, lobby_bonus_grant
from yasuki_core.engine.rules.rulebook.recruit import proclaim_gain
from yasuki_core.engine.rules.stats.card_values import (
    effective_chi,
    effective_force,
    effective_personal_honor,
)
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords, keyword_grant
from yasuki_core.engine.rules.stats.calculation import unbounded_stat
from yasuki_core.engine.rules.stats.stat_grants import card_stat_grant, province_stat_grant
from yasuki_core.engine.rules.stats.stat_limits import Limits, NO_LIMITS, card_stat_limit
from yasuki_core.engine.rules.action_record import action_round
from yasuki_core.engine.rules.interrupts import held_action_timings, INTERRUPT_TAG, answered_by
from yasuki_core.engine.rules.legality import permitted_timings_in
from yasuki_core.engine.rules.triggers import (
    TriggerContext,
    action_recruited,
    choice_resolver,
    given_by_effect,
    on,
)
from yasuki_core.engine.rules.units.composition import is_follower
from yasuki_core.engine.rules.duel.focus_effects import focus_effect
from yasuki_core.engine.rules.duel.procedure import duel_in_progress, decided_duel, decided_outcome
from yasuki_core.engine.rules.turn.structure import (
    ADDITIONAL_ACTION_SPENT,
    BEGINNING_OF_TURN,
    DUEL_CONSEQUENCES,
    END_OF_BATTLE,
    END_OF_TURN,
)
from yasuki_core.engine.rules.units.membership import attached_to, attachments_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Negation, Stat
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Boundary
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    BattleResolved,
    BattleSegmentStarted,
    Bowed,
    DuelDeclared,
    DuelResolved,
    EnteredPlay,
    FavorDiscarded,
    HonorChanged,
    TurnBoundary,
)
from yasuki_core.engine.rules.rulebook.equip import creation_targets, weapons_on
from yasuki_core.engine.rules.rulebook.discipline import discipline_grant, in_discard_pile
from yasuki_core.engine.rules.rulebook.joining import register_join_restriction
from yasuki_core.engine.rules.state import GameState, used_this_turn
from yasuki_core.engine.table import (
    DeckKey,
    Location,
    ZoneKey,
    ZoneRole,
    controller_of,
    location_of,
)
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.counters import MASTERWORK
from yasuki_core.game_pieces.constants import AttachmentType, Side
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AttachmentPrint,
    PersonalityPrint,
    RingPrint,
)


# --- Agasha Beiru ---


def _agasha_beiru_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Fortifications in the seat's Dynasty discard pile."""
    discard = game.table.zones[ZoneKey(source.owner, ZoneRole.DYNASTY_DISCARD)].cards
    return [card.id for card in discard if keywords.FORTIFICATION in effective_keywords(game, card)]


def _agasha_beiru_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Recruit the Fortification out of the discard pile, then wall the Province it landed on.

    Entering play from anywhere but a Province, it asks its controller which Province to attach
    to (CR, Fortification), so the token names the card rather than a
    Province and reads the answer once the choice has been made.
    """
    return [
        *recruit_card(game, target),
        CounterOnAttachedProvince(target.id, WALL, 1),
    ]


register_ability(
    "agasha_beiru",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.EARTH}),
        cost=bow_cost,
        targets=_agasha_beiru_targets,
        targeting_message="a Fortification in your discard pile",
        effects=_agasha_beiru_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Aligned with the Elements ---


def _aligned_with_the_elements_rings(game: GameState, source: L5RCard, *, bowed: bool) -> list[str]:
    return [
        card.id
        for card in rings_in_play(game, source.owner, Asking.action(source))
        if card.bowed is bowed
    ]


def _aligned_with_the_elements_bare_enemies(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """The enemy cards without attachments the action may target where they stand. A Stronghold is
    left out, as Ring of Fire's same wording leaves it out."""
    return tuple(
        card.id
        for card in game.table.battlefield.cards
        if card.owner is not seat
        and not isinstance(card.printed, StrongholdPrint)
        and not attachments_of(game, card)
        and location_permits(game, card)
    )


def _aligned_with_the_elements_attachments(game: GameState) -> tuple[str, ...]:
    """Every attachment the action may target where it stands, either seat's."""
    return tuple(
        card.id
        for card in game.table.battlefield.cards
        if isinstance(card.printed, AttachmentPrint)
        and attached_to(game, card) is not None
        and location_permits(game, card)
    )


def _aligned_with_the_elements_bow_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Your unbowed Rings, once there is an enemy card without attachments to bow."""
    if not _aligned_with_the_elements_bare_enemies(game, source.owner):
        return []
    return _aligned_with_the_elements_rings(game, source, bowed=False)


def _aligned_with_the_elements_bow_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Bow your target unbowed Ring to bow a target enemy card": a Ring bowed by the time this
    resolves bows nothing, so nothing else happens (CR, To)."""
    if target.bowed:
        return []
    enemies = _aligned_with_the_elements_bare_enemies(game, source.owner)
    return [
        Bow(target.id),
        Choose(source.owner, enemies, 1, 1, "aligned_with_the_elements_bow", source.id),
    ]


@choice_resolver(
    "aligned_with_the_elements_bow", prompt="Bow a target enemy card without attachments"
)
def _resolve_aligned_with_the_elements_bow(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Bow(chosen[0])]


def _aligned_with_the_elements_straighten_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Your bowed Rings, once there is an attachment to target with one."""
    if not _aligned_with_the_elements_attachments(game):
        return []
    return _aligned_with_the_elements_rings(game, source, bowed=True)


def _aligned_with_the_elements_straighten_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    attachments = _aligned_with_the_elements_attachments(game)
    return [
        Choose(source.owner, attachments, 1, 1, "aligned_with_the_elements_straighten", target.id)
    ]


@choice_resolver("aligned_with_the_elements_straighten", prompt="Target an attachment")
def _resolve_aligned_with_the_elements_straighten(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Straighten them": the Ring, which stands as the choice's source, and the attachment."""
    return [Straighten(source_id), Straighten(chosen[0])]


register_ability(
    "aligned_with_the_elements",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_aligned_with_the_elements_bow_targets,
        targeting_message="your unbowed Ring",
        effects=_aligned_with_the_elements_bow_effects,
        located_at=(CardLocation.HAND,),
        key="bow",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)
register_ability(
    "aligned_with_the_elements",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_aligned_with_the_elements_straighten_targets,
        targeting_message="your bowed Ring",
        effects=_aligned_with_the_elements_straighten_effects,
        located_at=(CardLocation.HAND,),
        key="straighten",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ambush ---

AMBUSH_HONOR_LOSS = 5


def _ambush_yours(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Target your unbowed Personality"."""
    return [card.id for card in owned_personalities(game, source.owner) if not card.bowed]


def _ambush_theirs(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "and another player's Personality", bowed or not: he is assigned "even if he is bowed"."""
    return [card.id for card in personalities_in_play(game) if card.owner is not source.owner]


def _ambush_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """Create the battlefield, assign both Personalities, fight there after this action resolves,
    and lose 5 Honor after the battle ends."""
    (yours,), (theirs,) = groups
    return [
        CreateBattle(
            attacker=source.owner,
            attacking=(yours.id,),
            defending=(theirs.id,),
            sealed=True,
        ),
        DelayedEffect(
            effect=GainHonor(source.owner, -AMBUSH_HONOR_LOSS, source_id=source.id),
            until=END_OF_BATTLE,
        ),
    ]


register_ability(
    "ambush",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_ambush_yours,
                targeting_message="your unbowed Personality",
            ),
            TargetGroup(
                candidates=_ambush_theirs,
                targeting_message="another player's Personality",
            ),
        ),
        effects_for_groups=_ambush_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ancient Tome ---

# "Open, :g3:, :bow:", as the card prints it.
ANCIENT_TOME_COST = 3


def _ancient_tome_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [PayGold(source.owner, ANCIENT_TOME_COST, source.name), *bow_cost(game, node, source)]


def _ancient_tome_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner)]


register_ability(
    "ancient_tome",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_ancient_tome_cost,
        targets=itself,
        effects=_ancient_tome_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ashigaru Spearmen ---

SPEARMEN_RANGED = 1


@on(EnteredPlay, "ashigaru_spearmen", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _ashigaru_spearmen_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Follower enters play from your hand, offer the extra card the turn's end draws.

    Equipping from hand is the only arrival the card names, so one attached by an effect from
    anywhere else offers nothing.
    """
    if ctx.event.card_id != ctx.card.id or not ctx.event.from_hand:
        return []
    return [
        Ask(
            ctx.card.owner,
            "Draw an additional card when this turn ends?",
            "ashigaru_spearmen",
            subjects=(ctx.card.id,),
            source_id=ctx.card.id,
        )
    ]


@choice_resolver("ashigaru_spearmen")
def _resolve_ashigaru_spearmen(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The draw waits for the end of the turn rather than happening now. A Spearmen that leaves
    play in between still draws because the card ties the draw to the turn ending, not to itself."""
    if not chosen:
        return []
    return [DelayedEffect(DrawCard(seat), END_OF_TURN)]


def _ashigaru_spearmen_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [RangedAttack(SPEARMEN_RANGED, target.id, source.owner)]


register_ability(
    "ashigaru_spearmen",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_ashigaru_spearmen_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Banish All Doubt ---

BANISH_ALL_DOUBT_LOOK = 4


def _banish_all_doubt_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Look at the top four and take one. An empty deck leaves nothing to do."""
    seat = source.owner
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, BANISH_ALL_DOUBT_LOOK)
    if not seen:
        return []
    return [
        LookAtTop(seat, fate, len(seen)),
        Choose(seat, seen, 1, 1, "banish_all_doubt", source.id),
    ]


@choice_resolver("banish_all_doubt", prompt="Put one of them in your hand", pick="Put in your hand")
def _resolve_banish_all_doubt(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The other three go on the bottom in the order the seat gives."""
    rest = tuple(card_id for card_id in remaining_look(game) if card_id not in chosen)
    taken = [MoveToHand(card_id, seat) for card_id in chosen]
    if not rest:
        return [*taken, EndLook()]
    return [*taken, Arrange(seat, rest, PUT_ON_BOTTOM, source_id, to_bottom=True)]


register_ability(
    "banish_all_doubt",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.TACTICAL}),
        cost=no_cost,
        targets=itself,
        hits_every_target=True,
        effects=_banish_all_doubt_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Berserker Rage ---

BERSERKER_RAGE_MULTIPLE = 2
BERSERKER_RAGE_TURNS = 2


def _berserker_rage_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """ "Your target opposed Berserker Personality"."""
    return [
        card_id
        for card_id in opposed_units_in_battle(game, source.owner)
        if has_keyword(game, game.table.cards_by_id[card_id], keywords.BERSERKER)
    ]


def _berserker_rage_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Set your target opposed Berserker Personality's Force equal to twice their printed Force
    until the battle ends. The target bows when the battle ends, an effect that cannot be negated,
    and cannot straighten before your second turn from now begins."

    The Force is set by the bonus or penalty that reaches it, measured from the target's Force
    before its minimum and maximum (CR, Setting Stats to Values)."""
    twice_printed = BERSERKER_RAGE_MULTIPLE * (target.force or 0)
    change = twice_printed - unbounded_stat(game, target, Stat.FORCE)
    force = [GrantModifier(source.id, target.id, Stat.FORCE, change, END_OF_BATTLE)]
    return [
        *(force if change else []),
        DelayedEffect(Bow(target.id, negatable=False), END_OF_BATTLE),
        DelayStraighten(target.id, until=BEGINNING_OF_TURN, turns=BERSERKER_RAGE_TURNS),
    ]


register_ability(
    "berserker_rage",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_berserker_rage_targets,
        targeting_message="your opposed Berserker Personality",
        effects=_berserker_rage_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Beset from All Sides ---

BESET_GOLD = 2


def _beset_from_all_sides_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [PayGold(source.owner, BESET_GOLD, source.name)]


def _beset_from_all_sides_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Courtiers."""
    return [
        card.id
        for card in owned_personalities(game, source.owner)
        if not card.bowed and has_keyword(game, card, keywords.COURTIER)
    ]


def _beset_from_all_sides_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow the Courtier and look at as many cards as his Chi. A Courtier of no Chi, or an empty
    deck, leaves only the draw."""
    seat = source.owner
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, effective_chi(game, target))
    if not seen:
        return [Bow(target.id), DrawCard(seat)]
    return [
        Bow(target.id),
        LookAtTop(seat, fate, len(seen)),
        Choose(seat, seen, 0, 1, "beset_from_all_sides", source.id),
        DrawCard(seat),
    ]


@choice_resolver(
    "beset_from_all_sides",
    prompt="You may put one at the bottom of your deck",
    pick="Put on the bottom of your deck",
)
def _resolve_beset_from_all_sides(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The chosen card goes to the bottom of the deck and the rest go back on top in the order the
    seat gives, then the draw waiting behind the choice takes whatever ended on top."""
    fate = DeckKey(seat, Side.FATE)
    to_bottom = [MoveToDeck(card_id, fate, from_bottom=0) for card_id in chosen]
    rest = tuple(card_id for card_id in remaining_look(game) if card_id not in chosen)
    if not rest:
        return [*to_bottom, EndLook()]
    return [*to_bottom, Arrange(seat, rest, PUT_BACK_ON_TOP, source_id)]


register_ability(
    "beset_from_all_sides",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=_beset_from_all_sides_cost,
        targets=_beset_from_all_sides_targets,
        targeting_message="your unbowed Courtier",
        effects=_beset_from_all_sides_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Binasa (Experienced) ---

PEARL_STRATEGY = "storage_pearl"
BINASA_PEARL = "binasa_experienced_pearl"
BINASA_STRAIGHTEN = "binasa_experienced_straighten"
BINASA_STRAIGHTEN_OFFER = "binasa_experienced_straighten_offer"


def _binasa_experienced_reaches(game: GameState, binasa: L5RCard, card: L5RCard) -> bool:
    """Other players' Personalities."""
    return card.owner is not binasa.owner and isinstance(card.printed, PersonalityPrint)


def _binasa_experienced_yu(ctx: TriggerContext) -> list[Effect]:
    """ "Yu: The enemy leader may create a :pearl: Strategy in their home." The enemy leader is
    the dying Personality's opponent in the battle."""
    attack = ctx.game.attack
    if attack is None:
        return []
    leader = attack.enemy_of(ctx.card.owner)
    question = "Binasa's Yu: create a Pearl Strategy in your home?"
    return [Ask(leader, question, BINASA_PEARL, subjects=(ctx.card.id,), source_id=ctx.card.id)]


register_granted_yu(
    "binasa_experienced",
    _binasa_experienced_reaches,
    _binasa_experienced_yu,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


@choice_resolver(BINASA_PEARL)
def _binasa_experienced_pearl(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [CreateToken(PEARL_STRATEGY, seat, source_id)] if chosen else []


def _binasa_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ ":ranged: with strength equal to your :pearl: Strategies. You may straighten a :pearl: card
    at this battlefield." """
    strength = sum(
        1
        for card in cards_in_play(game, source.owner)
        if isinstance(card.printed, ActionPrint) and has_keyword(game, card, keywords.PEARL)
    )
    return [
        RangedAttack(strength, target.id, source.owner),
        Evaluate(BINASA_STRAIGHTEN_OFFER, source.id, source.owner),
    ]


@choice_resolver(BINASA_STRAIGHTEN_OFFER)
def _binasa_experienced_straighten_offer(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The bowed :pearl: cards at Binasa's battlefield once the Ranged Attack has resolved."""
    binasa = game.table.cards_by_id.get(source_id)
    here = None if binasa is None else location_of(game.table, binasa).battlefield
    if here is None:
        return []
    pearls = tuple(
        card.id
        for side in game.table.seats
        for card in army_at(game, here, side)
        if card.bowed and has_keyword(game, card, keywords.PEARL)
    )
    if not pearls:
        return []
    return [Choose(seat, pearls, 1, 1, BINASA_STRAIGHTEN, source_id, declinable=True)]


@choice_resolver(BINASA_STRAIGHTEN, prompt="Binasa: choose a Pearl card to straighten, or decline")
def _binasa_experienced_straighten(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Straighten(card_id) for card_id in chosen]


register_ability(
    "binasa_experienced",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_binasa_experienced_effects,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Blessed Sword ---


@on(EnteredPlay, "blessed_sword", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _blessed_sword_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After you Equip this Item, gain 1 Honor. The +1F/+1C is printed on the card. Attaching to a
    dishonorable Personality rehonors him in place of the gain (CR, Rehonoring 0.2)."""
    if ctx.event.card_id != ctx.card.id or not ctx.event.from_hand:
        return []
    bearer = attached_to(ctx.game, ctx.card)
    bearers = () if bearer is None else (bearer.id,)
    return [GainHonor(ctx.card.owner, 1, personalities=bearers)]


def _blessed_sword_applies(game: GameState, source: L5RCard, effect: Dishonor) -> bool:
    bearer = attached_to(game, source)
    return bearer is not None and bearer.id == effect.card_id


def _blessed_sword_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """Destroy this Item: what the card gives up to negate, so it is the cost of taking it."""
    return [Destroy(source.id, source.owner)]


def _blessed_sword_interrupt(game: GameState, source: L5RCard, effect: Dishonor) -> Interruption:
    """Before this Personality is dishonored, destroy this Item and negate the dishonoring."""
    return Interruption(Negated(effect))


register_interrupt(
    "blessed_sword",
    Interrupt(
        label="Before this Personality is dishonored, destroy this Item and negate the dishonoring.",
        answers=Dishonor,
        interrupt=_blessed_sword_interrupt,
        applies=_blessed_sword_applies,
        located_at=(CardLocation.BATTLEFIELD,),
        cost=_blessed_sword_cost,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Brothers in Arms ---


@attach_restriction("brothers_in_arms", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _brothers_in_arms_attach_restriction(
    game: GameState, personality: L5RCard, card: L5RCard
) -> bool:
    return keywords.SAMURAI in effective_keywords(game, personality)


def _brothers_in_arms_copies(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """Other copies to fetch, discard pile before Fate deck.

    The card searches "your Fate discard pile, then deck", so the deck is read only when the discard
    holds none. A player never chooses to leave a discarded copy and shuffle for one instead.
    """
    discard = game.table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)].cards
    found = [card.id for card in discard if card.printed_id == "brothers_in_arms"]
    if found:
        return tuple(found)
    deck = game.table.decks[DeckKey(seat, Side.FATE)].cards
    return tuple(card.id for card in deck if card.printed_id == "brothers_in_arms")


@choice_resolver("brothers_in_arms", prompt="Take another Brothers in Arms")
def _resolve_brothers_in_arms(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Show the copy and take it. A copy pulled out of the deck costs a shuffle. One lifted off the
    discard pile does not, since the discard pile is public and its order carries no information."""
    taken = chosen[0]
    from_deck = any(card.id == taken for card in game.table.decks[DeckKey(seat, Side.FATE)].cards)
    effects: list[Effect] = [Show(taken), MoveToHand(taken, seat)]
    if from_deck:
        effects.append(ShuffleDeck(DeckKey(seat, Side.FATE)))
    return effects


@on(EnteredPlay, "brothers_in_arms", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _brothers_in_arms_entered_play(ctx) -> list[Effect]:
    """Fetch another copy, but only on the arrival the card names: this card's own, "from your
    hand".

    The event fires for every copy in play, so a trigger that reads "after *this* card enters play"
    has to check it is the one that arrived. An effect that attaches it from anywhere else raises
    nothing either, so the chain cannot feed itself off the discard pile it fills.
    """
    if ctx.event.card_id != ctx.card.id or not ctx.event.from_hand:
        return []
    seat = ctx.card.owner
    copies = _brothers_in_arms_copies(ctx.game, seat)
    if not copies:
        return []
    return [Choose(seat, copies, 1, 1, "brothers_in_arms", ctx.card.id)]


# --- Brute Force ---

BRUTE_FORCE_PRINTED_FORCE = 5


def _brute_force_personalities(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Your unbowed Personality with 5 or higher printed Force"."""
    return [
        card.id
        for card in owned_personalities(game, source.owner)
        if not card.bowed and (card.force or 0) >= BRUTE_FORCE_PRINTED_FORCE
    ]


def _brute_force_enemies(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A target enemy Personality with lower current Force than your target's current Force"."""
    yours = effective_force(game, game.table.cards_by_id[picked[0][0]])
    return [
        card_id
        for card_id in opposing_units_in_battle(game, source.owner)
        if effective_force(game, game.table.cards_by_id[card_id]) < yours
    ]


def _brute_force_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """Bow the enemy, and destroy them as well if your Personality has more than twice their
    current Force."""
    (yours,), (enemy,) = groups
    effects: list[Effect] = [Bow(enemy.id)]
    if effective_force(game, yours) > 2 * effective_force(game, enemy):
        effects.append(Destroy(enemy.id, source.owner))
    return effects


register_ability(
    "brute_force",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_brute_force_personalities,
                targeting_message="your unbowed Personality with 5 or higher printed Force",
            ),
            TargetGroup(
                candidates=_brute_force_enemies,
                targeting_message="an enemy Personality with lower current Force",
            ),
        ),
        effects_for_groups=_brute_force_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Chasing Osano-Wo ---


def _chasing_osano_wo_recipients(game: GameState) -> tuple[str, ...]:
    """The Personalities the action may target where they stand. Only the performer is targeted
    "at any location"."""
    return tuple(card.id for card in personalities_in_play(game) if location_permits(game, card))


def _chasing_osano_wo_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Monks and Shugenja, Followers among them, at any location, once there is a
    Personality to give the bonus to."""
    if not _chasing_osano_wo_recipients(game):
        return []
    return [
        card.id
        for card in owned_carrying(game, source.owner, keywords.MONK, keywords.SHUGENJA)
        if not card.bowed
    ]


def _chasing_osano_wo_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow the first target, then give the bonus. The first target stands as the choice's source so
    its resolver can read his Force."""
    recipients = _chasing_osano_wo_recipients(game)
    return [Bow(target.id), Choose(source.owner, recipients, 1, 1, "chasing_osano_wo", target.id)]


@choice_resolver("chasing_osano_wo", prompt="Give a target Personality the Force bonus")
def _resolve_chasing_osano_wo(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "A Force bonus equal to their Personal Honor plus the Force of the first target." """
    first = game.table.cards_by_id[source_id]
    recipient = game.table.cards_by_id[chosen[0]]
    bonus = effective_personal_honor(game, recipient) + effective_force(game, first)
    return [GrantModifier(source_id, recipient.id, Stat.FORCE, bonus, Duration.UNTIL_END_OF_TURN)]


register_ability(
    "chasing_osano_wo",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.KIHO, keywords.THUNDER}),
        cost=no_cost,
        targets=_chasing_osano_wo_targets,
        targeting_message="your unbowed Monk or Shugenja",
        effects=_chasing_osano_wo_effects,
        located_at=(CardLocation.HAND,),
        targets_any_location=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Collapsing Bridge ---

COLLAPSING_BRIDGE_STRENGTH = 3


def _collapsing_bridge_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Give a Province +3PS." The Province is no target, so it is chosen as the ability resolves,
    from every player's Provinces."""
    provinces = tuple(
        key.token for seat in game.table.seats for key, _ in province_zones(game, seat)
    )
    return [Choose(source.owner, provinces, 1, 1, "collapsing_bridge", source.id)]


@choice_resolver("collapsing_bridge", prompt="Collapsing Bridge: choose a Province for +3PS")
def _resolve_collapsing_bridge(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The bonus runs to the end of the turn, as one with no printed duration does (CR, Duration
    of Effects), and the Holding is destroyed after it."""
    province = ZoneKey.from_token(chosen[0])
    return [
        GrantModifier(
            source_id,
            province,
            Stat.PROVINCE_STRENGTH,
            COLLAPSING_BRIDGE_STRENGTH,
            Duration.UNTIL_END_OF_TURN,
        ),
        Destroy(source_id, seat),
    ]


register_ability(
    "collapsing_bridge",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=itself,
        effects=_collapsing_bridge_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Colonial Farm ---

ASHIGARU = "ashigaru_sote"
ASHIGARU_COST = 3


@recruit_discount("colonial_farm", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _colonial_farm_recruit_discount(card: L5RCard, game: GameState, seat: PlayerId) -> int:
    """Enters play for 1 less Gold if you are a Lion Clan player."""
    return 1 if is_clan(game, seat, ruleset.LION) else 0


def _colonial_farm_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [PayGold(source.owner, ASHIGARU_COST, source.name)]


def _colonial_farm_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    ashigaru = game.table.creatable_tokens[ASHIGARU]
    return [target.id for target in creation_targets(game, source.owner, ashigaru)]


def _colonial_farm_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [CreateToken(ASHIGARU, source.owner, source.id, attach_to=target.id)]


register_ability(
    "colonial_farm",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_colonial_farm_cost,
        targets=_colonial_farm_targets,
        targeting_message="your Personality",
        effects=_colonial_farm_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Confront Your Truth ---

register_event_entry("confront_your_truth", ruleset=ruleset.SHATTERED_EMPIRE.name)


# --- Contentious Terrain ---

CONTENTIOUS_TERRAIN_FORCE = 1


@card_stat_grant("contentious_terrain", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _contentious_terrain_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """ "Your Personalities at this battlefield have +1F." """
    if stat is not Stat.FORCE or card.owner is not source.owner:
        return ()
    if not isinstance(card.printed, PersonalityPrint):
        return ()
    battlefield = location_of(game.table, source).battlefield
    if battlefield is None or location_of(game.table, card).battlefield != battlefield:
        return ()
    return (CONTENTIOUS_TERRAIN_FORCE,)


register_terrain("contentious_terrain", ruleset=ruleset.SHATTERED_EMPIRE.name)


# --- Cowed by Wisdom ---


def _cowed_by_wisdom_applies(game: GameState, source: L5RCard, effect: Move) -> bool:
    """ "The action's movement of other players' Personalities from the current battlefield", read
    off the unit the Move names a card in."""
    attack = game.attack
    card = game.table.cards_by_id.get(effect.card_id)
    if attack is None or attack.current is None or card is None:
        return False
    personality = card if isinstance(card.printed, PersonalityPrint) else attached_to(game, card)
    if personality is None or personality.owner is source.owner:
        return False
    return (
        location_of(game.table, personality).battlefield == attack.current
        and effect.to.battlefield != attack.current
    )


def _cowed_by_wisdom_interrupt(game: GameState, source: L5RCard, effect: Move) -> Interruption:
    return Interruption(Negated(effect))


register_interrupt(
    "cowed_by_wisdom",
    Interrupt(
        answers=Move,
        interrupt=_cowed_by_wisdom_interrupt,
        applies=_cowed_by_wisdom_applies,
        answers_every=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


def _cowed_by_wisdom_enemies(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """The enemy cards the action may target where they stand. A Stronghold is left out, as
    Ring of Fire leaves it out of "a target enemy card"."""
    return tuple(
        card.id
        for card in game.table.battlefield.cards
        if card.owner is not seat
        and not isinstance(card.printed, StrongholdPrint)
        and location_permits(game, card)
    )


def _cowed_by_wisdom_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Personalities, once there is an enemy card to bow."""
    if not _cowed_by_wisdom_enemies(game, source.owner):
        return []
    return [card.id for card in owned_personalities(game, source.owner) if not card.bowed]


def _cowed_by_wisdom_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Bow them unless you control a Ring. Bow a target enemy card." The enemy card bows either
    way."""
    enemies = _cowed_by_wisdom_enemies(game, source.owner)
    bow_enemy = Choose(source.owner, enemies, 1, 1, "cowed_by_wisdom", source.id)
    if rings_in_play(game, source.owner, Asking.action(source)):
        return [bow_enemy]
    return [Bow(target.id), bow_enemy]


@choice_resolver("cowed_by_wisdom", prompt="Bow a target enemy card")
def _resolve_cowed_by_wisdom(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Bow(chosen[0])]


register_ability(
    "cowed_by_wisdom",
    Ability(
        printed_index=1,
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_cowed_by_wisdom_targets,
        targeting_message="your unbowed Personality",
        effects=_cowed_by_wisdom_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daidoji Tashiko ---

TASHIKO_HONOR = 2

register_cannot_attack("daidoji_tashiko", ruleset=ruleset.SHATTERED_EMPIRE.name)


@card_stat_grant("daidoji_tashiko", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _daidoji_tashiko_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """While opposed, a Force bonus equal to the highest Personal Honor among Courtiers in her
    army."""
    if card is not source or stat is not Stat.FORCE:
        return ()
    if source.id not in opposed_units_in_battle(game, source.owner):
        return ()
    honors = [
        effective_personal_honor(game, personality)
        for personality in units_at(game, game.attack.current, source.owner)
        if has_keyword(game, personality, keywords.COURTIER)
    ]
    return (max(honors, default=0),)


def _daidoji_tashiko_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DelayedEffect(Evaluate("daidoji_tashiko", source.id, source.owner), END_OF_BATTLE)]


@choice_resolver("daidoji_tashiko")
def _resolve_daidoji_tashiko(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """After the battle resolves, gain 2 Honor if it was at a Province and the Province was not
    destroyed. A battle a card effect creates is at no Province, and pays nothing."""
    info = game.attack.battlefields[game.attack.current]
    if info.province is None or info.outcome.province_destroyed:
        return []
    return [GainHonor(seat, TASHIKO_HONOR)]


register_ability(
    "daidoji_tashiko",
    Ability(
        timings=(ActionTiming.ENGAGE,),
        cost=no_cost,
        targets=itself,
        effects=_daidoji_tashiko_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daigotsu Arakan (Experienced 2) ---

UNDEAD_FOLLOWER = "determined_undead"


register_yu_widening(
    "daigotsu_arakan_experienced_2",
    YuWidening(covers=in_army_with, chosen=True),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


def _daigotsu_arakan_experienced_2_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Give your Followers and Personalities in this army, 'Yu: ...'" until the turn ends."""
    here = location_of(game.table, source).battlefield
    if here is None:
        return []
    return [
        GrantAbility(source.id, card.id, (), Duration.UNTIL_END_OF_TURN)
        for card in army_at(game, here, source.owner)
        if is_follower(card) or isinstance(card.printed, PersonalityPrint)
    ]


register_ability(
    "daigotsu_arakan_experienced_2",
    Ability(
        timings=(ActionTiming.ENGAGE,),
        cost=no_cost,
        targets=itself,
        effects=_daigotsu_arakan_experienced_2_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


def _daigotsu_arakan_experienced_2_yu(ctx: TriggerContext) -> list[Effect]:
    """ "Yu: Create a 2F Nonhuman Undead :shadowlands: Follower and attach it to your target
    Personality." Your Personalities at the dying card's battlefield, since a targeted Yu reaches
    only that battlefield (ShE datasheet, The Yu Trait)."""
    battlefield = ctx.event.location.battlefield
    if battlefield is None:
        return []
    owner = ctx.card.owner
    targets = tuple(card.id for card in units_at(ctx.game, battlefield, owner))
    if not targets:
        return []
    return [Choose(owner, targets, 1, 1, "daigotsu_arakan_experienced_2", ctx.card.id)]


register_granted_yu(
    "daigotsu_arakan_experienced_2",
    given_by_effect,
    _daigotsu_arakan_experienced_2_yu,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


@choice_resolver(
    "daigotsu_arakan_experienced_2",
    prompt="Daigotsu Arakan's Yu: choose your Personality to take an Undead Follower",
)
def _resolve_daigotsu_arakan_experienced_2(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [CreateToken(UNDEAD_FOLLOWER, seat, source_id, attach_to=chosen[0])]


# --- Daigotsu Churo (Experienced) ---


def _daigotsu_churo_experienced_applies(game: GameState, source: L5RCard, effect: Effect) -> bool:
    """ "If the action is targeting Churo"."""
    return source.id in held_action_targets(game)


def _daigotsu_churo_experienced_targets(
    game: GameState, source: L5RCard, effect: Effect
) -> list[str]:
    return [card.id for card in followers_in_play(game) if card.owner is source.owner]


def _daigotsu_churo_experienced_interrupt(
    game: GameState, source: L5RCard, effect: Effect, target: L5RCard
) -> Interruption:
    """ "Destroy your target Follower to negate the action": the negation depends on the
    destruction actually happening, and reaches every effect of the action at once."""
    negation = To(Destroy(target.id, source.owner), (NegateAction(source.id),))
    return Interruption(effect, effects=(negation,))


register_interrupt(
    "daigotsu_churo_experienced",
    Interrupt(
        answers=Effect,
        interrupt=_daigotsu_churo_experienced_interrupt,
        targets=_daigotsu_churo_experienced_targets,
        applies=_daigotsu_churo_experienced_applies,
        located_at=(CardLocation.BATTLEFIELD,),
        answers_every=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daigotsu Hiromu ---


def _daigotsu_hiromu_followers(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [card.id for card in followers_in_play(game) if card.owner is source.owner]


def _daigotsu_hiromu_attacked(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return attack_targets(game, source, MeleeAttack)


def _daigotsu_hiromu_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "Bow or destroy your target Follower to make a Melee equal to its Force": the Melee is
    made only if the alternative chosen happened, and reads the Follower's Force as it last stood
    in play when that was its destruction."""
    (follower,), (attacked,) = groups
    seat = source.owner
    paid = AlternateEffects(
        seat,
        (Bow(follower.id), Destroy(follower.id, seat)),
        ("Bow it", "Destroy it"),
        f"Bow or destroy {follower.name}?",
        source.id,
    )
    return [To(paid, (MeleeAttack(0, attacked.id, seat, force_of=follower.id),))]


register_ability(
    "daigotsu_hiromu",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_daigotsu_hiromu_followers, targeting_message="your Follower"),
            TargetGroup(candidates=_daigotsu_hiromu_attacked, targeting_message=ATTACK_TARGET),
        ),
        effects_for_groups=_daigotsu_hiromu_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daigotsu Konishi ---

KONISHI_FORCE_PENALTY = 2


def _daigotsu_konishi_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Any Follower or Personality, since the card names no side. The Rules of Location keep a
    Battle ability's targets to the battle being fought."""
    return [card.id for card in (*personalities_in_play(game), *followers_in_play(game))]


def _daigotsu_konishi_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The text gives the change no duration, so it runs to the end of the turn (CR, Ongoing)."""
    return [
        GrantModifier(
            source.id, target.id, Stat.FORCE, -KONISHI_FORCE_PENALTY, Duration.UNTIL_END_OF_TURN
        )
    ]


register_ability(
    "daigotsu_konishi",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_daigotsu_konishi_targets,
        targeting_message="a Follower or Personality",
        effects=_daigotsu_konishi_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daigotsu Rin ---


def _daigotsu_rin_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Himself, once the action just resolved Recruited him."""
    return [source.id] if action_recruited(node.answers, source.id) else []


def _daigotsu_rin_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The seat may let the search fail even with an Undead Follower to find, and a deck holding
    none is still searched and shuffled (CR, Search)."""
    seat = source.owner
    undead = tuple(
        card.id
        for card in game.table.decks[DeckKey(seat, Side.FATE)].cards
        if is_follower(card) and has_keyword(game, card, keywords.UNDEAD)
    )
    if not undead:
        return [ShuffleDeck(DeckKey(seat, Side.FATE))]
    return [Choose(seat, undead, 0, 1, "daigotsu_rin", source.id)]


@choice_resolver("daigotsu_rin", prompt="You may put an Undead Follower into your discard pile")
def _resolve_daigotsu_rin(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The searched deck is shuffled whatever the search found (CR, Search)."""
    found = [Discard(card_id, seat) for card_id in chosen]
    return [*found, ShuffleDeck(DeckKey(seat, Side.FATE))]


register_ability(
    "daigotsu_rin",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_daigotsu_rin_targets,
        effects=_daigotsu_rin_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daigotsu Roburo ---

ROBURO_FEAR = 4


def _daigotsu_roburo_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Fear(ROBURO_FEAR, target.id, source.owner)]


register_ability(
    "daigotsu_roburo",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(Fear),
        targeting_message=ATTACK_TARGET,
        effects=_daigotsu_roburo_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Daigotsu Shinobu ---

DAIGOTSU_SHINOBU_TOKEN = counter_from_key("plus1f")
DAIGOTSU_SHINOBU_MOST_FORCE_DESTROYED = 2

register_threshold_shift(
    "daigotsu_shinobu", ThresholdShift(2, -2), ruleset=ruleset.SHATTERED_EMPIRE.name
)


def _daigotsu_shinobu_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return attack_targets(game, source, Fear)


def _daigotsu_shinobu_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "If this bowed a card with 2 or lower Force": what follows depends on the Fear's bow
    actually happening, and reads the card's Force once it has."""
    seat = source.owner
    bowed = Evaluate("daigotsu_shinobu_bowed", source.id, seat, (target.id,))
    outcome = (To(Bow(target.id), (bowed,)),)
    return [Fear(0, target.id, seat, outcome=outcome, force_of=source.id)]


@choice_resolver("daigotsu_shinobu_bowed")
def _resolve_daigotsu_shinobu_bowed(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Destroy it and give Shinobu a +1F token." """
    (bowed_id,) = chosen
    if (
        effective_force(game, game.table.cards_by_id[bowed_id])
        > DAIGOTSU_SHINOBU_MOST_FORCE_DESTROYED
    ):
        return []
    return [Destroy(bowed_id, seat), AdjustCounter(source_id, DAIGOTSU_SHINOBU_TOKEN, 1)]


register_ability(
    "daigotsu_shinobu",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_daigotsu_shinobu_targets,
        targeting_message=ATTACK_TARGET,
        effects=_daigotsu_shinobu_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Defensive Memorial ---


@province_stat_grant("defensive_memorial", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _defensive_memorial_stat_grant(
    game: GameState, source: L5RCard, province: ZoneKey
) -> tuple[int, ...]:
    """ "This Province has +2 strength." Its other two lines need no handler: a Holding enters play
    bowed by the rulebook, and ":bow:: Produce 2 Gold" is the Gold Production it prints."""
    if game.table.province_attachments.get(source.id) != province:
        return ()
    return (2,)


# --- Developed Quarry ---

DEVELOPED_QUARRY_TOKENS = 3


def _developed_quarry_masterwork_tokens_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Itself, once the action just resolved was the one that Recruited this Holding."""
    return [source.id] if action_recruited(node.answers, source.id) else []


def _developed_quarry_masterwork_tokens_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [AdjustCounter(source.id, MASTERWORK, DEVELOPED_QUARRY_TOKENS)]


register_ability(
    "developed_quarry",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_developed_quarry_masterwork_tokens_targets,
        effects=_developed_quarry_masterwork_tokens_effects,
        hits_every_target=True,
        tireless=True,
        key="masterwork_tokens",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


def _developed_quarry_transfer_masterwork_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Every Armor or Weapon in play without a Masterwork token, while this Holding has one to
    give."""
    if not source.counters.get(MASTERWORK.key):
        return []
    return [
        card.id
        for card in game.table.battlefield.cards
        if not card.counters.get(MASTERWORK.key)
        and (has_keyword(game, card, keywords.ARMOR) or has_keyword(game, card, keywords.WEAPON))
    ]


def _developed_quarry_transfer_masterwork_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """A token moves rather than being made anew (CR, Transfer), so the target gains one only if
    this Holding still had one to lose."""
    return [
        To(AdjustCounter(source.id, MASTERWORK, -1), (AdjustCounter(target.id, MASTERWORK, 1),))
    ]


register_ability(
    "developed_quarry",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_developed_quarry_transfer_masterwork_targets,
        effects=_developed_quarry_transfer_masterwork_effects,
        key="transfer_masterwork",
        printed_index=1,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Discretionary Valor ---

VALOR_HONOR = 1


@focus_effect("discretionary_valor", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _discretionary_valor_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, bow the other Personality."

    Read off the duel on the game rather than the one being fought, because a Focus Effect outlives
    a duel another Focus Effect ended.
    """
    duel = game.duel
    if duel is None or card.owner not in (duel.challenger, duel.challenged):
        return []
    return [Bow(duel.duelist_of(duel.opponent_of(card.owner)))]


def _discretionary_valor_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your Personalities opposed at the battle. The Focus Effect, bowing the other Personality,
    only applies inside a duel and none is fought yet."""
    return list(opposed_units_in_battle(game, source.owner))


def _discretionary_valor_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        Move(target.id, Location.home(controller_of(game.table, target))),
        GainHonor(source.owner, VALOR_HONOR),
        DrawCard(source.owner),
    ]


register_ability(
    "discretionary_valor",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_discretionary_valor_targets,
        targeting_message="your opposed Personality",
        effects=_discretionary_valor_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Divination Bowl ---

DIVINATION_BOWL_LOOK = 3


def _divination_bowl_look_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    seat = source.owner
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, DIVINATION_BOWL_LOOK)
    if not seen:
        return []
    return [LookAtTop(seat, fate, len(seen)), Arrange(seat, seen, PUT_BACK_ON_TOP, source.id)]


def _divination_bowl_draw_and_destroy_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner), Destroy(source.id, source.owner)]


register_ability(
    "divination_bowl",
    Ability(
        key="look",
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=itself,
        hits_every_target=True,
        effects=_divination_bowl_look_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)
register_ability(
    "divination_bowl",
    Ability(
        printed_index=1,
        key="draw_and_destroy",
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=itself,
        hits_every_target=True,
        effects=_divination_bowl_draw_and_destroy_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Doji Aoi, Soul of Doji Chitose ---


def _doji_aoi_soul_of_doji_chitose_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """The controller's other Personalities, once the action just resolved was Political."""
    if keywords.POLITICAL not in action_keywords(game, node.answers):
        return []
    return [card.id for card in owned_personalities(game, source.owner) if card.id != source.id]


def _doji_aoi_soul_of_doji_chitose_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Move(target.id, location_of(game.table, source)), Straighten(target.id)]


register_ability(
    "doji_aoi_soul_of_doji_chitose",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_doji_aoi_soul_of_doji_chitose_targets,
        targeting_message="your Personality",
        effects=_doji_aoi_soul_of_doji_chitose_effects,
        battle_designators=frozenset({BattleDesignator.HOME}),
        targets_any_location=True,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Doji Meiji, Regent (Experienced) ---


@proclaim_gain("doji_meiji_regent_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _doji_meiji_regent_experienced_proclaim_gain(game: GameState, card: L5RCard) -> int:
    """When Proclaiming Meiji, you may choose to gain Honor equal to his Chi instead of equal to
    his Personal Honor."""
    return effective_chi(game, card)


@lobby_bar("doji_meiji_regent_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _doji_meiji_regent_experienced_lobby_bar(
    game: GameState, card: L5RCard, seat: PlayerId
) -> bool:
    """While Meiji is unbowed, players without your Wind may not Lobby.

    "Your Wind" names a Wind his controller has, so a controller with none bars nobody; this is
    a ruling, the CR being silent. A rival with no Wind, or a different one, is without yours.
    His Political Open has no handler yet: it waits on duels and on a per-turn record of Favor
    discards.
    """
    if card.bowed or seat is card.owner:
        return False
    yours = seat_wind(game, card.owner)
    if yours is None:
        return False
    theirs = seat_wind(game, seat)
    return theirs is None or theirs.printed_id != yours.printed_id


# --- Doji Natsuyo ---

NATSUYO_HONOR = 1


@recruit_discount("doji_natsuyo", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _doji_natsuyo_recruit_discount(card: L5RCard, game: GameState, seat: PlayerId) -> int:
    """Enters play for 1 less Gold if another player is Scorpion Clan."""
    rivals = opposing_seats(game, seat)
    return 1 if any(is_clan(game, other, ruleset.SCORPION) for other in rivals) else 0


def _doji_natsuyo_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """Bow her and pay the Favor. Either half alone leaves the ability unpayable, so both are
    settled before it resolves (CR, Action Sequence step B)."""
    return [*bow_cost(game, node, source), *favor_cost(game, node, source)]


def _doji_natsuyo_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Gain 1 Honor."""
    return [GainHonor(source.owner, NATSUYO_HONOR)]


register_ability(
    "doji_natsuyo",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=_doji_natsuyo_cost,
        targets=itself,
        effects=_doji_natsuyo_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Doji Yasuko, Soul of Doji Takeji ---

YASUKO_DISCOUNT = 2
YASUKO_COMPANIONS = (keywords.DUELIST, keywords.COURTIER)


@recruit_discount("doji_yasuko_soul_of_doji_takeji", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _doji_yasuko_soul_of_doji_takeji_recruit_discount(
    card: L5RCard, game: GameState, seat: PlayerId
) -> int:
    """Enters play for 2 less while the seat controls a Crane Clan Duelist or Courtier."""
    for personality in owned_personalities(game, seat):
        if ruleset.CRANE not in card_alignments(game, personality):
            continue
        if any(word in effective_keywords(game, personality) for word in YASUKO_COMPANIONS):
            return YASUKO_DISCOUNT
    return 0


def _doji_yasuko_soul_of_doji_takeji_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Itself, once the action just resolved was a Strategy from which a player gained Honor."""
    answered = node.answers
    if answered is None or not isinstance(answered.action, PlayStrategy):
        return []
    gained = any(event.amount > 0 for event in answered.did(HonorChanged))
    return [source.id] if gained else []


def _doji_yasuko_soul_of_doji_takeji_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner)]


register_ability(
    "doji_yasuko_soul_of_doji_takeji",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=no_cost,
        targets=_doji_yasuko_soul_of_doji_takeji_targets,
        effects=_doji_yasuko_soul_of_doji_takeji_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Dragon Elite Inkyo ---

DRAGON_ELITE_INKYO_KIHO_CHI = 3


# The Onyx and Shattered Empire printings carry the Elite keyword in place of this printing's
# "This Follower contributes Force even while bowed", which the keyword's rule now covers.
@considered_stat("dragon_elite_inkyo", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _dragon_elite_inkyo_considered_stat(
    game: GameState, card: L5RCard, stat: Stat, asking: Asking
) -> int | None:
    """This Follower is considered to have 3 Chi when a Kiho checks a card's Chi."""
    if stat is not Stat.CHI or keywords.KIHO not in asking.keywords:
        return None
    return DRAGON_ELITE_INKYO_KIHO_CHI


# --- Exquisite Nagamaki of the Fox Clan ---

NAGAMAKI_MELEE = 3


def _exquisite_nagamaki_of_the_fox_clan_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [MeleeAttack(NAGAMAKI_MELEE, target.id, source.owner)]


register_ability(
    "exquisite_nagamaki_of_the_fox_clan",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=attack_targeting(MeleeAttack),
        targeting_message=ATTACK_TARGET,
        effects=_exquisite_nagamaki_of_the_fox_clan_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Famous Bazaar ---


@refill_face_up("famous_bazaar", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _famous_bazaar_refill_face_up(game: GameState, bazaar: L5RCard, recruited: L5RCard) -> bool:
    """ "After you Recruit this Holding from a Province, refill the Province face-up." Shattered
    Empire prints the same rule as the Renew keyword."""
    return recruited is bazaar


# --- Fields of Slaughter ---

FIELDS_OF_SLAUGHTER_HONOR = 2


@on(Destroyed, "fields_of_slaughter", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _fields_of_slaughter_destroyed(ctx: TriggerContext) -> list[Effect]:
    """ "Gain 2 Honor after each time a card at this battlefield that you do not control is
    destroyed." """
    event = ctx.event
    if not isinstance(event, Destroyed):
        return []
    here = location_of(ctx.game.table, ctx.card).battlefield
    if here is None or event.left_as.location.battlefield != here:
        return []
    if event.left_as.controller is ctx.card.owner:
        return []
    return [GainHonor(ctx.card.owner, FIELDS_OF_SLAUGHTER_HONOR, source_id=ctx.card.id)]


register_terrain(
    "fields_of_slaughter",
    timings=(ActionTiming.BATTLE, ActionTiming.ENGAGE),
    ability_keywords=frozenset({keywords.POLITICAL, keywords.TERRAIN}),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Final Sacrifice ---


def _final_sacrifice_targets(
    game: GameState, source: L5RCard, targeting: ResolveAbility
) -> tuple[str, ...]:
    """Your Yojimbo the action could target instead: "if legal", so one the ability could not
    have targeted is not offered."""
    yojimbo = [
        card.id
        for card in game.table.battlefield.cards
        if card.owner is source.owner and has_keyword(game, card, keywords.YOJIMBO)
    ]
    return legal_substitutes(game, targeting, yojimbo)


def _final_sacrifice_interrupt(
    game: GameState, source: L5RCard, targeting: ResolveAbility, target: L5RCard
) -> Interruption:
    """ "Interrupt: Target your Yojimbo. The action targets him instead of another card, if
    legal." """
    return Interruption(replace(targeting, targets=((target.id,),), effects=None))


register_interrupt(
    "final_sacrifice",
    Interrupt(
        answers=ResolveAbility,
        interrupt=_final_sacrifice_interrupt,
        targets=_final_sacrifice_targets,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Flashy Technique ---

FLASHY_TECHNIQUE_HONOR = 1


@focus_effect("flashy_technique", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _flashy_technique_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, this duel's winner gains 1 Honor after it ends." Whoever won, which
    need not be the seat that focused it."""
    evaluation = Evaluate("flashy_technique_winner", card.id, card.owner)
    return [DelayedEffect(evaluation, DUEL_CONSEQUENCES)]


@choice_resolver("flashy_technique_winner")
def _resolve_flashy_technique_winner(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """A duel both Personalities lost has no winner, and gives no Honor to anyone."""
    outcome = decided_outcome(game)
    if outcome is None:
        return []
    return [
        GainHonor(winner, FLASHY_TECHNIQUE_HONOR, source_id=source_id) for winner in outcome.winners
    ]


FLASHY_TECHNIQUE = "flashy_technique"
FLASHY_TECHNIQUE_PENALTY = -1


def _flashy_technique_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The penalty, unless its controller has played another Flashy Technique this turn, in which
    case the action is legal and does nothing. The Focus Effect only applies inside a duel and none
    is fought yet."""
    if game.has_used(seat_once_key(source.owner, FLASHY_TECHNIQUE, game.turn)):
        return []
    return [
        SpendSeatOncePerTurn(source.owner, FLASHY_TECHNIQUE),
        GrantConditionalModifier(
            source.id,
            Condition.ATTACKING,
            Stat.FORCE,
            FLASHY_TECHNIQUE_PENALTY,
            Duration.UNTIL_END_OF_TURN,
        ),
    ]


register_ability(
    "flashy_technique",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=itself,
        effects=_flashy_technique_effects,
        located_at=(CardLocation.HAND,),
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Goju Kaxt ---

KAXT = "kaxt"


@on(Destroyed, "goju_kaxt", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _goju_kaxt_destroyed(ctx: TriggerContext) -> list[Effect]:
    """After this Follower is destroyed, a 4F/3C/0PH Ninja of his controller's Clan Alignment takes
    his place, and the Follower announces his own death from the discard pile."""
    if ctx.event.card_id != ctx.card.id:
        return []
    seat = ctx.card.owner
    return [CreateToken(KAXT, seat, ctx.card.id, clan=seat_alignment_name(ctx.game, seat))]


# --- Haramaki-do ---


HARAMAKI_DO_FEAR = 3


@card_stat_grant("haramaki_do", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _haramaki_do_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """This Personality has +1PH. The +2F is printed on the card and needs no handler."""
    if stat is not Stat.PERSONAL_HONOR or attached_to(game, source) is not card:
        return ()
    return (1,)


def _haramaki_do_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Fear(HARAMAKI_DO_FEAR, target.id, source.owner)]


register_ability(
    "haramaki_do",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(Fear),
        targeting_message=ATTACK_TARGET,
        effects=_haramaki_do_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Heedless Assault ---


def _heedless_assault_berserkers(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Your target unbowed Berserker Personality"."""
    return [
        card.id
        for card in owned_personalities(game, source.owner)
        if not card.bowed and has_keyword(game, card, keywords.BERSERKER)
    ]


def _heedless_assault_enemies(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A target enemy Follower or Personality". The Rules of Location keep it to the battle."""
    return [
        card.id
        for card in (*personalities_in_play(game), *followers_in_play(game))
        if controller_of(game.table, card) is not source.owner
    ]


def _heedless_assault_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "A Force penalty up to their current Force", from none to all of it."""
    (berserker,), (enemy,) = groups
    amounts = tuple(range(effective_force(game, berserker) + 1))
    return [
        AskAmount(
            source.owner,
            amounts,
            "Heedless Assault: how large a Force penalty?",
            "heedless_assault",
            source.id,
            resolver_context=(berserker.id, enemy.id),
        )
    ]


@choice_resolver("heedless_assault")
def _resolve_heedless_assault(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """The same penalty on both targets until the end of the turn, as one with no printed duration
    lasts (CR, Duration of Effects), then the destroy check on each."""
    penalty = -int(chosen[0])
    penalties = [
        GrantModifier(source_id, target_id, Stat.FORCE, penalty, Duration.UNTIL_END_OF_TURN)
        for target_id in resolver_context
    ]
    check = Evaluate("heedless_assault_destroy", source_id, seat, resolver_context)
    return [*penalties, check]


@choice_resolver("heedless_assault_destroy")
def _resolve_heedless_assault_destroy(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Destroy either target if it now has 0 Force and no attachments." """
    spent = (
        target_id
        for target_id in chosen
        if effective_force(game, game.table.cards_by_id[target_id]) == 0
        and not attachments_of(game, game.table.cards_by_id[target_id])
    )
    destroyed = tuple(Destroy(target_id, seat) for target_id in spent)
    return [Simultaneously(destroyed)] if destroyed else []


register_ability(
    "heedless_assault",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_heedless_assault_berserkers,
                targeting_message="your unbowed Berserker Personality",
            ),
            TargetGroup(
                candidates=_heedless_assault_enemies,
                targeting_message="an enemy Follower or Personality",
            ),
        ),
        effects_for_groups=_heedless_assault_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hida Haikeru ---


def _hida_haikeru_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The enemy Personalities Haikeru faces at the battle and may challenge."""
    return [
        card_id
        for card_id in opposing_units_in_battle(game, source.owner)
        if challenge_is_legal(game, source.id, card_id)
    ]


def _hida_haikeru_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Challenge the target to a duel of Force.

    The CR names the duel stat per Personality rather than per duel, so a duel of Force is both
    duelists being told to compare it (CR, Duel Stat). The overrides are bound ahead of the duel so
    its declaration announces the stats it compares, and they lapse with the duel.
    """
    return [
        *(
            GrantDuelStat(source.id, duelist, Stat.FORCE, DUEL_CONSEQUENCES)
            for duelist in (source.id, target.id)
        ),
        StartDuel(source.id, target.id, source.id),
        DelayedEffect(Evaluate("hida_haikeru_loser", source.id, source.owner), DUEL_CONSEQUENCES),
    ]


@choice_resolver("hida_haikeru_loser")
def _resolve_hida_haikeru_loser(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Bow the challenged Personality if it lost. A tie is lost by both, so it is bowed then too,
    and nothing happens to Haikeru on any outcome."""
    duel = duel_decided_by(game, source_id)
    if duel is None or duel.challenged not in duel.outcome.losers:
        return []
    return [Bow(duel.challenged_duelist)]


register_ability(
    "hida_haikeru",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_hida_haikeru_targets,
        targeting_message="an enemy Personality",
        effects=_hida_haikeru_effects,
        challenges_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hida Sanjiro ---

SANJIROS_ARMOR = "sanjiros_armor"
SANJIRO_FEAR = 4


def _hida_sanjiro_invest(game: GameState, source: L5RCard, amount: int) -> list[Effect]:
    """A +2F Armor Item, made and worn as he arrives."""
    return [CreateToken(SANJIROS_ARMOR, source.owner, source.id, attach_to=source.id)]


register_invest(
    "hida_sanjiro",
    InvestAbility(amounts=(2,), effect=_hida_sanjiro_invest),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


def _hida_sanjiro_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """ "If Sanjiro has any Items" starts the effects, so without one the action cannot be
    announced (CR, Good Faith Rule 0.3)."""
    has_items = any(
        isinstance(card.printed, AttachmentPrint)
        and card.printed.attachment_type is AttachmentType.ITEM
        for card in attachments_of(game, source)
    )
    return attack_targets(game, source, Fear) if has_items else []


def _hida_sanjiro_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Fear(SANJIRO_FEAR, target.id, source.owner)]


register_ability(
    "hida_sanjiro",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_hida_sanjiro_targets,
        targeting_message=ATTACK_TARGET,
        effects=_hida_sanjiro_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hida Shunsuke, Soul of Hida Tenshu ---


@attach_restriction("hida_shunsuke_soul_of_hida_tenshu", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _hida_shunsuke_soul_of_hida_tenshu_attach_restriction(
    game: GameState, personality: L5RCard, card: L5RCard
) -> bool:
    """ "Will not attach Armor." """
    return not has_keyword(game, card, keywords.ARMOR)


@on(BattleEnded, "hida_shunsuke_soul_of_hida_tenshu", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _hida_shunsuke_soul_of_hida_tenshu_battle_ended(ctx: TriggerContext) -> list[Effect]:
    """ "After a battle ends, if Shunsuke was at its battlefield during resolution and his army's
    Force was less than or equal to twice the other army's, destroy him." """
    if not isinstance(ctx.event, BattleEnded):
        return []
    resolved = ctx.event.resolved
    shunsuke = ctx.card
    if (shunsuke.owner, shunsuke.id) not in resolved.present_at_resolution:
        return []
    attacking = shunsuke.owner is resolved.attacker
    own = resolved.attacking_force if attacking else resolved.defending_force
    other = resolved.defending_force if attacking else resolved.attacking_force
    return [Destroy(shunsuke.id, shunsuke.owner)] if own <= 2 * other else []


# --- Hida Toranosuke, Clan Champion (Experienced 3) ---

TORANOSUKE_PENALTY = -2
TORANOSUKE_MELEE = 4


@on(
    BattleSegmentStarted,
    "hida_toranosuke_clan_champion_experienced_3",
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)
def _hida_toranosuke_clan_champion_experienced_3_battle_segment_started(
    ctx: TriggerContext,
) -> list[Effect]:
    """Before battle resolution, if Toranosuke is in your current army, negate all Force penalties
    on your cards in it. Battle resolution is the Resolution Segment, and only the penalties
    standing as it begins are negated (CR, Prevention)."""
    toranosuke = ctx.card
    event = ctx.event
    if event.segment is not BattleSegment.RESOLUTION:
        return []
    if location_of(ctx.game.table, toranosuke).battlefield != event.battlefield:
        return []
    yours = controller_of(ctx.game.table, toranosuke)
    army = frozenset(card.id for card in army_at(ctx.game, event.battlefield, yours))
    return [
        GrantStatChangeNegation(
            toranosuke.id, army, Stat.FORCE, StatChanges.PENALTIES, Duration.UNTIL_END_OF_TURN
        )
    ]


@on(
    CardDiscarded,
    "hida_toranosuke_clan_champion_experienced_3",
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)
def _hida_toranosuke_clan_champion_experienced_3_card_discarded(
    ctx: TriggerContext,
) -> list[Effect]:
    """After you discard a Courage card from your hand, give a target card -2F. The discard is
    yours when you caused it, as the event's cause says."""
    event = ctx.event
    you = controller_of(ctx.game.table, ctx.card)
    if event.cause is not you or event.from_location is not CardLocation.HAND:
        return []
    discarded = ctx.game.table.cards_by_id.get(event.card_id)
    if discarded is None or discarded.owner is not you:
        return []
    if not has_keyword(ctx.game, discarded, keywords.COURAGE):
        return []
    targets = tuple(card.id for card in ctx.game.table.battlefield.cards)
    return [
        Choose(
            ctx.card.owner,
            targets,
            1,
            1,
            "hida_toranosuke_clan_champion_experienced_3_penalty",
            ctx.card.id,
        )
    ]


@choice_resolver(
    "hida_toranosuke_clan_champion_experienced_3_penalty", prompt="Give a target card -2F"
)
def _resolve_hida_toranosuke_clan_champion_experienced_3_penalty(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [
        GrantModifier(
            source_id, chosen[0], Stat.FORCE, TORANOSUKE_PENALTY, Duration.UNTIL_END_OF_TURN
        )
    ]


def _hida_toranosuke_clan_champion_experienced_3_courage(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A Courage card in your discard pile". It is chosen as the action is announced, since what
    the Melee may target depends on it (CR, Targeting Paradoxes)."""
    seat = controller_of(game.table, source)
    return [
        card.id
        for role in (ZoneRole.FATE_DISCARD, ZoneRole.DYNASTY_DISCARD)
        for card in game.table.zones[ZoneKey(seat, role)].cards
        if has_keyword(game, card, keywords.COURAGE)
    ]


def _hida_toranosuke_clan_champion_experienced_3_melee_targets(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """The Melee's targets, which take a Personality with Followers if the banished card was a
    Follower."""
    courage = game.table.cards_by_id[picked[0][0]]
    return attack_targets(game, source, MeleeAttack, past_followers=is_follower(courage))


def _hida_toranosuke_clan_champion_experienced_3_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    (courage,), (target,) = groups
    seat = controller_of(game.table, source)
    return [To(Banish(courage.id), (MeleeAttack(TORANOSUKE_MELEE, target.id, seat),))]


register_ability(
    "hida_toranosuke_clan_champion_experienced_3",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_hida_toranosuke_clan_champion_experienced_3_courage,
                targeting_message="a Courage card in your discard pile",
            ),
            TargetGroup(
                candidates=_hida_toranosuke_clan_champion_experienced_3_melee_targets,
                targeting_message=ATTACK_TARGET,
            ),
        ),
        effects_for_groups=_hida_toranosuke_clan_champion_experienced_3_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hida War College (Experienced) ---

WAR_COLLEGE_FORCE = 2
WAR_COLLEGE_DEFENDING_OR_OUTNUMBERED_FORCE = 4

register_recruit_restriction(
    "hida_war_college_experienced", clan_player(ruleset.CRAB), ruleset=ruleset.SHATTERED_EMPIRE.name
)


def _hida_war_college_experienced_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    return [card.id for card in owned_personalities(game, source.owner)]


def _hida_war_college_experienced_defending_or_outnumbered(
    game: GameState, personality: L5RCard
) -> bool:
    """ "If they are defending or outnumbered", read at the battle being fought, where a Battle
    action's target stands."""
    attack = game.attack
    if attack is None or attack.current is None:
        return False
    seat = controller_of(game.table, personality)
    return attack.defender is seat or outnumbered_at(game, attack.current, seat)


def _hida_war_college_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The bonus runs to the end of the turn, as one with no printed duration does (CR, Duration
    of Effects)."""
    amount = WAR_COLLEGE_FORCE
    if _hida_war_college_experienced_defending_or_outnumbered(game, target):
        amount = WAR_COLLEGE_DEFENDING_OR_OUTNUMBERED_FORCE
    return [
        GrantModifier(source.id, target.id, Stat.FORCE, amount, Duration.UNTIL_END_OF_TURN),
        AdditionalAction(source.owner, source.id),
    ]


register_ability(
    "hida_war_college_experienced",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_hida_war_college_experienced_targets,
        targeting_message="your Personality",
        effects=_hida_war_college_experienced_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hida Yurike, Soul of Hida Rikyu ---


def _hida_yurike_soul_of_hida_rikyu_bow_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Enemy Personalities at the battle whose unit totals no more Force than Yurike's."""
    reach = unit_force(game, source)
    return [
        card_id
        for card_id in opposing_units_in_battle(game, source.owner)
        if unit_force(game, game.table.cards_by_id[card_id]) <= reach
    ]


def _hida_yurike_soul_of_hida_rikyu_bow_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow every card in the target's unit (CR, Unit)."""
    return [Simultaneously(tuple(Bow(card.id) for card in unit_of(game, target)))]


register_ability(
    "hida_yurike_soul_of_hida_rikyu",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_hida_yurike_soul_of_hida_rikyu_bow_targets,
        targeting_message="an enemy Personality whose unit has no more Force than Yurike's",
        effects=_hida_yurike_soul_of_hida_rikyu_bow_effects,
        key="bow",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


def _hida_yurike_soul_of_hida_rikyu_straighten_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """ "Yurike's target Follower", bowed or not: the text asks for no more, and a bowed one cannot
    bow, so Yurike does not straighten."""
    return [card.id for card in followers_of(game, source)]


def _hida_yurike_soul_of_hida_rikyu_straighten_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Bow Yurike's target Follower to straighten Yurike": Yurike straightens only if the Follower
    actually bows (CR, Independence of Effects)."""
    return [To(Bow(target.id), (Straighten(source.id),))]


register_ability(
    "hida_yurike_soul_of_hida_rikyu",
    Ability(
        printed_index=1,
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_hida_yurike_soul_of_hida_rikyu_straighten_targets,
        targeting_message="Yurike's unbowed Follower",
        effects=_hida_yurike_soul_of_hida_rikyu_straighten_effects,
        tireless=True,
        key="straighten",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Hired Killer ---


# "equals the amount paid minus 2" and "Lose 3 Honor", as the card prints them.
HONOR_LOST = 3
PAID_ABOVE_UNIT_COST = 2


def _hired_killer_amounts(game: GameState, source: L5RCard) -> tuple[int, ...]:
    """Every amount the seat could spend, from nothing up to what it can declare.

    The seat names its own amount rather than picking from the ones that reach a legal target.
    Which Personality an amount reaches is the card's own arithmetic, so an amount that reaches
    none of them is a legal announcement that destroys nothing.

    A board with no Personality on it offers no amount at all: nothing there can be targeted, and a
    cost with no amount to choose is not payable (CR, Good Faith).
    """
    if not personalities_in_play(game):
        return ()
    return tuple(range(declarable_gold(game, source) + 1))


def _hired_killer_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """The amount is the cost block, settled before the target is chosen, since the legal targets
    are shaped by it (CR, Action Sequence steps B and C)."""
    return [
        declare_amount(
            game,
            source,
            _hired_killer_amounts(game, source),
            "How much Gold do you spend on Hired Killer?",
        )
    ]


def _hired_killer_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The Personalities whose unit's Gold Cost is the amount paid minus two. More than one unit
    can cost the same, so a choice remains once the amount is settled. An amount that reaches none
    targets nothing, and the card does nothing more, the Honor loss included (CR, Action Sequence
    step E)."""
    paid = declared_amount(node)
    if paid is None:
        return []
    return [
        card.id
        for card in personalities_in_play(game)
        if unit_gold_cost(game, card) == paid - PAID_ABOVE_UNIT_COST
    ]


def _hired_killer_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Destroy the target, then lose the Honor, in the order the card prints them."""
    return [
        Destroy(target.id, source.owner),
        GainHonor(source.owner, -HONOR_LOST, source_id=source.id),
    ]


register_ability(
    "hired_killer",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_hired_killer_cost,
        targets=_hired_killer_targets,
        effects=_hired_killer_effects,
        located_at=(CardLocation.HAND,),
        targeting_message="a Personality to destroy",
        targets_after_cost=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ichigo's Guard ---

# "Fear, Melee, and Ranged targeting cards in this unit have -1 strength." The unit, not the card:
# the Guard covers the Personality it hangs on and every Follower beside it.
ICHIGOS_GUARD_PENALTY = -1


@attack_strength_against("ichigos_guard", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _ichigos_guard_attack_strength(
    game: GameState, card: L5RCard, target: L5RCard, attack: AttackEffect
) -> int:
    """The unit is the reach: the Personality the Guard hangs on and every Follower beside it."""
    return ICHIGOS_GUARD_PENALTY if shares_unit(game, card, target) else 0


# --- Ichiro Yojimbo ---

MEDIUM_FOLLOWER = "medium_follower"


@on(EnteredPlay, "ichiro_yojimbo", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _ichiro_yojimbo_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Follower enters play, create another and attach it to a Personality.

    Which Personality is a real choice: the second Follower need not join the one Ichiro himself
    hangs on.
    """
    if ctx.event.card_id != ctx.card.id:
        return []
    follower = ctx.game.table.creatable_tokens[MEDIUM_FOLLOWER]
    targets = tuple(target.id for target in creation_targets(ctx.game, ctx.card.owner, follower))
    if not targets:
        return []
    return [Choose(ctx.card.owner, targets, 1, 1, "ichiro_yojimbo", ctx.card.id)]


@choice_resolver(
    "ichiro_yojimbo", prompt="Attach the created Follower to one of your Personalities"
)
def _resolve_ichiro_yojimbo(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [CreateToken(MEDIUM_FOLLOWER, seat, source_id, attach_to=chosen[0])]


# --- Imperial Gift ---

IMPERIAL_GIFT_HONOR = 2


def _imperial_gift_fate_deck_items(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """The Items in ``seat``'s Fate deck. What the search may turn up."""
    return tuple(
        card.id
        for card in game.table.decks[DeckKey(seat, Side.FATE)].cards
        if isinstance(card.printed, AttachmentPrint)
        and card.printed.attachment_type is AttachmentType.ITEM
    )


@choice_resolver("imperial_gift_item", prompt="Search your Fate deck for an Item")
def _resolve_imperial_gift_item(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Show the Item and put it in hand, or nothing for a search the seat let fail. The disclosure
    outlives the move: once the opponent has seen which Item was taken, hiding the card again does
    not unsay it."""
    if not chosen:
        return []
    return [Show(chosen[0]), MoveToHand(chosen[0], seat)]


def _imperial_gift_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    """The Event itself. The honor is unconditional, so the ability is offered whether or not the
    Fate deck holds an Item. The search is a choice raised after it, not the ability's target."""
    return [card.id]


def _imperial_gift_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Gain 2 Honor and search your Fate deck for an Item, show it, and put it in your hand." The
    seat may let the search fail, and the deck it searched is shuffled whatever it found (CR,
    Search)."""
    seat = source.owner
    items = _imperial_gift_fate_deck_items(game, seat)
    search = [Choose(seat, items, 0, 1, "imperial_gift_item", source.id)] if items else []
    return [
        GainHonor(seat, IMPERIAL_GIFT_HONOR),
        Discard(source.id, seat),
        *search,
        ShuffleDeck(DeckKey(seat, Side.FATE)),
    ]


register_ability(
    "imperial_gift",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_imperial_gift_targets,
        effects=_imperial_gift_effects,
        hits_every_target=True,
        located_at=(CardLocation.PROVINCE,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Imperial Treasurer's Outpost ---


def _imperial_treasurers_outpost_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """If you have Compassion, draw a card. Read as the action resolves, so Compassion an
    Interrupt grants while it resolves counts."""
    return [DrawCard(source.owner)] if has_compassion(game, source.owner, source) else []


register_ability(
    "imperial_treasurers_outpost",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=itself,
        effects=_imperial_treasurers_outpost_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Inexplicable Challenge ---

CHALLENGE_HONOR = 2


def _inexplicable_challenge_bowable(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """The enemy cards the challenge may bow: nothing attached to them, still standing, and within
    reach of the Rules of Location, which the card lifts for its Courtier alone.

    An already-bowed card is left out because bowing it would change nothing, and a target an
    effect cannot affect is no target (CR, Targeting).
    """
    return tuple(
        card.id
        for card in game.table.battlefield.cards
        if card.owner is not seat
        and not card.bowed
        and not attachments_of(game, card)
        and location_permits(game, card)
    )


def _inexplicable_challenge_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """The controller's Courtiers, wherever they stand, once there is an enemy card to bow.

    The challenge names three targets and none of them is optional, so a board holding no card the
    second clause could reach withholds the action rather than resolving half of it.
    """
    if not _inexplicable_challenge_bowable(game, source.owner):
        return []
    return [
        personality.id
        for personality in owned_personalities(game, source.owner)
        if keywords.COURTIER in effective_keywords(game, personality)
    ]


def _inexplicable_challenge_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Nothing happens to the Courtier named. The card to bow and the player whose Honor moves are
    the two targets asked for next."""
    return [
        Choose(
            source.owner,
            _inexplicable_challenge_bowable(game, source.owner),
            1,
            1,
            "inexplicable_challenge_bow",
            source.id,
        )
    ]


@choice_resolver("inexplicable_challenge_bow", prompt="Bow a target enemy card without attachments")
def _resolve_inexplicable_challenge_bow(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Bow(chosen[0]), ask_whose_honor_moves(game, seat, CHALLENGE_HONOR, source_id)]


register_ability(
    "inexplicable_challenge",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=no_cost,
        targets=_inexplicable_challenge_targets,
        targeting_message="your Courtier at any location",
        effects=_inexplicable_challenge_effects,
        located_at=(CardLocation.HAND,),
        targets_any_location=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Inheriting an Heirloom ---

register_event_entry("inheriting_an_heirloom", ruleset=ruleset.SHATTERED_EMPIRE.name)


@on(
    TurnBoundary,
    "inheriting_an_heirloom",
    boundary=Boundary.END,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)
def _inheriting_an_heirloom_turn_boundary(ctx: TriggerContext) -> list[Effect]:
    """ "Each player may draw an additional card before their turn ends if they Equipped any Armors
    or Weapons from their hand since their last turn ended." """
    seat = ctx.event.seat
    armed = any(
        has_keyword(ctx.game, card, keywords.ARMOR) or has_keyword(ctx.game, card, keywords.WEAPON)
        for card in equipped_from_hand_since_last_turn(ctx.game, seat)
    )
    if not armed:
        return []
    question = "Draw an additional card for Inheriting an Heirloom?"
    heirloom = ctx.card.id
    return [Ask(seat, question, "inheriting_an_heirloom", subjects=(heirloom,), source_id=heirloom)]


@choice_resolver("inheriting_an_heirloom")
def _resolve_inheriting_an_heirloom(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [DrawCard(seat)] if chosen else []


# --- Jade Works ---


@gold_handler("jade_works", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _jade_works_gold(
    card: L5RCard, game: GameState, seat: PlayerId, targets: tuple[L5RCard, ...]
) -> int:
    """+2 GP when paying for a Jade card."""
    bonus = 2 if any(keywords.JADE in target.keywords for target in targets) else 0
    return card.gold_production + bonus


# --- Kaiu Denkaru ---

DENKARU_FORCE = 2


def _kaiu_denkaru_itself(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """Denkaru himself, while he is opposed: "If Denkaru is opposed" starts the effects (CR, Good
    Faith Rule 0.3)."""
    yours = controller_of(game.table, source)
    return [source.id] if source.id in opposed_units_in_battle(game, yours) else []


def _kaiu_denkaru_enemies(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A target enemy Follower or Personality". It is targeted as the action is announced, and
    taking none is choosing the +2F (CR, Choice Paradoxes)."""
    attack = game.attack
    if attack is None or attack.current is None:
        return []
    enemy = attack.enemy_of(controller_of(game.table, source))
    return [
        card.id
        for card in army_at(game, attack.current, enemy)
        if isinstance(card.printed, PersonalityPrint) or is_follower(card)
    ]


def _kaiu_denkaru_enemy_count(
    game: GameState,
    node: ActionNode,
    source: L5RCard,
    picked: PickedTargets,
    offered: tuple[str, ...],
) -> tuple[int, int]:
    return 0, 1


def _kaiu_denkaru_bonus(source: L5RCard) -> Effect:
    """Both changes run to the end of the turn, as ones with no printed duration do (CR, Duration
    of Effects)."""
    return GrantModifier(
        source.id, source.id, Stat.FORCE, DENKARU_FORCE, Duration.UNTIL_END_OF_TURN
    )


def _kaiu_denkaru_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "Either give him +2F or give a target enemy Follower or Personality -2F. If Denkaru is
    defending, you may do both." A defending Denkaru that targeted an enemy is asked whether to
    take his +2F too."""
    _, enemies = groups
    yours = controller_of(game.table, source)
    if source.id not in opposed_units_in_battle(game, yours):
        return []
    if not enemies:
        return [_kaiu_denkaru_bonus(source)]
    (enemy,) = enemies
    penalty = GrantModifier(
        source.id, enemy.id, Stat.FORCE, -DENKARU_FORCE, Duration.UNTIL_END_OF_TURN
    )
    attack = game.attack
    if attack is None or attack.defender is not yours:
        return [penalty]
    question = "Kaiu Denkaru is defending: give him +2F as well?"
    return [
        penalty,
        Ask(yours, question, "kaiu_denkaru", subjects=(source.id,), source_id=source.id),
    ]


@choice_resolver("kaiu_denkaru")
def _resolve_kaiu_denkaru(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [_kaiu_denkaru_bonus(game.table.cards_by_id[source_id])] if chosen else []


register_ability(
    "kaiu_denkaru",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_kaiu_denkaru_itself),
            TargetGroup(
                candidates=_kaiu_denkaru_enemies,
                count=_kaiu_denkaru_enemy_count,
                targeting_message="an enemy Follower or Personality, or none for +2F",
            ),
        ),
        effects_for_groups=_kaiu_denkaru_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Kitsu Hayako ---

LION_ANCESTOR = "lion_ancestor"
ONE_ANCESTOR = 2
TWO_ANCESTORS = 6


def _kitsu_hayako_invest(game: GameState, source: L5RCard, amount: int) -> list[Effect]:
    """One 2F/2C/3PH Lion Ancestor for the lower of his two prices, and a second for the higher.

    Which price was paid, not how much: a discount moves both prices down together, so the second
    Ancestor goes with whichever price is higher at the time.

    Creates two separate Ancestor cards, not one counted twice.
    """
    ancestors = 2 if amount == max(invest_amounts(game, source)) else 1
    created = (CreateToken(LION_ANCESTOR, source.owner, source.id) for _ in range(ancestors))
    return [Simultaneously(tuple(created))]


register_invest(
    "kitsu_hayako",
    InvestAbility(amounts=(ONE_ANCESTOR, TWO_ANCESTORS), effect=_kitsu_hayako_invest),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Lane of Immorality ---

LANE_OF_IMMORALITY_HONOR_LOSS = 1


def _lane_of_immorality_honor_loss(card: L5RCard) -> list[Effect]:
    return [GainHonor(card.owner, -LANE_OF_IMMORALITY_HONOR_LOSS, source_id=card.id)]


@on(EnteredPlay, "lane_of_immorality", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _lane_of_immorality_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After you Recruit this Holding, lose 1 Honor. Put into play any other way, it costs none."""
    if ctx.event.card_id != ctx.card.id or not ctx.event.recruited:
        return []
    return _lane_of_immorality_honor_loss(ctx.card)


# "After you bow this Holding": Bowed names no cause, so a bow from an opponent's card also costs
# the Honor.
@on(Bowed, "lane_of_immorality", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _lane_of_immorality_bowed(ctx: TriggerContext) -> list[Effect]:
    if ctx.event.card_id != ctx.card.id:
        return []
    return _lane_of_immorality_honor_loss(ctx.card)


# --- Legion of the Khan ---

KHAN_RANGED = 3
# "Fear, Melee, and Ranged targeting this Follower have -2 strength" covers every kind there is, so
# the penalty asks nothing about which one arrived.
KHAN_ATTACK_PENALTY = -2


@attack_strength_against("legion_of_the_khan", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _legion_of_the_khan_attack_strength(
    game: GameState, card: L5RCard, target: L5RCard, attack: AttackEffect
) -> int:
    """ "Targeting this Follower" means every kind of attack, but only the ones aimed at her."""
    return KHAN_ATTACK_PENALTY if target is card else 0


def _legion_of_the_khan_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [RangedAttack(KHAN_RANGED, target.id, source.owner)]


register_ability(
    "legion_of_the_khan",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_legion_of_the_khan_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Lonely Battlefield ---

LONELY_BATTLEFIELD_PENALTY = -2
LONELY_BATTLEFIELD_COMMANDER_BONUS = 1


@card_stat_grant("lonely_battlefield", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _lonely_battlefield_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """ "Personalities without Followers have -2F. Commanders have +1F." The text names no
    battlefield, so it reaches every such card in play."""
    if stat is not Stat.FORCE or not any(held is card for held in game.table.battlefield.cards):
        return ()
    alone = isinstance(card.printed, PersonalityPrint) and not followers_of(game, card)
    commander = keywords.COMMANDER in effective_keywords(game, card)
    return (
        LONELY_BATTLEFIELD_PENALTY if alone else 0,
        LONELY_BATTLEFIELD_COMMANDER_BONUS if commander else 0,
    )


register_terrain("lonely_battlefield", ruleset=ruleset.SHATTERED_EMPIRE.name)


# --- Mahatsu Sensei ---

MAHATSU_SENSEI_GOLD_PRODUCTION = 3


@card_stat_limit("mahatsu_sensei", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _mahatsu_sensei_stat_limit(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> Limits:
    """ "Your Stronghold has a minimum Gold Production of 3." """
    if stat is not Stat.GOLD_PRODUCTION or not isinstance(card.printed, StrongholdPrint):
        return NO_LIMITS
    if card is not seat_stronghold(game, source.owner):
        return NO_LIMITS
    return Limits(minimum=MAHATSU_SENSEI_GOLD_PRODUCTION)


def _mahatsu_sensei_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """ ":bow:: Bow your Stronghold to ..." Both bow, and a seat with no Stronghold standing
    cannot pay."""
    stronghold = seat_stronghold(game, source.owner)
    if stronghold is None:
        return [Unpayable("no Stronghold to bow")]
    return [*bow_cost(game, node, source), Bow(stronghold.id)]


def _mahatsu_sensei_rings_in(
    game: GameState, source_id: str, pile: list[L5RCard]
) -> tuple[str, ...]:
    """The non-attachment, non-Shadowlands Rings in ``pile``, as the Sensei's action counts
    them."""
    asking = Asking.action(game.table.cards_by_id[source_id])
    return tuple(
        card.id
        for card in pile
        if counts_as(game, card, RingPrint, asking)
        and not isinstance(card.printed, AttachmentPrint)
        and keywords.SHADOWLANDS not in effective_keywords(game, card)
    )


def _mahatsu_sensei_search_fate_deck(
    game: GameState, source_id: str, seat: PlayerId
) -> list[Effect]:
    """The second area searched. The deck is shuffled whatever the search found (CR, Search)."""
    deck = DeckKey(seat, Side.FATE)
    rings = _mahatsu_sensei_rings_in(game, source_id, game.table.decks[deck].cards)
    search = [Choose(seat, rings, 0, 1, "mahatsu_sensei_ring", source_id)] if rings else []
    return [*search, ShuffleDeck(deck)]


@choice_resolver("mahatsu_sensei_ring", prompt="Search your Fate deck for a Ring")
def _resolve_mahatsu_sensei_ring(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return []
    return [Show(chosen[0]), MoveToHand(chosen[0], seat)]


@choice_resolver("mahatsu_sensei_discard_ring", prompt="Search your discard pile for a Ring")
def _resolve_mahatsu_sensei_discard_ring(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """A Ring found in the discard pile ends the search with the Fate deck unsearched, so it is not
    shuffled. Finding none there moves on to the deck (CR, Search)."""
    if not chosen:
        return _mahatsu_sensei_search_fate_deck(game, source_id, seat)
    return [Show(chosen[0]), MoveToHand(chosen[0], seat)]


@choice_resolver("mahatsu_sensei_search")
def _resolve_mahatsu_sensei_search(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Search your discard pile, then Fate deck, for a non-attachment, non-:shadowlands: Ring,
    show it, and put it in your hand." The areas are searched in the order printed, and the seat
    says what it found in the first before moving to the second (CR, Search)."""
    discard = game.table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)].cards
    rings = _mahatsu_sensei_rings_in(game, source_id, discard)
    if not rings:
        return _mahatsu_sensei_search_fate_deck(game, source_id, seat)
    return [Choose(seat, rings, 0, 1, "mahatsu_sensei_discard_ring", source_id)]


def _mahatsu_sensei_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The search, evaluated as it resolves, so it looks through the piles only after the Interrupt
    step closes."""
    return [Evaluate("mahatsu_sensei_search", source.id, source.owner)]


register_ability(
    "mahatsu_sensei",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_mahatsu_sensei_cost,
        targets=itself,
        effects=_mahatsu_sensei_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Matsu Gonshiro, Soul of Matsu Shimei ---

GONSHIRO_UNIT_COST = 9


@before_entering_play("matsu_gonshiro_soul_of_matsu_shimei", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _matsu_gonshiro_soul_of_matsu_shimei_before_entering_play(
    game: GameState, card: L5RCard
) -> list[Effect]:
    """Before Gonshiro enters play, dishonor him. "You must assign Gonshiro to a battlefield
    whenever legal" is a restriction on the seat and is not modeled."""
    return [Dishonor(card.id, Trait(card.id))]


def _matsu_gonshiro_soul_of_matsu_shimei_unit_gold_cost(
    game: GameState, personality: L5RCard
) -> int:
    return sum(card.gold_cost or 0 for card in (personality, *attachments_of(game, personality)))


def _matsu_gonshiro_soul_of_matsu_shimei_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """The enemy Personalities at this battle whose unit's total Gold Cost is 9 or less."""
    return [
        card_id
        for card_id in opposing_units_in_battle(game, source.owner)
        if _matsu_gonshiro_soul_of_matsu_shimei_unit_gold_cost(
            game, game.table.cards_by_id[card_id]
        )
        <= GONSHIRO_UNIT_COST
    ]


def _matsu_gonshiro_soul_of_matsu_shimei_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """Rehonor Gonshiro: unpayable, so the ability is withheld, while he is honorable."""
    return [Rehonor(source.id)]


def _matsu_gonshiro_soul_of_matsu_shimei_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Destroy the target's unit, and after this battle ends Gonshiro commits seppuku."""
    return [
        Destroy(target.id, source.owner),
        *(DelayedEffect(effect, END_OF_BATTLE) for effect in seppuku(source.id, source.owner)),
    ]


register_ability(
    "matsu_gonshiro_soul_of_matsu_shimei",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_matsu_gonshiro_soul_of_matsu_shimei_cost,
        targets=_matsu_gonshiro_soul_of_matsu_shimei_targets,
        targeting_message="an enemy Personality whose unit's total Gold Cost is 9 or less",
        effects=_matsu_gonshiro_soul_of_matsu_shimei_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Militia Training Ground ---

MILITIA_RECRUIT = "militia_recruit"
GOLD_INSTEAD_OF_BOWING = 2


def _militia_training_ground_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """Bow, or pay 2 Gold.

    The seat is asked only while both are open to it. With one way left the card charges that one
    without asking, and with neither it is unpayable, so the ability is never offered as a question
    the seat cannot answer.
    """
    seat = source.owner
    may_bow = not source.bowed
    may_pay = can_afford(game, seat, GOLD_INSTEAD_OF_BOWING)
    if may_bow and may_pay:
        return [
            Ask(
                seat,
                f"Pay {GOLD_INSTEAD_OF_BOWING} gold instead of bowing {source.name}?",
                "militia_training_ground",
                subjects=(source.id,),
                source_id=source.id,
            )
        ]
    if may_bow:
        return [Bow(source.id)]
    if may_pay:
        return [PayGold(seat, GOLD_INSTEAD_OF_BOWING, source.name)]
    return [Unpayable(f"{source.id} can neither bow nor raise {GOLD_INSTEAD_OF_BOWING} gold")]


@choice_resolver("militia_training_ground")
def _resolve_militia_training_ground(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return [Bow(source_id)]
    return [PayGold(seat, GOLD_INSTEAD_OF_BOWING, game.table.cards_by_id[source_id].name)]


def _militia_training_ground_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    recruit = game.table.creatable_tokens[MILITIA_RECRUIT]
    return [target.id for target in creation_targets(game, source.owner, recruit)]


def _militia_training_ground_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [CreateToken(MILITIA_RECRUIT, source.owner, source.id, attach_to=target.id)]


register_ability(
    "militia_training_ground",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_militia_training_ground_cost,
        targets=_militia_training_ground_targets,
        targeting_message="your Personality",
        effects=_militia_training_ground_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Mirumoto Higashi ---

MIRUMOTO_HIGASHI_TAG = "mirumoto_higashi_draw"


@on(EnteredPlay, "mirumoto_higashi", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _mirumoto_higashi_entered_play(ctx: TriggerContext) -> list[Effect]:
    """Once per turn, after you put a Ring into play, draw a card. The trait asks, so a card
    counting as a Ring only for actions does not set it off."""
    entered = ctx.game.table.cards_by_id[ctx.event.card_id]
    if entered.owner is not ctx.card.owner:
        return []
    if not counts_as(ctx.game, entered, RingPrint, Asking.trait(ctx.card)):
        return []
    if used_this_turn(ctx.game, ctx.card, MIRUMOTO_HIGASHI_TAG):
        return []
    return [SpendOncePerTurn(ctx.card.id, MIRUMOTO_HIGASHI_TAG), DrawCard(ctx.card.owner)]


# --- Moto Tsuneo, Soul of Moto Tsume ---

MOTO_TSUNEO_HONOR_LOSS = 4


@on(EnteredPlay, "moto_tsuneo_soul_of_moto_tsume", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _moto_tsuneo_soul_of_moto_tsume_entered_play(ctx: TriggerContext) -> list[Effect]:
    """ "After Tsuneo enters play, lose 4 Honor." """
    if ctx.event.card_id != ctx.card.id:
        return []
    return [GainHonor(ctx.card.owner, -MOTO_TSUNEO_HONOR_LOSS, source_id=ctx.card.id)]


def _moto_tsuneo_soul_of_moto_tsume_join_restriction(game: GameState, seat: PlayerId) -> bool:
    """ "Will not join a player with 1 or higher Family Honor." """
    return game.table.seats[seat].honor < 1


register_join_restriction(
    "moto_tsuneo_soul_of_moto_tsume",
    _moto_tsuneo_soul_of_moto_tsume_join_restriction,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


@on(BattleSegmentStarted, "moto_tsuneo_soul_of_moto_tsume", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _moto_tsuneo_soul_of_moto_tsume_battle_segment_started(ctx: TriggerContext) -> list[Effect]:
    """ "After a Combat Segment begins, if Tsuneo is in your current army, bow all other
    Personalities in this army with 1 or higher Personal Honor." """
    event = ctx.event
    army = units_at(ctx.game, event.battlefield, ctx.card.owner)
    if event.segment is not BattleSegment.COMBAT or not any(unit is ctx.card for unit in army):
        return []
    return [
        Bow(personality.id)
        for personality in army
        if personality is not ctx.card and effective_personal_honor(ctx.game, personality) >= 1
    ]


# --- Ogre Bushi ---


@attach_restriction("ogre_bushi", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _ogre_bushi_attach_restriction(game: GameState, personality: L5RCard, card: L5RCard) -> bool:
    """ "Cannot attach Armor or Followers." """
    return not is_follower(card) and keywords.ARMOR not in effective_keywords(game, card)


# --- Okura is Released ---


def _okura_is_released_interrupt(game: GameState, source: L5RCard, effect: Fear) -> Interruption:
    """ "Interrupt: After any Fear effect from the action bows a card, destroy it."

    The destruction depends on the bow actually happening (CR, Independence of Effects), and a
    trait reading "after this bows a card" still fires before it. One play answers every Fear
    effect the action holds.
    """
    destroy = Destroy(effect.target_id, effect.cause)
    outcome = tuple(_okura_is_released_after_bow(step, destroy) for step in effect.outcome)
    return Interruption(replace(effect, outcome=outcome))


def _okura_is_released_after_bow(step: Effect, destroy: Destroy) -> Effect:
    """``step`` of a Fear's outcome with ``destroy`` following its bow, if it is one."""
    match step:
        case Bow():
            return To(step, (destroy,))
        case To(first=Bow()):
            return To(step.first, (*step.contingent, destroy))
        case _:
            return step


register_interrupt(
    "okura_is_released",
    Interrupt(
        answers=Fear,
        interrupt=_okura_is_released_interrupt,
        answers_every=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Palm Strike ---


def _palm_strike_unarmed(game: GameState, card: L5RCard) -> bool:
    return not any(
        has_keyword(game, attached, keywords.WEAPON) for attached in attachments_of(game, card)
    )


def _palm_strike_enemies(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """The enemy Personalities without a Weapon that the action may target where they stand."""
    return tuple(
        card.id
        for card in personalities_in_play(game)
        if card.owner is not seat
        and _palm_strike_unarmed(game, card)
        and location_permits(game, card)
    )


def _palm_strike_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Monks without a Weapon, once there is an enemy Personality to bow."""
    if not _palm_strike_enemies(game, source.owner):
        return []
    return [
        card.id
        for card in owned_carrying(game, source.owner, keywords.MONK)
        if not card.bowed and _palm_strike_unarmed(game, card)
    ]


def _palm_strike_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The Monk is the performer and does nothing more. The enemy is the second target."""
    enemies = _palm_strike_enemies(game, source.owner)
    return [Choose(source.owner, enemies, 1, 1, "palm_strike", source.id)]


@choice_resolver("palm_strike", prompt="Bow a target enemy Personality without a Weapon")
def _resolve_palm_strike(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Bow(chosen[0])]


register_ability(
    "palm_strike",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.KIHO}),
        cost=no_cost,
        targets=_palm_strike_targets,
        targeting_message="your unbowed Monk without a Weapon",
        effects=_palm_strike_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Plain Library ---

PLAIN_LIBRARY_LOOK = 3
PLAIN_LIBRARY_PLACE = 2


# The Shattered Empire printing. Its earlier printings spell out the Fortification entering play
# bowed and its bow for 3 Gold, which the CR and its printed production now carry.


def _plain_library_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Itself, once the action just resolved was the one that Recruited it: the Response is offered
    in the Step that Recruit opens, and the seat takes it or declines, as with Courts of Otosan
    Uchi."""
    if not action_recruited(node.answers, source.id):
        return []
    return [source.id]


def _plain_library_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    seat = source.owner
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, PLAIN_LIBRARY_LOOK)
    if not seen:
        return []
    return [
        LookAtTop(seat, fate, len(seen)),
        Choose(seat, seen, 0, PLAIN_LIBRARY_PLACE, "plain_library", source.id),
    ]


@choice_resolver(
    "plain_library",
    prompt="Place zero to two of them at the bottom of your deck",
    pick="Put on the bottom of your deck",
)
def _resolve_plain_library(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The cards go under the deck in the order picked, and the rest stay where they are."""
    return [PlaceOnDeck(chosen, DeckKey(seat, Side.FATE), to_bottom=True), EndLook()]


register_ability(
    "plain_library",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_plain_library_targets,
        effects=_plain_library_effects,
        hits_every_target=True,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Poorly Placed Garden ---


@entry_state("poorly_placed_garden", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _poorly_placed_garden_entry_state(game: GameState, card: L5RCard) -> EntryState:
    return EntryState(bowed=False)


def _poorly_placed_garden_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [GainHonor(source.owner, 2)]


register_ability(
    "poorly_placed_garden",
    Ability(
        timings=(ActionTiming.LIMITED,),
        cost=bow_cost,
        targets=itself,
        effects=_poorly_placed_garden_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Purity's Fist ---

PURITYS_FIST_MELEE = 3


def _puritys_fist_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Melee 3, with -1 strength if the target has a Two-Handed Weapon and +1 strength if the
    target is Shadowlands", both read off the target as the ability resolves."""
    two_handed = any(
        keywords.TWO_HANDED in effective_keywords(game, weapon)
        for weapon in weapons_on(game, target)
    )
    shadowlands = has_keyword(game, target, keywords.SHADOWLANDS)
    strength = PURITYS_FIST_MELEE - int(two_handed) + int(shadowlands)
    return [MeleeAttack(strength, target.id, source.owner)]


register_ability(
    "puritys_fist",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=attack_targeting(MeleeAttack),
        targeting_message=ATTACK_TARGET,
        effects=_puritys_fist_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Refugees ---

# "The target's controller may pay :g1:" and what it buys, as the card prints them.
ASHIGARU_GOLD = 1


def _refugees_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Every Personality with no Follower attached, either side's. The card names no side."""
    return [card.id for card in personalities_in_play(game) if not followers_of(game, card)]


def _refugees_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Send the target home, bow them if they moved, then offer their controller the Ashigaru.

    The offer is withheld from a controller who could not pay it, which is what "may pay" means for
    a seat with no Gold to reach.
    """
    controller = controller_of(game.table, target)
    sent_home: list[Effect] = [To(Move(target.id, Location.home(controller)), (Bow(target.id),))]
    if not can_afford(game, controller, ASHIGARU_GOLD):
        return sent_home
    return [
        *sent_home,
        Ask(
            controller,
            f"Pay {ASHIGARU_GOLD} Gold to create a 1F Ashigaru Follower and attach it to "
            f"{target.name}?",
            "refugees",
            subjects=(target.id,),
            source_id=source.id,
        ),
    ]


@choice_resolver("refugees")
def _resolve_refugees(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Declining costs nothing and buys nothing. The Follower is the controller's own."""
    if not chosen:
        return []
    return [
        PayGold(seat, ASHIGARU_GOLD, "Refugees"),
        CreateToken(ASHIGARU, seat, source_id, attach_to=chosen[0]),
    ]


register_ability(
    "refugees",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_refugees_targets,
        targeting_message="a Personality without Followers",
        effects=_refugees_effects,
        located_at=(CardLocation.HAND,),
        battle_designators=frozenset({BattleDesignator.ABSENT}),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Relentless ---


@focus_effect("relentless", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _relentless_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, if the duel is not during a battle, end the duel without resolution."

    Whether a battle is being fought is read off the attack, because a duel's steps stand over a
    battle segment without being one.
    """
    attack = game.attack
    if attack is not None and attack.current is not None:
        return []
    return [EndDuel()]


RELENTLESS_FORCE = 1
RELENTLESS_STRONGER = "Give it +1F"
RELENTLESS_WEAKER = "Give it -1F"


def _relentless_straightened(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Your target opposed card": any card in your army at the battle being fought while an
    enemy unit is there (CR, Opposed). Empty outside a battle, which is what withholds the
    action."""
    attack = game.attack
    if attack is None or attack.current is None or not opposing_units_in_battle(game, source.owner):
        return []
    return [card.id for card in army_at(game, attack.current, source.owner)]


def _relentless_changed(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A target Follower or Personality", either seat's. The Rules of Location keep it to the
    battle being fought."""
    return [card.id for card in (*personalities_in_play(game), *followers_in_play(game))]


def _relentless_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "Straighten your target opposed card. Give a target Follower or Personality +1F or -1F."
    Both targets are chosen as the action is announced, and which way the Force moves as it
    resolves."""
    (straightened,), (changed,) = groups
    return [
        Straighten(straightened.id),
        AskOption(
            seat=source.owner,
            options=(RELENTLESS_STRONGER, RELENTLESS_WEAKER),
            question=f"{changed.name}: which way does its Force move?",
            resolver="relentless_force_direction",
            source_id=source.id,
            resolver_context=(changed.id,),
        ),
    ]


@choice_resolver("relentless_force_direction")
def _resolve_relentless_force_direction(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """The text gives the change no duration, so it runs to the end of the turn (CR, Ongoing)."""
    (target_id,) = resolver_context
    amount = RELENTLESS_FORCE if chosen[0] == RELENTLESS_STRONGER else -RELENTLESS_FORCE
    return [
        GrantModifier(
            source_id=source_id,
            target_id=target_id,
            stat=Stat.FORCE,
            amount=amount,
            duration=Duration.UNTIL_END_OF_TURN,
        )
    ]


register_ability(
    "relentless",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_relentless_straightened, targeting_message="your opposed card"),
            TargetGroup(
                candidates=_relentless_changed, targeting_message="a Follower or Personality"
            ),
        ),
        effects_for_groups=_relentless_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Remote Temple ---


def _remote_temple_rings(game: GameState, source: L5RCard) -> tuple[str, ...]:
    asking = Asking.action(source)
    deck = game.table.decks[DeckKey(source.owner, Side.FATE)].cards
    return tuple(card.id for card in deck if counts_as(game, card, RingPrint, asking))


def _remote_temple_after_search(seat: PlayerId, source_id: str) -> list[Effect]:
    """The searched deck is shuffled (CR, Search), then "Discard a card. Destroy this Holding." """
    return [
        ShuffleDeck(DeckKey(seat, Side.FATE)),
        DiscardFromHand(seat, 1, seat, seat),
        Destroy(source_id, seat),
    ]


def _remote_temple_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """A deck holding no Ring is still searched, so the rest of the text resolves without one."""
    rings = _remote_temple_rings(game, source)
    if not rings:
        return _remote_temple_after_search(source.owner, source.id)
    return [Choose(source.owner, rings, 1, 1, "remote_temple", source.id)]


@choice_resolver("remote_temple", prompt="Take a Ring into your hand")
def _resolve_remote_temple(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [
        Show(chosen[0]),
        MoveToHand(chosen[0], seat),
        *_remote_temple_after_search(seat, source_id),
    ]


register_ability(
    "remote_temple",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=itself,
        hits_every_target=True,
        effects=_remote_temple_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ring of Air ---

# "Play after you resolve two or more Favor actions in one turn."
register_trait_entry(
    "ring_of_air", ActionResolved, resolved_favor_actions(2), ruleset=ruleset.SHATTERED_EMPIRE.name
)


RING_OF_AIR_MOST_STRAIGHTENED = 2


def _ring_of_air_units(game: GameState, source: L5RCard) -> tuple[tuple[str, ...], ...]:
    """Your bowed Personalities and attachments, grouped by the unit each stands in."""
    units: dict[str, list[str]] = {}
    for card in cards_in_play(game, source.owner):
        if card.bowed and isinstance(card.printed, PersonalityPrint | AttachmentPrint):
            personality = attached_to(game, card) or card
            units.setdefault(personality.id, []).append(card.id)
    return tuple(tuple(unit) for unit in units.values())


def _ring_of_air_targets(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [card_id for unit in _ring_of_air_units(game, source) for card_id in unit]


def _ring_of_air_count(
    game: GameState,
    node: ActionNode,
    source: L5RCard,
    picked: PickedTargets,
    offered: tuple[str, ...],
) -> tuple[int, int]:
    return 1, RING_OF_AIR_MOST_STRAIGHTENED


def _ring_of_air_limits(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> tuple[PickLimit, ...]:
    """ "in one unit": the first card targeted settles which unit the second may come from."""
    return (OneGroup(_ring_of_air_units(game, source)),)


def _ring_of_air_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """One straighten per target. Both are named by the one phrase, so the ability applies them at
    once rather than one after the other."""
    return [Straighten(target.id)]


register_ring(
    "ring_of_air",
    ability=Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        cost=bow_cost,
        target_groups=(
            TargetGroup(
                candidates=_ring_of_air_targets,
                count=_ring_of_air_count,
                limits=_ring_of_air_limits,
                targeting_message="your bowed cards in one unit",
            ),
        ),
        effects=_ring_of_air_effects,
        key="air",
        repeatable=True,
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Ring of Earth ---

# The pitch is the Interrupt taken from hand, which the Interrupt step plays as a Strategy.


def _ring_of_earth_condition(ctx: TriggerContext) -> bool:
    """ "Play after a battle resolves at a Province if it was not destroyed, you were not the
    Attacker, and any enemy units were ever at its battlefield." """
    event = ctx.event
    if not isinstance(event, BattleResolved) or event.province_destroyed:
        return False
    owner = ctx.card.owner
    return event.attacker is not owner and enemy_units_ever_present(event, owner)


register_trait_entry(
    "ring_of_earth",
    BattleResolved,
    _ring_of_earth_condition,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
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
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ring of Fire ---

RING_OF_FIRE_PENALTY = -4


def _ring_of_fire_condition(ctx: TriggerContext) -> bool:
    """ "Play after you win a duel during a battle, if your Personality did not enter the duel with
    higher duel stat than the other." The stats it entered on are the ones its declaration
    recorded."""
    game, owner = ctx.game, ctx.card.owner
    if owner not in ctx.event.winners or game.attack is None or game.attack.current is None:
        return False
    declared = next(
        event
        for event in reversed(game.turn_events)
        if isinstance(event, DuelDeclared) and event.source_card_id == ctx.event.source_card_id
    )
    if declared.challenger is owner:
        return declared.challenger_stat <= declared.challenged_stat
    return declared.challenged_stat <= declared.challenger_stat


register_trait_entry(
    "ring_of_fire",
    DuelResolved,
    _ring_of_fire_condition,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


def _ring_of_fire_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    enemy = (*personalities_in_play(game), *followers_in_play(game))
    return [card.id for card in enemy if card.owner is not source.owner]


def _ring_of_fire_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        GrantModifier(
            source.id, target.id, Stat.FORCE, RING_OF_FIRE_PENALTY, Duration.UNTIL_END_OF_TURN
        )
    ]


register_ring(
    "ring_of_fire",
    ability=Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_ring_of_fire_targets,
        effects=_ring_of_fire_effects,
        key="fire",
        repeatable=True,
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Ring of the Void ---

# The draw's follow-up is the resolver the Onyx printing registers under "ring_of_the_void": the
# two texts differ only in the designator.


def _ring_of_the_void_condition(game: GameState, source: L5RCard) -> bool:
    """ "Play if you ever have the same number of Fate cards in play as in your hand, not counting
    this Ring." """
    in_hand = sum(1 for card in cards_in_hand(game, source.owner) if card is not source)
    return len(fate_cards_in_play(game, source.owner)) == in_hand


register_condition_entry(
    "ring_of_the_void", _ring_of_the_void_condition, ruleset=ruleset.SHATTERED_EMPIRE.name
)


def _ring_of_the_void_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner), Evaluate("ring_of_the_void", source.id, source.owner)]


register_ring(
    "ring_of_the_void",
    ability=Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=itself,
        effects=_ring_of_the_void_effects,
        hits_every_target=True,
        key="void",
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Ring of Water ---


def _ring_of_water_condition(ctx: TriggerContext) -> bool:
    """ "Play after a battle resolves where you control a Terrain and destroyed a Province." The
    Attacker is the one who destroys a Province (CR, Battle Resolution)."""
    event = ctx.event
    if not isinstance(event, BattleResolved) or not event.province_destroyed:
        return False
    owner = ctx.card.owner
    return event.attacker is owner and controls_terrain_at(
        ctx.game, owner, battlefield=event.battlefield
    )


register_trait_entry(
    "ring_of_water",
    BattleResolved,
    _ring_of_water_condition,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


def _ring_of_water_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your Personalities at the current battlefield, to move home, and, while an enemy unit is
    there to oppose them, your Personalities anywhere else, to move to it."""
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
        repeatable=True,
    ),
    pitch=printed_line_without_cost,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Sanctioned Duel ---

SANCTIONED_DUEL_REFUSAL_HONOR = 2

# The refusal resolver's key, named so the bot policy and the card cannot drift apart. The
# decorator below spells it out, because the card-layout hook reads that argument statically.
SANCTIONED_DUEL_RESOLVER = "sanctioned_duel_refusal"

SANCTIONED_DUEL_REFUSE = "Refuse the challenge"
SANCTIONED_DUEL_ACCEPT = "Accept the challenge"


def _sanctioned_duel_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Personalities that have a Personality they may challenge, which the card
    targets as the challenger.

    Both targets have to exist for the challenge to happen, and the second is picked after this
    one, so an ability offered on a challenger with nobody to challenge would resolve into a pick
    with nothing to pick.
    """
    personalities = personalities_in_play(game)
    return [
        card.id
        for card in personalities
        if card.owner is source.owner
        and not card.bowed
        and any(challenge_can_be_made(game, card.id, other.id) for other in personalities)
    ]


def _sanctioned_duel_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Having targeted the challenger, pick whom it challenges. One ability takes one target, so
    the challenged Personality is a pick of its own.

    Nothing at all where the last opposing Personality left between the announcement and here: the
    challenge does not happen, and a ``Choose`` of one from none would pend unanswerably.
    """
    challenged = tuple(
        card.id
        for card in personalities_in_play(game)
        if challenge_can_be_made(game, target.id, card.id)
    )
    if not challenged:
        return []
    return [
        Choose(
            seat=source.owner,
            candidates=challenged,
            minimum=1,
            maximum=1,
            resolver="sanctioned_duel_challenge",
            source_id=target.id,
            resolver_context=(source.id,),
        )
    ]


@choice_resolver("sanctioned_duel_challenge", prompt="Choose the Personality to challenge")
def _resolve_sanctioned_duel_challenge(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """Pay what cards in play add to the cost of the challenge, then put it to the challenged
    Personality's controller, who may refuse it (CR, Challenge). ``source_id`` is the challenger,
    picked as the card's target, and ``resolver_context`` carries the Strategy that is asking."""
    challenged = game.table.cards_by_id[chosen[0]]
    (strategy,) = resolver_context
    return [
        *challenge_costs(game, source_id, challenged.id),
        AskOption(
            seat=challenged.owner,
            options=(SANCTIONED_DUEL_REFUSE, SANCTIONED_DUEL_ACCEPT),
            question=f"{challenged.name} is challenged to a duel",
            resolver=SANCTIONED_DUEL_RESOLVER,
            source_id=strategy,
            resolver_context=(source_id, challenged.id),
        ),
    ]


@choice_resolver("sanctioned_duel_refusal")
def _resolve_sanctioned_duel_refusal(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """A refused challenge creates no duel at all (CR, Challenge), so the refusal branch resolves
    as ordinary effects, with no duel for a consequence to wait on."""
    challenger, challenged = resolver_context
    # The answering seat is the challenged one, so every branch reads the acting seat off the
    # challenger instead: the Strategy is its controller's, and so is what the branch does.
    challenging_seat = game.table.cards_by_id[challenger].owner
    if chosen[0] == SANCTIONED_DUEL_REFUSE:
        return [
            Dishonor(challenged, challenging_seat),
            GainHonor(challenging_seat, SANCTIONED_DUEL_REFUSAL_HONOR),
        ]
    return [
        StartDuel(challenger, challenged, source_id),
        DelayedEffect(
            Evaluate("sanctioned_duel_loser", source_id, challenging_seat), DUEL_CONSEQUENCES
        ),
    ]


@choice_resolver("sanctioned_duel_loser")
def _resolve_sanctioned_duel_loser(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The loser is only known once the duel is decided, so the destruction is delayed to the
    duel's end and reads the outcome there. A duel both Personalities lost destroys both, and a
    challenge that did not happen destroys nobody rather than reading off the next duel to end."""
    duel = duel_decided_by(game, source_id)
    if duel is None:
        return []
    return [Destroy(duel.duelist_of(loser), seat) for loser in duel.outcome.losers]


register_ability(
    "sanctioned_duel",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_sanctioned_duel_targets,
        targeting_message="your unbowed Personality",
        effects=_sanctioned_duel_effects,
        located_at=(CardLocation.HAND,),
        keywords=frozenset({keywords.IAIJUTSU}),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Seppun Blade ---


def _seppun_blade_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Discard a card unless this Personality is opposed, then draw a card." """
    return [Evaluate("seppun_blade_discard", source.id, source.owner), DrawCard(source.owner)]


@choice_resolver("seppun_blade_discard")
def _resolve_seppun_blade_discard(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The discard, unless the bearer is opposed as it would resolve."""
    bearer = attached_to(game, game.table.cards_by_id[source_id])
    if bearer is not None and bearer.id in opposed_units_in_battle(game, seat):
        return []
    return [DiscardFromHand(seat, 1, seat, seat)]


register_ability(
    "seppun_blade",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=itself,
        effects=_seppun_blade_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Shadowlands Ambassador ---


@card_stat_grant("shadowlands_ambassador", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _shadowlands_ambassador_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """This Personality has -1PH. The Force 2 and the -1 Chi are printed on the card."""
    if stat is not Stat.PERSONAL_HONOR or attached_to(game, source) is not card:
        return ()
    return (-1,)


# Once a turn, his Personality may ignore the cost of bowing to pay for one of their own abilities.
register_bow_waiver("shadowlands_ambassador", ruleset=ruleset.SHATTERED_EMPIRE.name)


# --- Shigekawa's Court ---


@lobby_bonus_grant("shigekawas_court", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _shigekawas_court_lobby_bonus(game: GameState, card: L5RCard) -> int:
    """ "You have a +5 Lobby Bonus." Whatever amount a Lobby action checks about its controller, not
    Family Honor alone. Its ":bow:: Produce 1 Gold" is the Gold Production it prints."""
    return 5


def _shigekawas_court_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The Personalities who Lobbied this turn. Anyone's is legal, since the card says "a target
    Personality" rather than "your target Personality"."""
    return [
        card.id for card in personalities_in_play(game) if used_this_turn(game, card, LOBBIED_TAG)
    ]


def _shigekawas_court_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Straighten(target.id)]


register_ability(
    "shigekawas_court",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_shigekawas_court_targets,
        targeting_message="a Personality who Lobbied this turn",
        effects=_shigekawas_court_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Shinjo Mayuko, Soul of Shinjo Wei ---

MAYUKO_FIRST_MELEE = 4
MAYUKO_SECOND_MELEE = 3


def _shinjo_mayuko_soul_of_shinjo_wei_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """Dishonor Mayuko: unpayable, so the ability is withheld, once she is dishonorable."""
    return [Dishonor(source.id, source.owner)]


def _shinjo_mayuko_soul_of_shinjo_wei_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """A Melee 4, then a Melee 3 with its own target. The second is chosen once the first has
    resolved, and the first target is left out of it: a survivor of Melee 4 is beyond Melee 3."""
    others = tuple(
        card_id for card_id in attack_targets(game, source, MeleeAttack) if card_id != target.id
    )
    second = (
        [Choose(source.owner, others, 1, 1, "shinjo_mayuko_second_melee", source.id)]
        if others
        else []
    )
    return [MeleeAttack(MAYUKO_FIRST_MELEE, target.id, source.owner), *second]


@choice_resolver("shinjo_mayuko_second_melee", prompt=f"Melee {MAYUKO_SECOND_MELEE} Attack")
def _resolve_shinjo_mayuko_second_melee(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [MeleeAttack(MAYUKO_SECOND_MELEE, chosen[0], seat)] if chosen else []


register_ability(
    "shinjo_mayuko_soul_of_shinjo_wei",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_shinjo_mayuko_soul_of_shinjo_wei_cost,
        targets=attack_targeting(MeleeAttack),
        targeting_message=ATTACK_TARGET,
        effects=_shinjo_mayuko_soul_of_shinjo_wei_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Shinjo Saeki, Clan Champion (Experienced 2) ---


CAVALRY_FOLLOWER = "cavalry"


@on(EnteredPlay, "shinjo_saeki_clan_champion_experienced_2", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _shinjo_saeki_clan_champion_experienced_2_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After Saeki enters play, create and Equip a 1F Cavalry Follower to each of your Cavalry
    Personalities, himself included, since he carries the keyword."""
    if ctx.event.card_id != ctx.card.id:
        return []
    cavalry = ctx.game.table.creatable_tokens[CAVALRY_FOLLOWER]
    riders = creation_targets(ctx.game, ctx.card.owner, cavalry, keyword=keywords.CAVALRY)
    followers = (
        CreateToken(CAVALRY_FOLLOWER, ctx.card.owner, ctx.card.id, attach_to=rider.id)
        for rider in riders
    )
    return [Simultaneously(tuple(followers))]


# --- Skeletal Troops ---

SKELETAL_TROOPS_HONOR_LOSS = 2
SKELETAL_TROOPS_FEAR = 3


@on(EnteredPlay, "skeletal_troops", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _skeletal_troops_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Follower enters play, lose 2 Honor."""
    if ctx.event.card_id != ctx.card.id:
        return []
    return [GainHonor(ctx.card.owner, -SKELETAL_TROOPS_HONOR_LOSS, source_id=ctx.card.id)]


def _skeletal_troops_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Fear(SKELETAL_TROOPS_FEAR, target.id, source.owner)]


register_ability(
    "skeletal_troops",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(Fear),
        targeting_message=ATTACK_TARGET,
        effects=_skeletal_troops_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Slanderer ---


def _slanderer_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Every Personality, while the controller has a Courtier or Magistrate: "If you control a
    Courtier or Magistrate" is the whole condition, and an ability with nobody it may dishonor
    is not offered."""
    if not any(
        has_keyword(game, card, keywords.COURTIER) or has_keyword(game, card, keywords.MAGISTRATE)
        for card in owned_personalities(game, source.owner)
    ):
        return []
    return [card.id for card in personalities_in_play(game)]


def _slanderer_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Dishonor(target.id, source.owner)]


register_ability(
    "slanderer",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=bow_cost,
        targets=_slanderer_targets,
        targeting_message="a Personality",
        effects=_slanderer_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Sneak Attack ---


def _sneak_attack_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Hand the Attacker the opportunity the Combat Segment would otherwise open on the Defender.

    An Engage action reaches a segment that has not started, so the grant is held until it does. It
    resolves at the next Combat Segment to open, which is this battle's. A held effect is spent
    when it fires, so it cannot reach the battle after.
    """
    return [DelayedEffect(GrantPriority(game.attack.attacker), BEGINNING_OF_COMBAT)]


register_ability(
    "sneak_attack",
    Ability(
        timings=(ActionTiming.ENGAGE,),
        cost=no_cost,
        targets=itself,
        effects=_sneak_attack_effects,
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Spearmen of the Akasha ---

NAGA_FOLLOWER = "naga"


@on(CardDiscarded, "spearmen_of_the_akasha", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _spearmen_of_the_akasha_card_discarded(ctx: TriggerContext) -> list[Effect]:
    """After the Spearmen reach the discard from hand or deck, offer to banish them for a 1F Naga
    Follower on one of the seat's Naga Personalities.

    Nothing is offered with nobody to carry it. The Follower is the whole of what banishing buys, so
    a board with no Naga Personality leaves the card nothing it could do.
    """
    if ctx.event.card_id != ctx.card.id:
        return []
    if ctx.event.from_location not in (CardLocation.HAND, CardLocation.DECK):
        return []
    seat = ctx.card.owner
    naga = ctx.game.table.creatable_tokens[NAGA_FOLLOWER]
    bearers = tuple(
        bearer.id for bearer in creation_targets(ctx.game, seat, naga, keyword=keywords.NAGA)
    )
    if not bearers:
        return []
    return [Choose(seat, bearers, 0, 1, "spearmen_of_the_akasha", ctx.card.id)]


@choice_resolver("spearmen_of_the_akasha", prompt="Banish the Spearmen to Equip a Naga Follower")
def _resolve_spearmen_of_the_akasha(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Banishing is what buys the Follower, so declining
    leaves the Spearmen lying in the discard."""
    if not chosen:
        return []
    return [Banish(source_id), CreateToken(NAGA_FOLLOWER, seat, source_id, attach_to=chosen[0])]


# --- Stockpiled Weapon ---


@choice_resolver("stockpiled_weapon", prompt="Search your Fate deck for a Stockpiled Weapon")
def _resolve_stockpiled_weapon(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [
        Show(chosen[0]),
        MoveToHand(chosen[0], seat),
        ShuffleDeck(DeckKey(seat, Side.FATE)),
    ]


def _stockpiled_weapon_invest(game: GameState, source: L5RCard, amount: int) -> list[Effect]:
    """Fetch another copy out of the Fate deck, or nothing when the deck holds none. The Invest is
    then a pure surcharge, which the card does not forbid paying."""
    seat = source.owner
    deck = game.table.decks[DeckKey(seat, Side.FATE)].cards
    copies = tuple(card.id for card in deck if card.printed_id == "stockpiled_weapon")
    if not copies:
        return []
    return [Choose(seat, copies, 1, 1, "stockpiled_weapon", source.id)]


register_invest(
    "stockpiled_weapon",
    InvestAbility((1,), _stockpiled_weapon_invest),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Suiteiru no Oni ---

SUITEIRUS_PODLING = "suiteirus_podling"


def _suiteiru_no_oni_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """His own controller's unbowed Personalities, himself among them."""
    return [
        personality.id
        for personality in owned_personalities(game, source.owner)
        if not personality.bowed
    ]


def _suiteiru_no_oni_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Destroy the target, then divide a Podling per point of his Chi among the Personalities left.

    The bearers are read before the target is destroyed but exclude him, since he is on his way out
    and cannot carry what his own death creates. A target with no Chi, or a board where he was the
    last Personality, leaves nothing to divide and nothing to ask.
    """
    podlings = effective_chi(game, target)
    printed = game.table.creatable_tokens[SUITEIRUS_PODLING]
    bearers = tuple(
        personality.id
        for personality in creation_targets(game, source.owner, printed)
        if personality.id != target.id
    )
    destroy = Destroy(target.id, source.owner)
    if not podlings or not bearers:
        return [destroy]
    return [
        destroy,
        AskDistribution(source.owner, bearers, podlings, "suiteiru_no_oni", source.id),
    ]


@choice_resolver(
    "suiteiru_no_oni", prompt="Attach the Oni Followers to one or more of your Personalities"
)
def _resolve_suiteiru_no_oni(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Create one Podling per name in ``chosen``, so a Personality named twice carries two, and pay
    for the lot in Honor."""
    podlings = (
        CreateToken(SUITEIRUS_PODLING, seat, source_id, attach_to=bearer) for bearer in chosen
    )
    return [Simultaneously(tuple(podlings)), GainHonor(seat, -len(chosen), source_id=source_id)]


register_ability(
    "suiteiru_no_oni",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_suiteiru_no_oni_targets,
        targeting_message="your unbowed Personality",
        effects=_suiteiru_no_oni_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Tamori Tsushima ---

TAMORI_TSUSHIMA_GOLD = 3
DRAGON_YOJIMBO = "tsushimas_guard"
TAMORI_TSUSHIMA_CREATE = "Create and Recruit a Samurai Yojimbo"


def _tamori_tsushima_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [PayGold(source.owner, TAMORI_TSUSHIMA_GOLD, source.name)]


def _tamori_tsushima_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Himself, once the action just resolved Recruited him."""
    return [source.id] if action_recruited(node.answers, source.id) else []


def _tamori_tsushima_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Create and Recruit (without further cost) a 2F/2C/3GC/2PH Samurai Yojimbo Dragon Clan
    Personality, or put a Ring from your hand into play. With no Ring in hand there is nothing to
    choose between."""
    rings = _tamori_tsushima_rings(game, source.id)
    if not rings:
        return [_tamori_tsushima_yojimbo(source.owner, source.id)]
    return [
        Choose(
            source.owner,
            rings,
            minimum=1,
            maximum=1,
            resolver="tamori_tsushima",
            source_id=source.id,
            options=(TAMORI_TSUSHIMA_CREATE,),
        )
    ]


def _tamori_tsushima_yojimbo(seat: PlayerId, source_id: str) -> CreateToken:
    return CreateToken(DRAGON_YOJIMBO, seat, source_id, recruit=True)


def _tamori_tsushima_rings(game: GameState, source_id: str) -> tuple[str, ...]:
    """The cards in his controller's hand that are Rings for his action."""
    source = game.table.cards_by_id[source_id]
    asking = Asking.action(source)
    return tuple(
        card.id
        for card in cards_in_hand(game, source.owner)
        if counts_as(game, card, RingPrint, asking)
    )


@choice_resolver(
    "tamori_tsushima",
    prompt="Pick a Ring to put into play",
    pick="Put this Ring into play, it does not count towards an Enlightenment Victory",
)
def _resolve_tamori_tsushima(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """If the Ring enters play, while it remains in play it does not count towards an
    Enlightenment Victory. It enters under the exclusion, so the victory never sees it without."""
    (answer,) = chosen
    if answer == TAMORI_TSUSHIMA_CREATE:
        return [_tamori_tsushima_yojimbo(seat, source_id)]
    excluded = EnlightenmentExclusion(source_id, answer, Duration.PERMANENT)
    return [PutIntoPlay(answer, entering_under=(excluded,))]


register_ability(
    "tamori_tsushima",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=_tamori_tsushima_cost,
        targets=_tamori_tsushima_targets,
        effects=_tamori_tsushima_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Temple to the Elements ---

# In the order the card names them.
TEMPLE_TO_THE_ELEMENTS_ELEMENTS = (keywords.AIR, keywords.EARTH, keywords.FIRE, keywords.WATER)


def _temple_to_the_elements_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Your Monks and Shugenja, Followers among them, bowed or not."""
    return [
        card.id for card in owned_carrying(game, source.owner, keywords.MONK, keywords.SHUGENJA)
    ]


def _temple_to_the_elements_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        AskOption(
            source.owner,
            TEMPLE_TO_THE_ELEMENTS_ELEMENTS,
            f"Give {target.name} which element?",
            "temple_to_the_elements",
            source.id,
            resolver_context=(target.id,),
        )
    ]


@choice_resolver("temple_to_the_elements")
def _resolve_temple_to_the_elements(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """The text gives no duration, so the keyword lasts until the end of the turn (CR, Ongoing)."""
    return [GrantKeyword(source_id, resolver_context[0], chosen[0], Duration.UNTIL_END_OF_TURN)]


register_ability(
    "temple_to_the_elements",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_temple_to_the_elements_targets,
        targeting_message="your Monk or Shugenja",
        effects=_temple_to_the_elements_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Ancient Castle of the Lion ---

ANCIENT_CASTLE_HONOR = 1


def _the_ancient_castle_of_the_lion_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """The enemy's defending Personalities: none while the Stronghold's controller defends."""
    attack = game.attack
    if attack is None or attack.attacker is not source.owner:
        return []
    return list(opposing_units_in_battle(game, source.owner))


def _the_ancient_castle_of_the_lion_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Move home a target enemy defending Personality. You may target your Personality with
    higher Personal Honor to straighten this Stronghold and gain 1 Honor." The second target is
    optional, chosen as the ability resolves among the controller's Personalities at the battle."""
    honor = effective_personal_honor(game, target)
    higher = tuple(
        card.id
        for card in units_at(game, game.attack.current, source.owner)
        if effective_personal_honor(game, card) > honor
    )
    effects: list[Effect] = [Move(target.id, Location.home(controller_of(game.table, target)))]
    if higher:
        effects.append(
            Choose(source.owner, higher, 0, 1, "the_ancient_castle_of_the_lion", source.id)
        )
    return effects


@choice_resolver(
    "the_ancient_castle_of_the_lion",
    prompt="You may target your Personality with higher Personal Honor to straighten this "
    "Stronghold and gain 1 Honor",
)
def _resolve_the_ancient_castle_of_the_lion(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return []
    return [Straighten(source_id), GainHonor(seat, ANCIENT_CASTLE_HONOR, personalities=chosen)]


register_ability(
    "the_ancient_castle_of_the_lion",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_the_ancient_castle_of_the_lion_targets,
        effects=_the_ancient_castle_of_the_lion_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Ancient Castle of the Lion (back) ---


@card_stat_grant("the_ancient_castle_of_the_lion__back", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_ancient_castle_of_the_lion__back_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """Your attacking Lion Clan Personalities have +1F: the controller's Lion Personalities in an
    attacking army, at any battlefield of the controller's own attack (CR, Attack)."""
    attack = game.attack
    if stat is not Stat.FORCE or card.owner is not source.owner or attack is None:
        return ()
    if attack.attacker is not source.owner or ruleset.LION not in card_alignments(game, card):
        return ()
    return (1 if location_of(game.table, card).battlefield is not None else 0,)


def _the_ancient_castle_of_the_lion__back_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        Move(target.id, Location.home(controller_of(game.table, target))),
        GainHonor(source.owner, ANCIENT_CASTLE_HONOR),
    ]


register_ability(
    "the_ancient_castle_of_the_lion__back",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_the_ancient_castle_of_the_lion_targets,
        effects=_the_ancient_castle_of_the_lion__back_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Dark Capital of the Spider ---

register_honor_loss_reduction(
    "the_dark_capital_of_the_spider",
    honor_loss_reduced_by(1),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


def _the_dark_capital_of_the_spider_targets(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    return [card.id for card in personalities_in_play(game)]


def _the_dark_capital_of_the_spider_feared(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """The Fear's target, chosen with the action's other targets (CR, Good Faith Rule)."""
    return attack_targets(game, source, Fear)


def _the_dark_capital_of_the_spider_fear_count(
    game: GameState,
    node: ActionNode,
    source: L5RCard,
    picked: PickedTargets,
    offered: tuple[str, ...],
) -> tuple[int, int]:
    """One Fear target when the Personality targeted first is yours, and none otherwise, since
    there is then no Fear."""
    yours = game.table.cards_by_id[picked[0][0]].owner is source.owner
    return (1, 1) if yours else (0, 0)


def _the_dark_capital_of_the_spider_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "Give a target Personality Shadowlands. If they are yours, Fear equal to their Force.
    Otherwise, take an additional action." """
    (target,), feared = groups
    shadowlands = GrantKeyword(
        source.id, target.id, keywords.SHADOWLANDS, Duration.UNTIL_END_OF_TURN
    )
    if target.owner is not source.owner:
        return [shadowlands, AdditionalAction(source.owner, source.id)]
    fears = (Fear(0, card.id, source.owner, force_of=target.id) for card in feared)
    return [shadowlands, *fears]


register_ability(
    "the_dark_capital_of_the_spider",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_the_dark_capital_of_the_spider_targets),
            TargetGroup(
                candidates=_the_dark_capital_of_the_spider_feared,
                count=_the_dark_capital_of_the_spider_fear_count,
                targeting_message=ATTACK_TARGET,
            ),
        ),
        effects_for_groups=_the_dark_capital_of_the_spider_effects,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Dark Capital of the Spider (back) ---

register_honor_loss_reduction(
    "the_dark_capital_of_the_spider__back",
    honor_loss_reduced_by(2),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


def _the_dark_capital_of_the_spider__back_in_battle(game: GameState, source: L5RCard) -> bool:
    return ActionTiming.BATTLE in permitted_timings_in(game, action_round(game), source.owner)


def _the_dark_capital_of_the_spider__back_fear_count(
    game: GameState,
    node: ActionNode,
    source: L5RCard,
    picked: PickedTargets,
    offered: tuple[str, ...],
) -> tuple[int, int]:
    """As the front's, and only when "this is a Battle"."""
    if not _the_dark_capital_of_the_spider__back_in_battle(game, source):
        return (0, 0)
    return _the_dark_capital_of_the_spider_fear_count(game, node, source, picked, offered)


def _the_dark_capital_of_the_spider__back_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "If they are yours and this is a Battle, Fear equal to their Force. Otherwise, take an
    additional action." Taken as an Open, even on the controller's own Personality, it is the
    additional action."""
    if _the_dark_capital_of_the_spider__back_in_battle(game, source):
        return _the_dark_capital_of_the_spider_effects(game, node, source, groups)
    (target,), _ = groups
    return [
        GrantKeyword(source.id, target.id, keywords.SHADOWLANDS, Duration.UNTIL_END_OF_TURN),
        AdditionalAction(source.owner, source.id),
    ]


register_ability(
    "the_dark_capital_of_the_spider__back",
    Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        cost=no_cost,
        target_groups=(
            TargetGroup(candidates=_the_dark_capital_of_the_spider_targets),
            TargetGroup(
                candidates=_the_dark_capital_of_the_spider_feared,
                count=_the_dark_capital_of_the_spider__back_fear_count,
                targeting_message=ATTACK_TARGET,
            ),
        ),
        effects_for_groups=_the_dark_capital_of_the_spider__back_effects,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Desiccated ---

DESICCATED_HONOR_LOSS = 3


@on(EnteredPlay, "the_desiccated", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_desiccated_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Follower enters play, lose 3 Honor."""
    if ctx.event.card_id != ctx.card.id:
        return []
    return [GainHonor(ctx.card.owner, -DESICCATED_HONOR_LOSS, source_id=ctx.card.id)]


@equips_from_discard("the_desiccated", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_desiccated_equips_from_discard(game: GameState, card: L5RCard) -> bool:
    """You may Equip this Follower from your discard pile."""
    return True


# --- The Enlightened Path of the Dragon ---

# The key a target Ring's ability or Interrupt is copied under, for the additional action taken
# from it "ignoring bow costs".
ENLIGHTENED_PATH_COPY = "enlightened_path"


def _the_enlightened_path_of_the_dragon_rings(game: GameState, source: L5RCard) -> list[L5RCard]:
    """Your Rings in play, unbowed since a bowed card's abilities cannot be used, and those in your
    Fate discard pile."""
    asking = Asking.action(source)
    in_play = [ring for ring in rings_in_play(game, source.owner, asking) if not ring.bowed]
    pile = game.table.zones[ZoneKey(source.owner, ZoneRole.FATE_DISCARD)].cards
    return in_play + [card for card in pile if counts_as(game, card, RingPrint, asking)]


def _the_enlightened_path_of_the_dragon_printed(
    game: GameState, ring: L5RCard, taken_as: ActionTiming
) -> Ability | None:
    """The ability ``ring`` prints in play under ``taken_as``, leaving out its cast from hand. None
    for the Interrupt, which no Ring's ability is taken as."""
    return next(
        (
            ability
            for ability in printed_abilities(game, ring)
            if CardLocation.BATTLEFIELD in ability.located_at and taken_as in ability.timings
        ),
        None,
    )


def _the_enlightened_path_of_the_dragon_taken_as(game: GameState, source: L5RCard) -> ActionTiming:
    """Battle during a battle, where an Open action cannot be taken, and Open otherwise."""
    permitted = permitted_timings_in(game, action_round(game), source.owner)
    return ActionTiming.BATTLE if ActionTiming.BATTLE in permitted else ActionTiming.OPEN


def _the_enlightened_path_of_the_dragon_follow_up(
    game: GameState, source: L5RCard, ring: L5RCard, taken_as: ActionTiming, follow_up: Action
) -> list[Effect]:
    """Grant ``ring`` its copy for ``taken_as`` until the additional action is spent, open that
    action to ``follow_up`` alone, and reshuffle a Ring taken from the discard pile once it is."""
    seat = source.owner
    effects: list[Effect] = [
        GrantSeatAbility(source.id, seat, (ring.id, taken_as.name), ADDITIONAL_ACTION_SPENT),
        AdditionalAction(seat, source.id, frozenset({follow_up})),
    ]
    pile = game.table.zones[ZoneKey(seat, ZoneRole.FATE_DISCARD)].cards
    if any(card is ring for card in pile):
        fate = DeckKey(seat, Side.FATE)
        effects += [
            DelayedEffect(MoveToDeck(ring.id, fate, from_top=0), ADDITIONAL_ACTION_SPENT),
            DelayedEffect(ShuffleDeck(fate), ADDITIONAL_ACTION_SPENT),
        ]
    return effects


def _the_enlightened_path_of_the_dragon_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """Taken as a Battle or Open action, the one ability spends its use as an Interrupt too."""
    return [SpendOncePerTurn(source.id, INTERRUPT_TAG)]


def _the_enlightened_path_of_the_dragon_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    taken_as = _the_enlightened_path_of_the_dragon_taken_as(game, source)
    return [
        ring.id
        for ring in _the_enlightened_path_of_the_dragon_rings(game, source)
        if _the_enlightened_path_of_the_dragon_printed(game, ring, taken_as) is not None
    ]


def _the_enlightened_path_of_the_dragon_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    taken_as = _the_enlightened_path_of_the_dragon_taken_as(game, source)
    follow_up = ActivateAbility(target.id, ENLIGHTENED_PATH_COPY)
    return _the_enlightened_path_of_the_dragon_follow_up(game, source, target, taken_as, follow_up)


ENLIGHTENED_PATH_ABILITY = Ability(
    timings=(ActionTiming.BATTLE,),
    cost=_the_enlightened_path_of_the_dragon_cost,
    targets=_the_enlightened_path_of_the_dragon_targets,
    effects=_the_enlightened_path_of_the_dragon_effects,
    tireless=True,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)

register_ability("the_enlightened_path_of_the_dragon", ENLIGHTENED_PATH_ABILITY)


@granted_ability("the_enlightened_path_of_the_dragon", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_enlightened_path_of_the_dragon_granted_ability(
    game: GameState, card: L5RCard, context: tuple[str, ...]
) -> Ability | None:
    ring_id, taken_as = context
    if card.id != ring_id:
        return None
    printed = _the_enlightened_path_of_the_dragon_printed(game, card, ActionTiming[taken_as])
    if printed is None:
        return None
    copied = _the_enlightened_path_of_the_dragon_copied(printed)
    return replace(copied, limit_key=printed.key or "")


def _the_enlightened_path_of_the_dragon_copied[T: Ability | Interrupt[Effect]](printed: T) -> T:
    """``printed`` taken from play or the discard pile, ignoring bow costs, and shown without the
    cost it skips, which on a Ring is its bow alone."""
    return replace(
        printed,
        key=ENLIGHTENED_PATH_COPY,
        label=printed_line_without_cost,
        cost=ignoring_bow_costs(printed.cost),
        located_at=(CardLocation.BATTLEFIELD, CardLocation.DISCARD),
    )


@granted_interrupt("the_enlightened_path_of_the_dragon", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_enlightened_path_of_the_dragon_granted_interrupt(
    game: GameState, card: L5RCard, context: tuple[str, ...]
) -> Interrupt[Effect] | None:
    ring_id, taken_as = context
    if card.id != ring_id or taken_as != ActionTiming.INTERRUPT.name:
        return None
    printed = printed_interrupt(game, card)
    return None if printed is None else _the_enlightened_path_of_the_dragon_copied(printed)


def _the_enlightened_path_of_the_dragon_interrupt_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """Taken as an Interrupt, the one ability spends its use as a Battle or Open action too."""
    return [SpendOncePerTurn(source.id, once_tag(ENLIGHTENED_PATH_ABILITY))]


def _the_enlightened_path_of_the_dragon_interrupt_targets(
    game: GameState, source: L5RCard, effect: Effect
) -> tuple[str, ...]:
    """Your Rings whose Interrupt could be taken against ``effect``."""
    return tuple(
        ring.id
        for ring in _the_enlightened_path_of_the_dragon_rings(game, source)
        if (printed := printed_interrupt(game, ring)) is not None
        and answered_by(game, ring, _the_enlightened_path_of_the_dragon_copied(printed), (effect,))
    )


def _the_enlightened_path_of_the_dragon_interrupt(
    game: GameState, source: L5RCard, effect: Effect, target: L5RCard
) -> Interruption:
    follow_up = PlayInterrupt(target.id, ENLIGHTENED_PATH_COPY)
    effects = _the_enlightened_path_of_the_dragon_follow_up(
        game, source, target, ActionTiming.INTERRUPT, follow_up
    )
    return Interruption(effect, tuple(effects))


ENLIGHTENED_PATH_INTERRUPT = Interrupt(
    answers=Effect,
    interrupt=_the_enlightened_path_of_the_dragon_interrupt,
    targets=_the_enlightened_path_of_the_dragon_interrupt_targets,
    located_at=(CardLocation.BATTLEFIELD,),
    cost=_the_enlightened_path_of_the_dragon_interrupt_cost,
    tireless=True,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)

register_interrupt("the_enlightened_path_of_the_dragon", ENLIGHTENED_PATH_INTERRUPT)


# --- The Enlightened Path of the Dragon (back) ---

register_ability(
    "the_enlightened_path_of_the_dragon__back",
    replace(ENLIGHTENED_PATH_ABILITY, timings=(ActionTiming.BATTLE, ActionTiming.OPEN)),
)
granted_ability("the_enlightened_path_of_the_dragon__back", ruleset=ruleset.SHATTERED_EMPIRE.name)(
    _the_enlightened_path_of_the_dragon_granted_ability
)
register_interrupt("the_enlightened_path_of_the_dragon__back", ENLIGHTENED_PATH_INTERRUPT)
granted_interrupt(
    "the_enlightened_path_of_the_dragon__back", ruleset=ruleset.SHATTERED_EMPIRE.name
)(_the_enlightened_path_of_the_dragon_granted_interrupt)


# --- The Indomitable Fortress of the Crab ---


def _the_indomitable_fortress_of_the_crab_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    return list(opposed_units_in_battle(game, source.owner))


def _the_indomitable_fortress_of_the_crab_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Straighten your target opposed Personality. Straighten their attachments if your current
    army is outnumbered." """
    effects: list[Effect] = [Straighten(target.id)]
    attack = game.attack
    if attack is None or attack.current is None:
        return effects
    if outnumbered_at(game, attack.current, source.owner):
        attachments = attachments_of(game, target)
        effects.append(Simultaneously(tuple(Straighten(attached.id) for attached in attachments)))
    return effects


def _the_indomitable_fortress_of_the_crab_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    """ "If you bow your Fortification when announcing it": one of your unbowed Fortifications,
    chosen and bowed as the ability is announced."""
    fortifications = tuple(
        card.id
        for card in owned_holdings(game, source.owner, keywords.FORTIFICATION)
        if not card.bowed
    )
    if not fortifications:
        return [Unpayable(f"{source.owner.name} has no unbowed Fortification")]
    return [
        Choose(
            source.owner, fortifications, 1, 1, "the_indomitable_fortress_of_the_crab", source.id
        )
    ]


@choice_resolver(
    "the_indomitable_fortress_of_the_crab", prompt="Bow your Fortification for Tireless"
)
def _resolve_the_indomitable_fortress_of_the_crab(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Bow(chosen[0])]


def _the_indomitable_fortress_of_the_crab_battle_bowing_a_fortification_label(
    card: L5RCard, index: int
) -> str:
    return f"{printed_ability_line(card, index)} (bow your Fortification: Tireless)"


register_ability(
    "the_indomitable_fortress_of_the_crab",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_the_indomitable_fortress_of_the_crab_targets,
        targeting_message="your opposed Personality",
        effects=_the_indomitable_fortress_of_the_crab_effects,
        key="battle",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)

# One printed ability, offered twice: as printed, and with the Fortification bowed at announcement,
# which gives it Tireless. Both count as its one use this turn.
register_ability(
    "the_indomitable_fortress_of_the_crab",
    Ability(
        timings=(ActionTiming.BATTLE,),
        label=_the_indomitable_fortress_of_the_crab_battle_bowing_a_fortification_label,
        cost=_the_indomitable_fortress_of_the_crab_cost,
        targets=_the_indomitable_fortress_of_the_crab_targets,
        targeting_message="your opposed Personality",
        effects=_the_indomitable_fortress_of_the_crab_effects,
        tireless=True,
        key="battle_bowing_a_fortification",
        limit_key="battle",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Indomitable Fortress of the Crab (back) ---


@refill_face_up("the_indomitable_fortress_of_the_crab__back", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_indomitable_fortress_of_the_crab__back_refill_face_up(
    game: GameState, fortress: L5RCard, recruited: L5RCard
) -> bool:
    """ "The first time each turn you Recruit a Fortification, refill its Province face-up." The
    refill is read once the Fortification has entered play, so its own arrival is set aside."""
    if not _the_indomitable_fortress_of_the_crab__back_yours(game, fortress, recruited):
        return False
    return not any(
        isinstance(event, EnteredPlay)
        and event.recruited
        and event.card_id != recruited.id
        and _the_indomitable_fortress_of_the_crab__back_yours(
            game, fortress, game.table.cards_by_id[event.card_id]
        )
        for event in game.turn_events
    )


def _the_indomitable_fortress_of_the_crab__back_yours(
    game: GameState, fortress: L5RCard, card: L5RCard
) -> bool:
    """Whether ``card`` is a Fortification the Fortress's controller controls."""
    yours = controller_of(game.table, fortress)
    return controller_of(game.table, card) is yours and has_keyword(
        game, card, keywords.FORTIFICATION
    )


register_ability(
    "the_indomitable_fortress_of_the_crab__back",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_the_indomitable_fortress_of_the_crab_targets,
        targeting_message="your opposed Personality",
        effects=_the_indomitable_fortress_of_the_crab_effects,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Ivory Courtroom ---


def _the_ivory_courtroom_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Itself, once the action just resolved was the one that Recruited this Holding. The
    Personality to rehonor is optional targeting, chosen as the ability resolves."""
    return [source.id] if action_recruited(node.answers, source.id) else []


def _the_ivory_courtroom_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    seat = source.owner
    dishonorable = tuple(card.id for card in owned_personalities(game, seat) if card.dishonorable)
    effects: list[Effect] = [TakeFavor(seat)]
    if dishonorable:
        effects.append(Choose(seat, dishonorable, 0, 1, "the_ivory_courtroom", source.id))
    return effects


@choice_resolver("the_ivory_courtroom", prompt="You may rehonor your target Personality")
def _resolve_the_ivory_courtroom(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Rehonor(chosen[0])] if chosen else []


THE_IVORY_COURTROOM_RECRUIT = "recruit_it"
THE_IVORY_COURTROOM_FAVOR = "take_the_favor"

# "Political Open, :gstar:: If this Holding is in your Province, Recruit it." The Gold it pays is
# the Holding's Gold Cost (CR, Gold). Its bow for 2 Gold is printed gold production and needs no
# handler.
register_ability(
    "the_ivory_courtroom",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=recruit_gold,
        targets=recruitable,
        effects=recruit_from_its_province,
        hits_every_target=True,
        located_at=(CardLocation.PROVINCE,),
        key=THE_IVORY_COURTROOM_RECRUIT,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)
register_ability(
    "the_ivory_courtroom",
    Ability(
        printed_index=1,
        timings=(ActionTiming.RESPONSE,),
        cost=no_cost,
        targets=_the_ivory_courtroom_targets,
        effects=_the_ivory_courtroom_effects,
        hits_every_target=True,
        tireless=True,
        key=THE_IVORY_COURTROOM_FAVOR,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Palatial Estate of the Crane ---


def _the_palatial_estate_of_the_crane_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Itself, once the action just resolved was its controller's and paid the Favor."""
    answered = node.answers
    if answered is None or answered.seat is not source.owner:
        return []
    return [source.id] if answered.performed(PayFavorCost) else []


def _the_palatial_estate_of_the_crane_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [TakeFavor(source.owner)]


register_ability(
    "the_palatial_estate_of_the_crane",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=no_cost,
        targets=_the_palatial_estate_of_the_crane_targets,
        effects=_the_palatial_estate_of_the_crane_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Sacred Ground of the Phoenix ---


def _the_sacred_ground_of_the_phoenix_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        GrantSeatAbility(source.id, source.owner, (form, source.id), Duration.UNTIL_END_OF_TURN)
        for form in (KHARMIC_DRAW, KHARMIC_REFILL)
    ]


# Cached: the factory runs on every read of every card the seat owns, for two forms at two prices.
@cache
def _the_sacred_ground_of_the_phoenix_licensed(context: tuple[str, ...], *, free: bool) -> Ability:
    """The rulebook Kharmic ability of the form ``context`` names, as the Stronghold licenses it:
    under the rulebook ability's own key, so it stands in for it on a Kharmic card and is the only
    one on any other, and costing nothing when ``free``. The label rewords the datasheet's clause
    for the card it sits on."""
    form, _ = context
    rulebook = kharmic_ability(form)
    outcome = "draw a card" if form == KHARMIC_DRAW else "refill its Province face-up"
    designator = "Open" if free else f"Open, :g{KHARMIC_COST}:"
    return replace(
        rulebook,
        label=f"{designator}: Discard this card to {outcome}",
        cost=no_cost if free else rulebook.cost,
    )


def _the_sacred_ground_of_the_phoenix_action_resolved(ctx: TriggerContext) -> list[Effect]:
    """Revoke the license once the seat has used the rulebook Kharmic ability: "the next time (this
    turn)". After the action, so every trigger and the Response Step read the licensed ability as
    the action's own, and outside its effects, so nothing offers the revoke to an Interrupt."""
    licensed = any(
        isinstance(recorded, SeatAbilityGrant) and recorded.source_id == ctx.card.id
        for recorded in ctx.game.ongoing
    )
    if not licensed or ctx.event.seat is not ctx.card.owner or not is_kharmic_action(ctx):
        return []
    return [RevokeGrants(ctx.card.id)]


on(ActionResolved, "the_sacred_ground_of_the_phoenix", ruleset=ruleset.SHATTERED_EMPIRE.name)(
    _the_sacred_ground_of_the_phoenix_action_resolved
)

register_ability(
    "the_sacred_ground_of_the_phoenix",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=itself,
        effects=_the_sacred_ground_of_the_phoenix_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


@granted_ability("the_sacred_ground_of_the_phoenix", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_sacred_ground_of_the_phoenix_granted_ability(
    game: GameState, card: L5RCard, context: tuple[str, ...]
) -> Ability:
    """The front's "or": free on a Kharmic card and the printed gold on any other, decided by the
    card the seat spends."""
    return _the_sacred_ground_of_the_phoenix_licensed(
        context, free=has_keyword(game, card, keywords.KHARMIC)
    )


# --- The Sacred Ground of the Phoenix (back) ---

on(ActionResolved, "the_sacred_ground_of_the_phoenix__back", ruleset=ruleset.SHATTERED_EMPIRE.name)(
    _the_sacred_ground_of_the_phoenix_action_resolved
)


register_ability(
    "the_sacred_ground_of_the_phoenix__back",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=itself,
        effects=_the_sacred_ground_of_the_phoenix_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


@granted_ability("the_sacred_ground_of_the_phoenix__back", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _the_sacred_ground_of_the_phoenix__back_granted_ability(
    game: GameState, card: L5RCard, context: tuple[str, ...]
) -> Ability:
    """The back's "and": free on any card."""
    return _the_sacred_ground_of_the_phoenix_licensed(context, free=True)


# --- Togashi Higaru, Clan Champion (Experienced 3) ---

HIGARU_STRAIGHTEN = "Straighten it"


def _togashi_higaru_clan_champion_experienced_3_look_size(game: GameState, higaru: L5RCard) -> int:
    """Your Rings plus 1, as his trait counts them."""
    return len(rings_in_play(game, higaru.owner, Asking.trait(higaru))) + 1


@on(
    TurnBoundary,
    "togashi_higaru_clan_champion_experienced_3",
    boundary=Boundary.END,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)
def _togashi_higaru_clan_champion_experienced_3_turn_boundary(
    ctx: TriggerContext,
) -> list[Effect]:
    """Before you draw a card at the end of your turn, you may look at a number of cards on the
    top of your Fate deck equal to your Rings plus 1. The turn's end is announced before its draw
    (CR, Drawing and Discarding Fate Cards)."""
    event = ctx.event
    seat = ctx.card.owner
    if not isinstance(event, TurnBoundary) or event.seat is not seat:
        return []
    count = _togashi_higaru_clan_champion_experienced_3_look_size(ctx.game, ctx.card)
    if not top_of_deck(ctx.game, DeckKey(seat, Side.FATE), count):
        return []
    question = f"Look at the top {count} cards of your Fate deck?"
    return [
        Ask(seat, question, "togashi_higaru_look", subjects=(ctx.card.id,), source_id=ctx.card.id)
    ]


@choice_resolver("togashi_higaru_look")
def _resolve_togashi_higaru_look(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return []
    higaru = game.table.cards_by_id[source_id]
    fate = DeckKey(seat, Side.FATE)
    count = _togashi_higaru_clan_champion_experienced_3_look_size(game, higaru)
    seen = top_of_deck(game, fate, count)
    return [
        LookAtTop(seat, fate, len(seen)),
        Choose(seat, seen, 0, len(seen), "togashi_higaru_bottom", source_id),
    ]


@choice_resolver(
    "togashi_higaru_bottom",
    prompt="Put any of them on the bottom of your deck",
    pick="Put on the bottom of your deck",
)
def _resolve_togashi_higaru_bottom(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Then put any of them at the bottom of the deck in any order: the order they were picked in,
    the last one picked at the very bottom. The rest stay on top as they were."""
    fate = DeckKey(seat, Side.FATE)
    return [*(MoveToDeck(card_id, fate, from_bottom=0) for card_id in chosen), EndLook()]


def _togashi_higaru_clan_champion_experienced_3_bonus(game: GameState, higaru: L5RCard) -> int:
    """+1F/+1C for each of your Rings with different element keywords."""
    rings = rings_in_play(game, higaru.owner, Asking.action(higaru))
    return different_elements([ring_elements(game, ring) for ring in rings])


def _togashi_higaru_clan_champion_experienced_3_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    return [card.id for card in game.table.battlefield.cards]


def _togashi_higaru_clan_champion_experienced_3_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Straighten a target card, or give it +1F/+1C for each of your Rings with different element
    keywords. With no such Ring the bonus is nothing, and a card with no Force or Chi of its own,
    a Ring or a Holding, has nothing to give it to, so the straightening is all there is."""
    bonus = _togashi_higaru_clan_champion_experienced_3_bonus(game, source)
    has_force_and_chi = target in personalities_in_play(game) or target in followers_in_play(game)
    if bonus == 0 or not has_force_and_chi:
        return [Straighten(target.id)]
    return [
        AskOption(
            source.owner,
            (HIGARU_STRAIGHTEN, f"Give it +{bonus}F/+{bonus}C"),
            f"Straighten {target.name}, or give it +{bonus}F/+{bonus}C?",
            "togashi_higaru_open",
            source.id,
            resolver_context=(target.id,),
        )
    ]


@choice_resolver("togashi_higaru_open")
def _resolve_togashi_higaru_open(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...],
) -> list[Effect]:
    (target_id,) = resolver_context
    if chosen[0] == HIGARU_STRAIGHTEN:
        return [Straighten(target_id)]
    higaru = game.table.cards_by_id[source_id]
    bonus = _togashi_higaru_clan_champion_experienced_3_bonus(game, higaru)
    bonuses = (
        GrantModifier(source_id, target_id, stat, bonus, Duration.UNTIL_END_OF_TURN)
        for stat in (Stat.FORCE, Stat.CHI)
    )
    return [Simultaneously(tuple(bonuses))]


register_ability(
    "togashi_higaru_clan_champion_experienced_3",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_togashi_higaru_clan_champion_experienced_3_targets,
        targeting_message="a card",
        effects=_togashi_higaru_clan_champion_experienced_3_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Togashi Hiyoku ---


@on(DuelResolved, "togashi_hiyoku", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _togashi_hiyoku_duel_resolved(ctx: TriggerContext) -> list[Effect]:
    """ "After Hiyoku wins a duel during battle, give him a +1F/+1C token."

    Any duel he wins, not only the one his own ability creates. Whether a battle is being fought is
    read off the attack rather than off the open round, because a duel's steps stand over a battle
    segment without being one. Both Personalities can win a duel, and Hiyoku is given his token on
    either reading.
    """
    event = ctx.event
    if not isinstance(event, DuelResolved):
        return []
    duel, attack = ctx.game.duel, ctx.game.attack
    if duel is None or attack is None or attack.current is None:
        return []
    if ctx.card.id not in (duel.challenger_duelist, duel.challenged_duelist):
        return []
    if ctx.card.owner not in event.winners:
        return []
    return [AdjustCounter(ctx.card.id, PLUS_1F_PLUS_1C, 1)]


def _togashi_hiyoku_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The enemy Personalities Hiyoku faces at the battle and may challenge."""
    return [
        card_id
        for card_id in opposing_units_in_battle(game, source.owner)
        if challenge_is_legal(game, source.id, card_id)
    ]


def _togashi_hiyoku_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Hiyoku challenges a target enemy Personality. The winner may take an additional action."

    The duel compares the arc's duel stat, since the card names none, and nothing happens to the
    loser. Who won is known only once the duel is decided, so the offer waits for the duel's end.
    """
    return [
        StartDuel(source.id, target.id, source.id),
        DelayedEffect(
            Evaluate("togashi_hiyoku_winner", source.id, source.owner), DUEL_CONSEQUENCES
        ),
    ]


@choice_resolver("togashi_hiyoku_winner")
def _resolve_togashi_hiyoku_winner(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Give whoever won, which may be the challenged seat, the additional action. The "may" is the
    seat's to exercise by taking the action or declining it. A tie neither won grants nothing."""
    duel = duel_decided_by(game, source_id)
    if duel is None:
        return []
    return [AdditionalAction(winner, source_id) for winner in duel.outcome.winners]


register_ability(
    "togashi_hiyoku",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_togashi_hiyoku_targets,
        targeting_message="an enemy Personality",
        effects=_togashi_hiyoku_effects,
        challenges_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Togashi Korimi ---

TOGASHI_KORIMI_DEFENDING_FORCE = 2


# The Shattered Empire printing, "Response, :bow:: After you Recruit Korimi, draw a card." Its
# Emperor printing made the draw an optional trait on entry, and its Ivory printing an Interrupt.
@card_stat_grant("togashi_korimi", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _togashi_korimi_stat_grant(
    game: GameState, source: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """Korimi has +2F while defending."""
    if stat is not Stat.FORCE or card is not source:
        return ()
    if not condition_holds(game, card, Condition.DEFENDING):
        return ()
    return (TOGASHI_KORIMI_DEFENDING_FORCE,)


def _togashi_korimi_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Herself, once the action just resolved was her controller's and Recruited her."""
    answered = node.answers
    if answered is None or answered.seat is not source.owner:
        return []
    if not action_recruited(answered, source.id):
        return []
    return [source.id]


def _togashi_korimi_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner)]


register_ability(
    "togashi_korimi",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        cost=bow_cost,
        targets=_togashi_korimi_targets,
        effects=_togashi_korimi_effects,
        hits_every_target=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Togashi Toyonobu, Soul of Togashi Binya ---


def _togashi_toyonobu_soul_of_togashi_binya_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    return [card.id for card in personalities_in_play(game)]


def _togashi_toyonobu_soul_of_togashi_binya_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Set the target's Force to Toyonobu's with the bonus or penalty that reaches it, measured from
    the target's Force before its minimum and maximum (CR, Setting Stats to Values). Equal Force
    needs none, and a +0 would not count as a bonus anyway."""
    change = effective_force(game, source) - unbounded_stat(game, target, Stat.FORCE)
    if change == 0:
        return []
    return [GrantModifier(source.id, target.id, Stat.FORCE, change, Duration.UNTIL_END_OF_TURN)]


register_ability(
    "togashi_toyonobu_soul_of_togashi_binya",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_togashi_toyonobu_soul_of_togashi_binya_targets,
        targeting_message="a Personality",
        effects=_togashi_toyonobu_soul_of_togashi_binya_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# Each prints the same entry. "Open: If you are an X Clan player, put this Edict into play."
# What they grant while in play has a handler only where a block below says so.


# --- Togashi's Library ---

register_recruit_restriction(
    "togashis_library", clan_player(ruleset.DRAGON), ruleset=ruleset.SHATTERED_EMPIRE.name
)


def _togashis_library_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [card.id for card in owned_personalities(game, source.owner) if not card.bowed]


def _togashis_library_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Show the top card of your Fate deck, and draw it if its Focus Value is less than the
    target's Chi. Otherwise it goes to the bottom of the deck. An empty deck shows nothing."""
    seat = source.owner
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, 1)
    if not seen:
        return []
    top = game.table.cards_by_id[seen[0]]
    if effective_stat(game, top, Stat.FOCUS) < effective_chi(game, target):
        return [Show(top.id), DrawCard(seat)]
    return [Show(top.id), MoveToDeck(top.id, fate, from_bottom=0)]


register_ability(
    "togashis_library",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_togashis_library_targets,
        targeting_message="your unbowed Personality",
        effects=_togashis_library_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Tosekiki ---

TOSEKIKI_HONOR_LOSS = 3
TOSEKIKI_RANGED = 4


@on(EnteredPlay, "tosekiki", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _tosekiki_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Follower enters play, lose 3 Honor."""
    if ctx.event.card_id != ctx.card.id:
        return []
    return [GainHonor(ctx.card.owner, -TOSEKIKI_HONOR_LOSS, source_id=ctx.card.id)]


def _tosekiki_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [RangedAttack(TOSEKIKI_RANGED, target.id, source.owner)]


register_ability(
    "tosekiki",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_tosekiki_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Touch of Death ---


def _touch_of_death_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Bowed Personalities whose Chi does not exceed the Shugenja carrying this Spell.

    "Equal or lower" names no referent. The comparison is against the caster. The caster is never
    among these, since he has to be unbowed to pay the cost that bows him.
    """
    caster = attached_to(game, source)
    if caster is None:
        return []
    ceiling = effective_chi(game, caster)
    return [
        card.id
        for card in personalities_in_play(game)
        if card.bowed and effective_chi(game, card) <= ceiling
    ]


def _touch_of_death_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Destroy(target.id, source.owner), Destroy(source.id, source.owner)]


register_ability(
    "touch_of_death",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_parent_cost,
        targets=_touch_of_death_targets,
        targeting_message="a bowed Personality with equal or lower Chi",
        effects=_touch_of_death_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Training Court ---


def _training_court_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The controller's token-less Sincerity cards still in a Province, once the action just
    resolved was the one that Recruited this Holding."""
    if not action_recruited(node.answers, source.id):
        return []
    return sincerity_seed_targets(game, source.owner)


def _training_court_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [AdjustCounter(target.id, SINCERITY, 1)]


register_ability(
    "training_court",
    Ability(
        # Tireless, so it asks nothing of the Holding it is on: a Response costs no bow, and this
        # one is taken in the Step that follows the Recruit which brought the Holding into play.
        timings=(ActionTiming.RESPONSE,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=no_cost,
        targets=_training_court_targets,
        targeting_message="a Sincerity card without tokens in your Province",
        effects=_training_court_effects,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)

register_invest(
    "training_court",
    InvestAbility(amounts=(1,), effect=one_wealth),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Uncertainty ---

# "a minimum Chi of 1" and "-2F/-2C", as the card prints them.
MINIMUM_CHI = 1
PENALTY = -2


def _uncertainty_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Every Personality in play: the card says "a target Personality" with no side."""
    return [card.id for card in personalities_in_play(game)]


def _uncertainty_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The minimum, then the penalty, in the order the card prints them.

    A minimum applies on top of the penalties rather than among them (CR, Calculating Stats), so the
    target reads 1 Chi however far the -2C takes him and the Chi Death Rule, which tests for zero,
    never reaches him.
    """
    return [
        GrantMinimum(source.id, target.id, Stat.CHI, MINIMUM_CHI, Duration.UNTIL_END_OF_TURN),
        GrantModifier(source.id, target.id, Stat.FORCE, PENALTY, Duration.UNTIL_END_OF_TURN),
        GrantModifier(source.id, target.id, Stat.CHI, PENALTY, Duration.UNTIL_END_OF_TURN),
    ]


register_ability(
    "uncertainty",
    Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        cost=no_cost,
        targets=_uncertainty_targets,
        targeting_message="a Personality",
        effects=_uncertainty_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Utaku Gorou, Stablemaster ---


def _utaku_gorou_stablemaster_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    cavalry = game.table.creatable_tokens[CAVALRY_FOLLOWER]
    riders = creation_targets(game, source.owner, cavalry, keyword=keywords.SAMURAI)
    return [rider.id for rider in riders]


def _utaku_gorou_stablemaster_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [CreateToken(CAVALRY_FOLLOWER, source.owner, source.id, attach_to=target.id)]


register_ability(
    "utaku_gorou_stablemaster",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_utaku_gorou_stablemaster_targets,
        targeting_message="your Samurai",
        effects=_utaku_gorou_stablemaster_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Way of the Akasha ---

register_entry(
    "way_of_the_akasha",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.AKASHA),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Way of the Crab (Experienced) ---

register_entry(
    "way_of_the_crab_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.CRAB),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)

WAY_OF_THE_CRAB_TAG = "way_of_the_crab_straighten"


@keyword_grant("way_of_the_crab_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_crab_experienced_keywords(
    game: GameState, edict: L5RCard, card: L5RCard
) -> tuple[str, ...]:
    """ "Your Personalities have Siege while opposed." Siege carries no rule of its own, and other
    cards read it."""
    yours = controller_of(game.table, edict)
    if controller_of(game.table, card) is not yours or not isinstance(
        card.printed, PersonalityPrint
    ):
        return ()
    return (keywords.SIEGE,) if card.id in opposed_units_in_battle(game, yours) else ()


@focus_effect("way_of_the_crab_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_crab_experienced_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, both Personalities use their Force as their duel stat."

    The CR names the duel stat per Personality rather than per duel, so each duelist is told to
    compare it (CR, Duel Stat).
    """
    duel = duel_in_progress(game)
    return [
        GrantDuelStat(card.id, duel.duelist_of(seat), Stat.FORCE, DUEL_CONSEQUENCES)
        for seat in (duel.challenger, duel.challenged)
    ]


@on(Bowed, "way_of_the_crab_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_crab_experienced_bowed(ctx: TriggerContext) -> list[Effect]:
    """After your Fortification bows, once per turn, straighten it. Negate its bowing (this
    turn)."""
    table = ctx.game.table
    bowed = table.cards_by_id[ctx.event.card_id]
    if controller_of(table, bowed) is not controller_of(table, ctx.card) or not has_keyword(
        ctx.game, bowed, keywords.FORTIFICATION
    ):
        return []
    if used_this_turn(ctx.game, ctx.card, WAY_OF_THE_CRAB_TAG):
        return []
    negation = Negation(ctx.card.id, END_OF_TURN, effect_kind=Bow, subject_id=bowed.id)
    return [
        SpendOncePerTurn(ctx.card.id, WAY_OF_THE_CRAB_TAG),
        Straighten(bowed.id),
        GrantNegation(negation),
    ]


# --- Way of the Crane (Experienced) ---

WAY_OF_THE_CRANE_HONOR = 1
WAY_OF_THE_CRANE_STRENGTH = 1


@focus_effect("way_of_the_crane_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_crane_experienced_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, after this duel ends, if you won it, gain 1 Honor and give your
    provinces +1PS." """
    evaluation = Evaluate("way_of_the_crane_experienced_won", card.id, card.owner)
    return [DelayedEffect(evaluation, DUEL_CONSEQUENCES)]


@choice_resolver("way_of_the_crane_experienced_won")
def _resolve_way_of_the_crane_experienced_won(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Nothing for a duel the seat did not win, which includes one both Personalities lost. The
    Province bonus has no printed duration, so it runs to the end of the turn (CR, Ongoing)."""
    outcome = decided_outcome(game)
    if outcome is None or seat not in outcome.winners:
        return []
    return [
        GainHonor(seat, WAY_OF_THE_CRANE_HONOR, source_id=source_id),
        *(
            GrantModifier(
                source_id,
                province,
                Stat.PROVINCE_STRENGTH,
                WAY_OF_THE_CRANE_STRENGTH,
                Duration.UNTIL_END_OF_TURN,
            )
            for province, _ in province_zones(game, seat)
        ),
    ]


register_entry(
    "way_of_the_crane_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.CRANE),
    key="enter",
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


@lobby_bonus_grant("way_of_the_crane_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_crane_experienced_lobby_bonus(game: GameState, card: L5RCard) -> int:
    """ "You have a +1 Lobby bonus for each of your Provinces." """
    return sum(1 for _ in province_zones(game, card.owner))


def _way_of_the_crane_experienced_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Itself, once the action just resolved was its controller's and discarded the Favor.

    Whose Favor it was does not matter: the text names the action, so an action of yours that makes
    the holder discard it counts, and a discard of your own Favor that was not your action does
    not.
    """
    answered = node.answers
    if answered is None or answered.seat is not source.owner:
        return []
    return [source.id] if answered.did(FavorDiscarded) else []


def _way_of_the_crane_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The seat picks the discard from its hand after the draw, so the drawn card is among the
    choices."""
    seat = source.owner
    return [DrawCard(seat), DiscardFromHand(seat, 1, Trait(source.id), seat)]


# Once per turn under the ruleset's rationing of abilities, which the printed "once per turn"
# restates.
register_ability(
    "way_of_the_crane_experienced",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        label="After your action discards :favor:, once per turn you may draw, then discard a card.",
        cost=no_cost,
        targets=_way_of_the_crane_experienced_targets,
        effects=_way_of_the_crane_experienced_effects,
        hits_every_target=True,
        tireless=True,
        trait=True,
        key="draw_and_discard",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Way of the Dragon (Experienced) ---

register_entry(
    "way_of_the_dragon_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.DRAGON),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)

# "This Strategy counts as a Ring for actions."
register_counts_as(
    "way_of_the_dragon_experienced",
    CountsAs(RingPrint, frozenset({AskedBy.ACTION}), anywhere),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)

WAY_OF_THE_DRAGON_DISCARDS = (ZoneRole.FATE_DISCARD, ZoneRole.DYNASTY_DISCARD)


@lobby_bonus_grant("way_of_the_dragon_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_dragon_experienced_lobby_bonus(game: GameState, card: L5RCard) -> int:
    """ "You have a +1 Lobby bonus for each Ring in play or in a discard pile." The bonus is a
    trait, so a card counting as a Ring only for actions, this one included, is not counted."""
    asking = Asking.trait(card)
    discarded = (
        held
        for seat in game.table.seats
        for role in WAY_OF_THE_DRAGON_DISCARDS
        for held in game.table.zones[ZoneKey(seat, role)].cards
    )
    return sum(
        counts_as(game, held, RingPrint, asking)
        for held in (*game.table.battlefield.cards, *discarded)
    )


@on(
    TurnBoundary,
    "way_of_the_dragon_experienced",
    boundary=Boundary.BEGINNING,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)
def _way_of_the_dragon_experienced_turn_boundary(ctx: TriggerContext) -> list[Effect]:
    """After your turn begins, look at the top card of your Fate deck. You may put it on the bottom
    of the deck."""
    seat = ctx.card.owner
    if seat is not ctx.event.seat:
        return []
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(ctx.game, fate, 1)
    if not seen:
        return []
    return [
        LookAtTop(seat, fate, 1),
        Choose(seat, seen, 0, 1, "way_of_the_dragon_experienced_bottom", ctx.card.id),
    ]


@choice_resolver(
    "way_of_the_dragon_experienced_bottom",
    prompt="You may put it on the bottom of the deck",
    pick="Put on the bottom of your deck",
)
def _resolve_way_of_the_dragon_experienced_bottom(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    fate = DeckKey(seat, Side.FATE)
    return [*(MoveToDeck(card_id, fate, from_bottom=0) for card_id in chosen), EndLook()]


# --- Way of the Lion (Experienced) ---

register_entry(
    "way_of_the_lion_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.LION),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Way of the Mantis (Experienced) ---

register_entry(
    "way_of_the_mantis_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.MANTIS),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Way of the Phoenix (Experienced) ---

register_entry(
    "way_of_the_phoenix_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.PHOENIX),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Way of the Scorpion (Experienced) ---

register_entry(
    "way_of_the_scorpion_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.SCORPION),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


@focus_effect("way_of_the_scorpion_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_scorpion_experienced_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "As a Focus Effect, after this duel ends, if you were not the challenger, dishonor the
    winner." """
    evaluation = Evaluate("way_of_the_scorpion_experienced_winner", card.id, card.owner)
    return [DelayedEffect(evaluation, DUEL_CONSEQUENCES)]


@choice_resolver("way_of_the_scorpion_experienced_winner")
def _resolve_way_of_the_scorpion_experienced_winner(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The challenger is the seat whose card created the duel, so a card focused by that seat does
    nothing. A duel both Personalities lost has no winner to dishonor."""
    duel = decided_duel(game)
    outcome = decided_outcome(game)
    if duel is None or outcome is None or duel.challenger is seat:
        return []
    return [Dishonor(duel.duelist_of(winner), seat) for winner in outcome.winners]


# --- Way of the Spider (Experienced) ---

WAY_OF_THE_SPIDER_DISCIPLINE = 2

register_attacks_past_followers(
    "way_of_the_spider_experienced", frozenset({Fear}), ruleset=ruleset.SHATTERED_EMPIRE.name
)


@discipline_grant("way_of_the_spider_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _way_of_the_spider_experienced_discipline_grant(
    game: GameState, source: L5RCard, card: L5RCard
) -> int | None:
    """ "Dark Virtues in your discard pile have Discipline :g2:." """
    if not in_discard_pile(game, card) or not has_keyword(game, card, keywords.DARK_VIRTUE):
        return None
    return WAY_OF_THE_SPIDER_DISCIPLINE


register_entry(
    "way_of_the_spider_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.SPIDER),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Way of the Unicorn (Experienced) ---

register_entry(
    "way_of_the_unicorn_experienced",
    clears=keywords.EDICT,
    condition=plays_clan(ruleset.UNICORN),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Weapon Artist ---

FINE_SWORD = "quality_steel"


def _weapon_artist_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The Personalities with room for the sword. It is a One-Handed Weapon, so a Personality
    already carrying a Weapon has nowhere to put it."""
    sword = game.table.creatable_tokens[FINE_SWORD]
    return [target.id for target in creation_targets(game, source.owner, sword)]


def _weapon_artist_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [CreateToken(FINE_SWORD, source.owner, source.id, attach_to=target.id)]


register_ability(
    "weapon_artist",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_weapon_artist_targets,
        targeting_message="your Personality",
        effects=_weapon_artist_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Well Prepared ---


def _well_prepared_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """ "If you control a Terrain, target a card in a unit": any card in one, at any battlefield."""
    attack = game.attack
    if attack is None:
        return []
    controls_one = any(
        controls_terrain_at(game, source.owner, battlefield=index)
        for index in range(len(attack.battlefields))
    )
    if not controls_one:
        return []
    return [card.id for card in game.table.battlefield.cards if in_a_unit(game, card)]


def _well_prepared_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Bow or straighten the target." Only one of the two can change it, since a bowed card
    cannot bow and a standing one cannot straighten."""
    return [Straighten(target.id) if target.bowed else Bow(target.id)]


register_ability(
    "well_prepared",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_well_prepared_targets,
        targeting_message="a card in a unit",
        effects=_well_prepared_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Wisdom Gained ---


def _wisdom_gained_findable_rings(
    game: GameState, event_id: str, seat: PlayerId
) -> tuple[str, ...]:
    """The Rings the search reaches for ``seat``, as the Event's action counts them."""
    asking = Asking.action(game.table.cards_by_id[event_id])
    return tuple(ring.id for ring in rings_to_search(game, seat, asking))


def _wisdom_gained_search_order(game: GameState, controller: PlayerId) -> tuple[PlayerId, ...]:
    """Every seat in the order the card asks them, its controller first."""
    return (controller, *(seat for seat in game.table.seats if seat is not controller))


def _wisdom_gained_ask_to_search(
    game: GameState, event_id: str, seats: tuple[PlayerId, ...]
) -> list[Effect]:
    """Put the offer to the first of ``seats`` holding a Ring. A seat with none is passed over
    rather than asked a question it cannot answer, and each answer asks the seat behind it. So
    the offer moves along one player at a time in the order the card names."""
    for seat in seats:
        if _wisdom_gained_findable_rings(game, event_id, seat):
            question = "Search your discard pile and Fate deck for a Ring?"
            return [
                Ask(
                    seat,
                    question,
                    "wisdom_gained_search",
                    subjects=(event_id,),
                    source_id=event_id,
                )
            ]
    return []


def _wisdom_gained_seats_behind(
    game: GameState, event_id: str, seat: PlayerId
) -> tuple[PlayerId, ...]:
    """The seats still to be offered the search after ``seat`` has answered."""
    order = _wisdom_gained_search_order(game, game.table.cards_by_id[event_id].owner)
    return order[order.index(seat) + 1 :]


@choice_resolver("wisdom_gained_search")
def _resolve_wisdom_gained_search(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Open the search for a seat that accepted, or pass the offer on. The offer comes before the
    search rather than after it because searching is what costs the shuffle. A seat that would
    rather keep the order of its deck has to be able to decline without looking."""
    if not chosen:
        return _wisdom_gained_ask_to_search(
            game, source_id, _wisdom_gained_seats_behind(game, source_id, seat)
        )
    rings = _wisdom_gained_findable_rings(game, source_id, seat)
    return [Choose(seat, rings, 1, 1, "wisdom_gained_ring", source_id)]


@choice_resolver("wisdom_gained_ring", prompt="Take a Ring into your hand")
def _resolve_wisdom_gained_ring(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Take the Ring, shuffle the deck the search read, then offer it to the seats behind."""
    return [
        Show(chosen[0]),
        MoveToHand(chosen[0], seat),
        ShuffleDeck(DeckKey(seat, Side.FATE)),
        *_wisdom_gained_ask_to_search(
            game, source_id, _wisdom_gained_seats_behind(game, source_id, seat)
        ),
    ]


def _wisdom_gained_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    """The Event itself. Every seat searches, so the ability names no card to act on."""
    return [card.id]


def _wisdom_gained_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Spend the Event, then let each seat search in turn, starting with its controller."""
    seat = source.owner
    order = _wisdom_gained_search_order(game, seat)
    return [
        Discard(source.id, seat),
        *_wisdom_gained_ask_to_search(game, source.id, order),
    ]


register_ability(
    "wisdom_gained",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_wisdom_gained_targets,
        effects=_wisdom_gained_effects,
        hits_every_target=True,
        located_at=(CardLocation.PROVINCE,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Yamigatai (Experienced) ---

YAMIGATAI_EQUIP_DISCOUNT = 1
YAMIGATAI_COMBAT_FORCE = 2


@attach_restriction("yamigatai_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _yamigatai_experienced_attach_restriction(
    game: GameState, personality: L5RCard, card: L5RCard
) -> bool:
    """ "Will not attach to a Shadowlands Personality." """
    return not has_keyword(game, personality, keywords.SHADOWLANDS)


@equip_discount("yamigatai_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _yamigatai_experienced_equip_discount(
    game: GameState, personality: L5RCard, card: L5RCard
) -> int:
    """ "Equips to a Crab Clan Personality for 1 less." """
    return YAMIGATAI_EQUIP_DISCOUNT if ruleset.CRAB in card_alignments(game, personality) else 0


@on(ProvinceDestroying, "yamigatai_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _yamigatai_experienced_province_destroying(ctx: TriggerContext) -> list[Effect]:
    """ "Before this Personality's army destroys a Province, put the Ring of Earth into play from
    your hand." The army destroys a Province at its battle's resolution."""
    event = ctx.event
    bearer = attached_to(ctx.game, ctx.card)
    if (
        not isinstance(event, ProvinceDestroying)
        or bearer is None
        or event.seat is not bearer.owner
    ):
        return []
    attack = ctx.game.attack
    if (
        attack is None
        or attack.current is None
        or attack.battle_segment is not BattleSegment.RESOLUTION
    ):
        return []
    at_battle = location_of(ctx.game.table, bearer).battlefield == attack.current
    if not at_battle or attack.current_province != event.province:
        return []
    hand = cards_in_hand(ctx.game, bearer.owner)
    ring = next((card for card in hand if card.printed_id == "ring_of_earth"), None)
    return [] if ring is None else [PutIntoPlay(ring.id)]


@card_stat_grant("yamigatai_experienced", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _yamigatai_experienced_stat_grant(
    game: GameState, yamigatai: L5RCard, card: L5RCard, stat: Stat
) -> tuple[int, ...]:
    """ "This Personality has +2F during the Combat Segment (not battle resolution)." """
    if stat is not Stat.FORCE or card is not attached_to(game, yamigatai):
        return ()
    attack = game.attack
    in_combat = attack is not None and attack.battle_segment is BattleSegment.COMBAT
    return (YAMIGATAI_COMBAT_FORCE if in_combat else 0,)
