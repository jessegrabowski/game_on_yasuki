from yasuki_core.engine.rules.abilities.model import itself
from yasuki_core.engine.rules.board.queries import top_of_deck
from yasuki_core.engine.rules.effects import EndLook, LookAtTop, MoveToHand, Show
from yasuki_core.engine.table import DeckKey
from yasuki_core.game_pieces.constants import Side
from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.board.seats import cards_in_play, cards_named
from yasuki_core.engine.rules.abilities.activation import action_targets
from yasuki_core.engine.rules.abilities.costs import (
    bow_cost,
    declare_amount,
    declared_amount,
    no_cost,
)
from yasuki_core.engine.rules.abilities.idioms import (
    declarable_gold,
    plus_one_gp_this_turn,
    register_event_entry,
)
from yasuki_core.engine.rules.abilities.model import (
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    TargetGroup,
)
from yasuki_core.engine.rules.abilities.registry import register_ability, register_interrupt
from yasuki_core.engine.rules.board.queries import (
    owned_carrying,
    ATTACK_TARGET,
    attack_targeting,
    attack_targets,
    has_keyword,
    owned_holdings,
    owned_personalities,
    opposed_units_in_battle,
    personalities_in_play,
    rings_in_play,
)
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords, keyword_grant
from yasuki_core.engine.rules.stats.card_values import (
    effective_chi,
    effective_force,
    effective_personal_honor,
)
from yasuki_core.engine.rules.stats.checked import checked_stat
from yasuki_core.engine.rules.stats.stat_grants import province_stat_grant
from yasuki_core.engine.rules.gold.cost import effective_gold_cost, unit_gold_cost
from yasuki_core.engine.rules.gold.discounts import Purchase, action_discount
from yasuki_core.engine.rules.gold.production import effective_gold_production, gold_handler
from yasuki_core.engine.rules.gold.producers import reachable_gold
from yasuki_core.engine.rules.interrupts import held_action_targets
from yasuki_core.engine.rules.action_record import action_keywords, action_round
from yasuki_core.engine.rules.rulebook.recruit import (
    recruit_card,
    register_honor_requirement_waiver,
)
from yasuki_core.engine.rules.legality import location_permits, permitted_timings_in, recruit_cost
from yasuki_core.engine.rules.rulebook.equip import (
    attach_restriction,
    equip_discount_onto,
    is_spell,
    may_attach,
)
from yasuki_core.engine.rules.rulebook.joining import may_join
from yasuki_core.engine.rules.units.composition import is_follower
from yasuki_core.engine.rules.units.membership import attached_to, attachments_of, unit_of
from yasuki_core.engine.table import Location, ZoneKey, ZoneRole, controller_of
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    AdjustPending,
    Ask,
    AskOption,
    AttachCard,
    Bow,
    Choose,
    CreateToken,
    DelayedEffect,
    Destroy,
    Effect,
    Evaluate,
    Fear,
    GainHonor,
    GrantKeyword,
    GrantModifier,
    MeleeAttack,
    Move,
    PayGold,
    RangedAttack,
    TakeControl,
    To,
    no_honor_lost,
    register_honor_loss_reduction,
    Simultaneously,
    Straighten,
)
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    CardDiscarded,
    Destroyed,
    EnteredPlay,
)
from yasuki_core.engine.rules.vocabulary.actions import (
    ActionTiming,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    PickedTargets,
    PickLimit,
    TotalAtMost,
)
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.rulebook.kharmic import is_kharmic_action
from yasuki_core.engine.rules.board.counts_as import Asking
from yasuki_core.engine.rules.duel.focus_effects import focus_effect
from yasuki_core.engine.rules.duel.procedure import decided_duel, decided_outcome
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.turn.structure import DUEL_CONSEQUENCES, END_OF_TURN
from yasuki_core.game_pieces.counters import FIRE
from yasuki_core.engine.rules.triggers import (
    TriggerContext,
    answered_action,
    choice_resolver,
    on,
    raised_by,
)
from yasuki_core.engine.rules.board.queries import province_holdings
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType
from yasuki_core.game_pieces.prints import AttachmentPrint, PersonalityPrint
from yasuki_core.game_pieces.counters import SINCERITY, WEALTH


# --- A Terrible Glory ---

TERRIBLE_GLORY_FORCE = 3
TERRIBLE_GLORY_FEAR = 3


def _a_terrible_glory_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your opposed Samurai at the battle being fought."""
    return [
        card_id
        for card_id in opposed_units_in_battle(game, source.owner)
        if has_keyword(game, game.table.cards_by_id[card_id], keywords.SAMURAI)
    ]


def _a_terrible_glory_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The +3F runs to the end of the turn, as a change with no printed duration does (CR,
    Ongoing)."""
    return [
        GrantModifier(
            source.id, target.id, Stat.FORCE, TERRIBLE_GLORY_FORCE, Duration.UNTIL_END_OF_TURN
        ),
        Evaluate("a_terrible_glory_shadowlands", source.id, source.owner, (target.id,)),
    ]


@choice_resolver("a_terrible_glory_shadowlands")
def _resolve_a_terrible_glory_shadowlands(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "If they are Shadowlands, Fear 3", read as the Fear would resolve. The Fear targets among
    what stands at the battle then, as any Fear does, and is not raised when nothing there can be
    targeted."""
    if not has_keyword(game, game.table.cards_by_id[chosen[0]], keywords.SHADOWLANDS):
        return []
    feared = attack_targets(game, game.table.cards_by_id[source_id], Fear)
    if not feared:
        return []
    return [Choose(seat, tuple(feared), 1, 1, "a_terrible_glory_fear", source_id)]


@choice_resolver("a_terrible_glory_fear", prompt="Fear 3: choose its target")
def _resolve_a_terrible_glory_fear(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Fear(TERRIBLE_GLORY_FEAR, chosen[0], seat)]


register_ability(
    "a_terrible_glory",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_a_terrible_glory_targets,
        targeting_message="your opposed Samurai",
        effects=_a_terrible_glory_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Blood of Fu Leng ---

# "give a target Personality -1C", as the card prints it.
BLOOD_OF_FU_LENG_PENALTY = -1


@on(CardDiscarded, "blood_of_fu_leng", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _blood_of_fu_leng_card_discarded(ctx: TriggerContext) -> list[Effect]:
    """Put the Chi penalty to a target Personality once a Kharmic action has discarded the card.

    A Kharmic action is the only discard it reacts to, so reaching the pile any other way (pitched
    to hand size, or discarded by another card while a Kharmic action resolves) does nothing.
    """
    if ctx.event.card_id != ctx.card.id:
        return []
    discarding = raised_by(ctx)
    if discarding is None or not discarding.provenance.interruptible or not is_kharmic_action(ctx):
        return []
    targets = tuple(card.id for card in personalities_in_play(ctx.game))
    if not targets:
        return []
    return [Choose(ctx.card.owner, targets, 1, 1, "blood_of_fu_leng", ctx.card.id)]


@choice_resolver("blood_of_fu_leng", prompt="Choose a Personality to give -1C")
def _resolve_blood_of_fu_leng(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [
        GrantModifier(
            source_id, chosen[0], Stat.CHI, BLOOD_OF_FU_LENG_PENALTY, Duration.UNTIL_END_OF_TURN
        )
    ]


BLOOD_OF_FU_LENG_HONOR_LOSS = -3


def _blood_of_fu_leng_lower(
    game: GameState, source: L5RCard, performer: L5RCard
) -> tuple[str, ...]:
    """The enemy Personalities with lower Chi than ``performer``, both as the Kiho checks it, that
    the action may target."""
    kiho = Asking.action(source, frozenset({keywords.KIHO}))
    bar = checked_stat(game, performer, Stat.CHI, kiho)
    return tuple(
        card.id
        for card in personalities_in_play(game)
        if card.owner is not source.owner
        and location_permits(game, card)
        and checked_stat(game, card, Stat.CHI, kiho) < bar
    )


def _blood_of_fu_leng_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Monks and Shugenja, Followers among them, with an enemy Personality of lower Chi
    to target."""
    return [
        card.id
        for card in owned_carrying(game, source.owner, keywords.MONK, keywords.SHUGENJA)
        if not card.bowed and _blood_of_fu_leng_lower(game, source, card)
    ]


def _blood_of_fu_leng_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow the performer, then target an enemy Personality with lower Chi."""
    enemies = _blood_of_fu_leng_lower(game, source, target)
    return [
        Bow(target.id),
        Choose(
            source.owner,
            enemies,
            1,
            1,
            "blood_of_fu_leng_enemy",
            source.id,
            resolver_context=(target.id,),
        ),
    ]


@choice_resolver("blood_of_fu_leng_enemy", prompt="Target an enemy Personality with lower Chi")
def _resolve_blood_of_fu_leng_enemy(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    enemy = game.table.cards_by_id[chosen[0]]
    unit = tuple(card.id for card in unit_of(game, enemy))
    return [
        Choose(
            seat, unit, 1, 1, "blood_of_fu_leng_bow", source_id, resolver_context=resolver_context
        )
    ]


@choice_resolver("blood_of_fu_leng_bow", prompt="Bow a card in their unit")
def _resolve_blood_of_fu_leng_bow(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """Bow the card. If your Personality is Shadowlands, straighten them. Lose 3 Honor."""
    (performer_id,) = resolver_context
    performer = game.table.cards_by_id.get(performer_id)
    straightened = (
        performer is not None
        and isinstance(performer.printed, PersonalityPrint)
        and has_keyword(game, performer, keywords.SHADOWLANDS)
    )
    return [
        Bow(chosen[0]),
        *([Straighten(performer_id)] if straightened else []),
        GainHonor(seat, BLOOD_OF_FU_LENG_HONOR_LOSS, source_id=source_id),
    ]


register_ability(
    "blood_of_fu_leng",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.KIHO}),
        cost=no_cost,
        targets=_blood_of_fu_leng_targets,
        targeting_message="your unbowed Monk or Shugenja",
        effects=_blood_of_fu_leng_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Chuda Kuri ---


KURI_MELEE = 3
KURI_BOW = "Bow them"
KURI_HOME = "Move them home"
KURI_BURN = f"Melee {KURI_MELEE} targeting them"


def _chuda_kuri_response_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Kuri himself, and only when the action being answered is the one that destroyed him. He
    answers from the discard pile, which is where that action put him."""
    answered = node.answers
    if answered is None:
        return []
    destroyed = any(event.card_id == source.id for event in answered.did(Destroyed))
    return [source.id] if destroyed else []


def _chuda_kuri_response_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Taint as many Personalities as Kuri had Chi when he left play. Fewer Personalities on the
    board than that taints all of them."""
    departure = game.last_known.get(source.id)
    if departure is None:
        return []
    candidates = tuple(card.id for card in personalities_in_play(game))
    count = min(departure.chi, len(candidates))
    if count == 0:
        return []
    return [Choose(source.owner, candidates, count, count, "chuda_kuri_taint", source.id)]


@choice_resolver("chuda_kuri_taint", prompt="Choose the Personalities Kuri taints")
def _resolve_chuda_kuri_taint(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """One phrase gives them all Shadowlands, so they take it at once. The card prints no duration,
    so the grant lasts until the end of the turn (CR, Duration of Effects)."""
    return [
        Simultaneously(
            tuple(
                GrantKeyword(source_id, card_id, keywords.SHADOWLANDS, Duration.UNTIL_END_OF_TURN)
                for card_id in chosen
            )
        )
    ]


def _chuda_kuri_battle_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [card.id for card in personalities_in_play(game)]


def _chuda_kuri_battle_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Destroy Kuri, then put the three things he can do to the target. Burning is on offer only
    while the target is Shadowlands, read as the choice is put. He is destroyed first, so the
    Response his death opens is offered for this same action."""
    offered = [KURI_BOW, KURI_HOME]
    if keywords.SHADOWLANDS in effective_keywords(game, target):
        offered.append(KURI_BURN)
    return [
        Destroy(source.id, source.owner),
        AskOption(
            seat=source.owner,
            options=tuple(offered),
            question=f"What does Kuri do to {target.name}?",
            resolver="chuda_kuri_battle",
            source_id=source.id,
            resolver_context=(target.id,),
        ),
    ]


@choice_resolver("chuda_kuri_battle")
def _resolve_chuda_kuri_battle(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """Whichever of the three the seat picked. Burning is offered only against a Shadowlands
    target, so reaching it means the target was one."""
    (target_id,) = resolver_context
    if chosen[0] == KURI_BOW:
        return [Bow(target_id)]
    if chosen[0] == KURI_HOME:
        target = game.table.cards_by_id[target_id]
        return [Move(target_id, Location.home(controller_of(game.table, target)))]
    return [MeleeAttack(KURI_MELEE, target_id, seat)]


register_ability(
    "chuda_kuri",
    Ability(
        timings=(ActionTiming.RESPONSE,),
        key="response",
        cost=no_cost,
        targets=_chuda_kuri_response_targets,
        effects=_chuda_kuri_response_effects,
        hits_every_target=True,
        located_at=(CardLocation.DISCARD,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)

register_ability(
    "chuda_kuri",
    Ability(
        timings=(ActionTiming.BATTLE,),
        printed_index=1,
        key="battle",
        cost=bow_cost,
        targets=_chuda_kuri_battle_targets,
        targeting_message="a Personality",
        effects=_chuda_kuri_battle_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Draw Strength from Your Oaths ---


def _draw_strength_from_your_oaths_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Your unbowed Personalities. The Honesty rider, Melee equal to their Force instead, has no
    model for Bushido Virtues to read and is not written."""
    return [card.id for card in owned_personalities(game, source.owner) if not card.bowed]


def _draw_strength_from_your_oaths_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow the target, then aim the Melee Attack at a card in the enemy army, if there is one. The
    Choose carries the bowed Personality, whose Chi the resolver reads."""
    bowed: list[Effect] = [Bow(target.id)]
    aimable = tuple(attack_targets(game, source, MeleeAttack))
    if not aimable:
        return bowed
    return [*bowed, Choose(source.owner, aimable, 1, 1, "draw_strength_from_your_oaths", target.id)]


@choice_resolver("draw_strength_from_your_oaths", prompt="Target the Melee Attack")
def _resolve_draw_strength_from_your_oaths(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Strength is the bowed Personality's Chi, plus one per Courtier and Shugenja you control when
    they are a Yojimbo."""
    bowed = game.table.cards_by_id[source_id]
    strength = effective_chi(game, bowed)
    if keywords.YOJIMBO in effective_keywords(game, bowed):
        strength += sum(
            has_keyword(game, card, keywords.COURTIER) or has_keyword(game, card, keywords.SHUGENJA)
            for card in owned_personalities(game, seat)
        )
    return [MeleeAttack(strength, chosen[0], seat)]


register_ability(
    "draw_strength_from_your_oaths",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_draw_strength_from_your_oaths_targets,
        targeting_message="your unbowed Personality",
        effects=_draw_strength_from_your_oaths_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Forgotten Mine ---

# "paying :g2: less if it is an Item"
FORGOTTEN_MINE_ITEM_DISCOUNT = 2


def _forgotten_mine_attachments(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "Your target attachment": one attached to one of your Personalities."""
    return [
        card.id
        for personality in owned_personalities(game, source.owner)
        for card in attachments_of(game, personality)
        if card.owner is source.owner
    ]


def _forgotten_mine_holder(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "From your target Personality": the one the attachment is attached to."""
    holder = attached_to(game, game.table.cards_by_id[picked[0][0]])
    return [] if holder is None else [holder.id]


def _forgotten_mine_receiver(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "To your other target Personality", which has to meet the restrictions on attaching it
    (CR, Transfer)."""
    attachment = game.table.cards_by_id[picked[0][0]]
    (holder_id,) = picked[1]
    return [
        personality.id
        for personality in owned_personalities(game, source.owner)
        if personality.id != holder_id and may_attach(game, personality, attachment)
    ]


def _forgotten_mine_transfer_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """A transferred card is not paid for (CR, Transfer)."""
    (attachment,), _, (receiver,) = groups
    return [AttachCard(attachment.id, receiver.id)]


register_ability(
    "forgotten_mine",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        target_groups=(
            TargetGroup(
                candidates=_forgotten_mine_attachments, targeting_message="your attachment"
            ),
            TargetGroup(
                candidates=_forgotten_mine_holder, targeting_message="the Personality it is on"
            ),
            TargetGroup(
                candidates=_forgotten_mine_receiver, targeting_message="your other Personality"
            ),
        ),
        effects_for_groups=_forgotten_mine_transfer_effects,
        key="transfer",
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


def _forgotten_mine_equip_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """The :X: is declared before the target, since the Equip checks the attachment's Gold Cost
    against it (CR, Equip). A discard pile with no attachment in it offers no amount (CR, Good
    Faith)."""
    if not _forgotten_mine_discarded(game, source):
        amounts: tuple[int, ...] = ()
    else:
        amounts = tuple(range(declarable_gold(game, source, "equip") + 1))
    return [declare_amount(game, source, amounts, "How much Gold do you spend on Forgotten Mine?")]


def _forgotten_mine_discarded(game: GameState, source: L5RCard) -> list[L5RCard]:
    pile = game.table.zones[ZoneKey(source.owner, ZoneRole.FATE_DISCARD)]
    return [card for card in pile.cards if isinstance(card.printed, AttachmentPrint)]


def _forgotten_mine_equipped(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """ "A target attachment from your discard pile" one of your Personalities could be Equipped
    with for the amount paid (CR, Equip)."""
    paid = declared_amount(node)
    return [
        card.id
        for card in _forgotten_mine_discarded(game, source)
        if may_join(game, source.owner, card)
        and any(
            _forgotten_mine_bears(game, bearer, card, paid)
            for bearer in owned_personalities(game, source.owner)
        )
    ]


def _forgotten_mine_bears(
    game: GameState, bearer: L5RCard, card: L5RCard, paid: int | None
) -> bool:
    """Whether ``bearer`` may be Equipped with ``card`` for ``paid``, the amount declared: its Gold
    Cost, 2 less for an Item and less the Equip discounts the two cards give, checked against the
    amount (CR, Equip)."""
    discount = FORGOTTEN_MINE_ITEM_DISCOUNT if card.attachment_type is AttachmentType.ITEM else 0
    discount += equip_discount_onto(game, bearer, card)
    price = max(0, effective_gold_cost(game, card) - discount)
    return price == paid and may_attach(game, bearer, card)


def _forgotten_mine_bearers(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    attachment = game.table.cards_by_id[picked[0][0]]
    paid = declared_amount(node)
    return [
        bearer.id
        for bearer in owned_personalities(game, source.owner)
        if _forgotten_mine_bears(game, bearer, attachment, paid)
    ]


def _forgotten_mine_equip_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """ "Destroy this Holding to Equip": the attachment comes only if the Holding is destroyed."""
    (attachment,), (bearer,) = groups
    return [To(Destroy(source.id, source.owner), (AttachCard(attachment.id, bearer.id),))]


register_ability(
    "forgotten_mine",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_forgotten_mine_equip_cost,
        target_groups=(
            TargetGroup(
                candidates=_forgotten_mine_equipped,
                targeting_message="an attachment in your discard pile",
            ),
            TargetGroup(candidates=_forgotten_mine_bearers, targeting_message="your Personality"),
        ),
        targets_after_cost=True,
        effects_for_groups=_forgotten_mine_equip_effects,
        tireless=True,
        key="equip",
        printed_index=1,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Harvested Land ---


def _harvested_land_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [Bow(source.id), Destroy(source.id, source.owner)]


def _harvested_land_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    return [farm.id for farm in owned_holdings(game, card.owner, keywords.FARM) if farm is not card]


register_ability(
    "harvested_land",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_harvested_land_cost,
        targets=_harvested_land_targets,
        effects=plus_one_gp_this_turn,
        hits_every_target=True,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Heart of Honor ---

HEART_OF_HONOR_HONORABLE = 3
HEART_OF_HONOR_FORCE_BONUS = 2
HEART_OF_HONOR_HONOR_GAIN = 1


def _heart_of_honor_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [card.id for card in owned_personalities(game, source.owner)]


def _heart_of_honor_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Straighten the target, and pay the honorable half only under the Battle designator.

    "If this was taken as a Battle action" is read off the Action Round the card was played in
    rather than off the action: the card prints Battle/Open, and a battle's Combat Segment is the
    only round that permits the Battle half (CR, Battle Sequence).
    """
    effects: list[Effect] = [Straighten(target.id)]
    if ActionTiming.BATTLE not in permitted_timings_in(game, action_round(game), source.owner):
        return effects
    if effective_personal_honor(game, target) < HEART_OF_HONOR_HONORABLE:
        return effects
    effects.append(
        GrantModifier(
            source.id,
            target.id,
            Stat.FORCE,
            HEART_OF_HONOR_FORCE_BONUS,
            Duration.UNTIL_END_OF_TURN,
        )
    )
    effects.append(GainHonor(source.owner, HEART_OF_HONOR_HONOR_GAIN))
    return effects


register_ability(
    "heart_of_honor",
    Ability(
        timings=(ActionTiming.BATTLE, ActionTiming.OPEN),
        keywords=frozenset({keywords.BUSHIDO_VIRTUE}),
        cost=no_cost,
        targets=_heart_of_honor_targets,
        targeting_message="your Personality",
        effects=_heart_of_honor_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Hida Zaiberu (Experienced) ---

ZAIBERU_EXPERIENCED_MOST_BOWED = 2


@attach_restriction(
    "hida_zaiberu_experienced", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name)
)
def _hida_zaiberu_experienced_attach_restriction(
    game: GameState, personality: L5RCard, card: L5RCard
) -> bool:
    """ "Will not attach Followers." """
    return not is_follower(card)


def _hida_zaiberu_experienced_bound(game: GameState, source: L5RCard) -> int:
    """ "with total Force less than Zaiberu's": the most the targets may total between them."""
    return effective_force(game, source) - 1


def _hida_zaiberu_experienced_targets(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> list[str]:
    """Every Personality in play. One whose own Force already breaks the total is dropped from the
    offer by the limit, Zaiberu himself among them."""
    return [card.id for card in personalities_in_play(game)]


def _hida_zaiberu_experienced_count(
    game: GameState,
    node: ActionNode,
    source: L5RCard,
    picked: PickedTargets,
    offered: tuple[str, ...],
) -> tuple[int, int]:
    return 1, ZAIBERU_EXPERIENCED_MOST_BOWED


def _hida_zaiberu_experienced_limits(
    game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
) -> tuple[PickLimit, ...]:
    weights = tuple((card.id, effective_force(game, card)) for card in personalities_in_play(game))
    return (TotalAtMost(weights, _hida_zaiberu_experienced_bound(game, source), unit="F"),)


def _hida_zaiberu_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, groups: tuple[tuple[L5RCard, ...], ...]
) -> list[Effect]:
    """One phrase bows them, so they bow at once, and Zaiberu straightens for a single target
    under half his Force."""
    targets = groups[0]
    effects: list[Effect] = [Simultaneously(tuple(Bow(card.id) for card in targets))]
    half_his_force = (effective_force(game, source) + 1) // 2  # "rounded up"
    if len(targets) == 1 and effective_force(game, targets[0]) < half_his_force:
        effects.append(Straighten(source.id))
    return effects


register_ability(
    "hida_zaiberu_experienced",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        target_groups=(
            TargetGroup(
                candidates=_hida_zaiberu_experienced_targets,
                count=_hida_zaiberu_experienced_count,
                limits=_hida_zaiberu_experienced_limits,
                targeting_message="the Personalities",
            ),
        ),
        effects_for_groups=_hida_zaiberu_experienced_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- I Do Not Forget ---


def _i_do_not_forget_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [card.id for card in personalities_in_play(game) if card.dishonorable]


def _i_do_not_forget_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Their controller loses Honor equal to their printed Personal Honor or 1, whichever is
    higher. The face-up hand discard and "you may not ally with them" are not modeled: nothing
    reveals a hand card to another player's action, and alliances do not exist."""
    return [GainHonor(target.owner, -max(target.personal_honor, 1), source_id=source.id)]


register_ability(
    "i_do_not_forget",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.POLITICAL}),
        cost=no_cost,
        targets=_i_do_not_forget_targets,
        targeting_message="a dishonorable Personality",
        effects=_i_do_not_forget_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Impressment ---

register_event_entry(
    "impressment",
    timing=ActionTiming.DYNASTY,
    ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
)


# --- Jade Legion ---

JADE_LEGION_MELEE = 3


def _jade_legion_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The attack alone. Whether it destroyed anything is not known until it resolves, so the
    straighten rides on the destruction rather than being queued behind the attack."""
    return [MeleeAttack(JADE_LEGION_MELEE, target.id, source.owner)]


@on(Destroyed, "jade_legion", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _jade_legion_destroyed(ctx: TriggerContext) -> list[Effect]:
    """Straighten the Legion when its own attack destroys a Shadowlands card.

    ``Destroyed`` names the seat that caused it and no card, so the Legion reads the effects that
    raised it. Only its own action's effects count.
    """
    source = raised_by(ctx)
    if source is None:
        return []
    if not source.provenance.interruptible or source.provenance.acting != ctx.card.id:
        return []
    destroyed = ctx.game.table.cards_by_id.get(ctx.event.card_id)
    if destroyed is None or keywords.SHADOWLANDS not in effective_keywords(ctx.game, destroyed):
        return []
    return [Straighten(ctx.card.id)]


register_ability(
    "jade_legion",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=attack_targeting(MeleeAttack),
        targeting_message=ATTACK_TARGET,
        effects=_jade_legion_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Makeshift Fortifications ---


@province_stat_grant(
    "makeshift_fortifications",
    ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
)
def _makeshift_fortifications_stat_grant(
    game: GameState, source: L5RCard, province: ZoneKey
) -> tuple[int, ...]:
    """ "This Province has +3PS." A continuous grant read off the board, so it lasts exactly as long
    as the Fortification stays attached and needs no bookkeeping when it leaves."""
    if game.table.province_attachments.get(source.id) != province:
        return ()
    return (3,)


# --- Mishime Sensei ---


MISHIMES_ONI = "named_oni"
ONI_COST = 5
# "You pay :g2: less ... for each player who controls any :shadowlands: cards."
MISHIME_SENSEI_DISCOUNT = 2

# "You do not lose Honor from your cards' effects and may ignore Honor Requirements." Both halves
# are read off the board: a Sensei starts the game in play and never enters it, so there is no
# arrival to react to.
register_honor_loss_reduction(
    "mishime_sensei", no_honor_lost, ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name)
)
register_honor_requirement_waiver(
    "mishime_sensei", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name)
)


@action_discount("mishime_sensei", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _mishime_sensei_action_discount(game: GameState, sensei: L5RCard, purchase: Purchase) -> int:
    """2 Gold off a Maho action or a Spell for each player who controls a Shadowlands card.

    Mishime prints the Shadowlands keyword, so his controller always counts, and his own Open
    ability is a Maho action through the Maho icon beside his title.
    """
    for_spell = purchase.card is not None and is_spell(purchase.card)
    if not purchase.has_keyword(keywords.MAHO) and not for_spell:
        return 0
    shadowlands_seats = sum(
        any(has_keyword(game, card, keywords.SHADOWLANDS) for card in cards_in_play(game, seat))
        for seat in game.table.seats
    )
    return MISHIME_SENSEI_DISCOUNT * shadowlands_seats


def _mishime_sensei_of(game: GameState, seat: PlayerId) -> L5RCard:
    """The Sensei whose ability is resolving. The question it asked carries the Personality rather
    than the Sensei, and a seat has the one Sensei, in play since it bowed to pay."""
    return cards_named(game, seat, "mishime_sensei")[0]


@choice_resolver("mishime_sensei")
def _resolve_mishime_sensei(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Destroy the bowed Personality if the seat said yes, then make the Oni either way.

    The Oni's Force is read here rather than baked into the question, but still before the
    destruction resolves: the Chi it copies belongs to a Personality who is about to stop having
    one. Sparing the Personality only lends the Oni for the turn.
    """
    target = game.table.cards_by_id[source_id]
    sensei = _mishime_sensei_of(game, seat)
    destroyed = bool(chosen)
    effects: list[Effect] = [Destroy(source_id, seat)] if destroyed else []
    effects.append(
        CreateToken(
            MISHIMES_ONI,
            seat,
            sensei.id,
            stats=((Stat.FORCE, effective_chi(game, target)),),
            banish_at_turn_end=not destroyed,
        )
    )
    return effects


def _mishime_sensei_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [Bow(source.id), PayGold(source.owner, ONI_COST, source.name)]


def _mishime_sensei_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [card.id for card in owned_personalities(game, source.owner) if not card.bowed]


def _mishime_sensei_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow the target, then ask whether to finish him. Both answers make the Oni, so the question
    settles how long it stays rather than whether it arrives."""
    return [
        Bow(target.id),
        Ask(
            source.owner,
            f"Destroy {target.name} to keep the Oni past this turn?",
            "mishime_sensei",
            subjects=(target.id,),
            source_id=target.id,
        ),
    ]


register_ability(
    "mishime_sensei",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_mishime_sensei_cost,
        targets=_mishime_sensei_targets,
        targeting_message="your unbowed Personality",
        effects=_mishime_sensei_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Modest Farm ---


@choice_resolver(
    "modest_farm_straighten", prompt="Destroy Modest Farm to straighten the card it recruited"
)
def _resolve_modest_farm_straighten(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    # source_id is the recruited target; chosen holds Modest Farm's id when its controller
    # sacrifices it to straighten the target.
    if not chosen:
        return []
    return [Destroy(chosen[0], seat), Straighten(source_id)]


def _modest_farm_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    """The face-up Province Holdings ``card``'s controller can afford to bring into play. The seat
    pays each target's recruit cost from its pool and unbowed producers, minus ``card``'s own yield:
    the ability bows or destroys ``card`` as its cost, so it can no longer produce toward the
    recruit."""
    seat = card.owner
    affordable: list[str] = []
    for target_id in province_holdings(game, seat):
        target = game.table.cards_by_id[target_id]
        forfeited = effective_gold_production(game, card, targets=(target,))
        if recruit_cost(game, target) <= reachable_gold(game, seat, target) - forfeited:
            affordable.append(target_id)
    return affordable


def _modest_farm_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Recruit the target out of sequence, then offer to destroy Modest Farm to straighten it. The
    offer follows the recruit and anything the recruited card's entry causes."""
    question = f"Destroy {source.name} to straighten {target.name}?"
    return [
        *recruit_card(game, target, renew=keywords.FARM in target.keywords),
        Ask(
            source.owner,
            question,
            "modest_farm_straighten",
            subjects=(source.id,),
            source_id=target.id,
        ),
    ]


register_ability(
    "modest_farm",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_modest_farm_targets,
        targeting_message="a Holding in your Province",
        effects=_modest_farm_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Ninube Kaede ---


@attach_restriction("ninube_kaede", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _ninube_kaede_attach_restriction(game: GameState, personality: L5RCard, card: L5RCard) -> bool:
    """ "Will not attach Items." """
    return card.attachment_type is not AttachmentType.ITEM


def _ninube_kaede_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """ "Another player's target Personality with lower Chi and whose unit's total Gold Cost is
    less than or equal to Kaede's unit's."""
    seat = controller_of(game.table, source)
    reach = effective_chi(game, source)
    purse = unit_gold_cost(game, source)
    return [
        card.id
        for card in personalities_in_play(game)
        if controller_of(game.table, card) is not seat
        and effective_chi(game, card) < reach
        and unit_gold_cost(game, card) <= purse
    ]


def _ninube_kaede_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Take the target, hand Kaede to the seat that lost him, and give both back when the turn
    ends. Each previous controller is read before either card changes controller."""
    seat = controller_of(game.table, source)
    theirs = controller_of(game.table, target)
    returning = Simultaneously(
        (TakeControl(target.id, theirs), TakeControl(source.id, seat)),
    )
    return [
        TakeControl(target.id, seat),
        TakeControl(source.id, theirs),
        DelayedEffect(returning, END_OF_TURN),
    ]


register_ability(
    "ninube_kaede",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_ninube_kaede_targets,
        targeting_message=(
            "another player's Personality with lower Chi whose unit costs no more than Kaede's"
        ),
        effects=_ninube_kaede_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Rural Market ---


@on(EnteredPlay, "rural_market", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _rural_market_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Holding enters play, give it a +1GP Wealth token."""
    if ctx.event.card_id != ctx.card.id:
        return []
    return [AdjustCounter(ctx.card.id, WEALTH, 1)]


@on(Destroyed, "rural_market", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _rural_market_destroyed(ctx: TriggerContext) -> list[Effect]:
    """After your Farm is destroyed, give this Holding a +1GP Wealth token."""
    if ctx.event.card_id == ctx.card.id:
        # Rural Market carries Farm itself, and a Holding in a discard pile can hold no token
        # (CR, Tokens), so its own destruction pays it nothing.
        return []
    destroyed = ctx.game.table.cards_by_id.get(ctx.event.card_id)
    if destroyed is None or destroyed.owner is not ctx.card.owner:
        return []
    if keywords.FARM not in effective_keywords(ctx.game, destroyed):
        return []
    return [AdjustCounter(ctx.card.id, WEALTH, 1)]


def _rural_market_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [AdjustCounter(source.id, WEALTH, -1)]


def _rural_market_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    # "Not produced Gold this turn" is satisfied for any bowed Farm: production only happens in the
    # Dynasty phase, after this Open ability's Action-phase window.
    return [farm.id for farm in owned_holdings(game, card.owner, keywords.FARM) if farm.bowed]


def _rural_market_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Straighten(target.id)]


register_ability(
    "rural_market",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_rural_market_cost,
        targets=_rural_market_targets,
        targeting_message="your Farm",
        effects=_rural_market_effects,
        tireless=True,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Sapphire Mine ---


EXPENSIVE_ITEM = 6


@gold_handler("sapphire_mine", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _sapphire_mine_gold(
    card: L5RCard, game: GameState, seat: PlayerId, targets: tuple[L5RCard, ...]
) -> int:
    """+1GP when paying for a single Item and nothing else, and +1GP more when it costs 6 or more.

    "A single Item only" means the whole payment: paying for two cards at once, or for anything
    that is not an Item, leaves the Mine at its printed rate.
    """
    if len(targets) != 1:
        return card.gold_production
    item = targets[0]
    if (
        not isinstance(item.printed, AttachmentPrint)
        or item.attachment_type is not AttachmentType.ITEM
    ):
        return card.gold_production
    return card.gold_production + 1 + (1 if item.gold_cost >= EXPENSIVE_ITEM else 0)


@keyword_grant("sapphire_mine", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _sapphire_mine_keywords(game: GameState, mine: L5RCard, card: L5RCard) -> tuple[str, ...]:
    """Renew while it holds any Sincerity token.

    Recruiting reads Renew as the card enters play and spends its Sincerity afterwards, so a Mine
    that accrued even one token refills the Province it vacated face-up.
    """
    if card is not mine:
        return ()
    return (keywords.RENEW,) if mine.counters.get(SINCERITY.key, 0) else ()


@on(EnteredPlay, "sapphire_mine", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _sapphire_mine_entered_play(ctx: TriggerContext) -> list[Effect]:
    """Sincerity: after this Holding enters play, if it accrued two or more Sincerity tokens, give
    it a +1GP Wealth token."""
    if ctx.event.card_id != ctx.card.id:
        return []
    if ctx.card.counters.get(SINCERITY.key, 0) < 2:
        return []
    return [AdjustCounter(ctx.card.id, WEALTH, 1)]


# --- Seven Heavens Strike ---

SEVEN_HEAVENS_FOCUS_BONUS = 1
SEVEN_HEAVENS_RANGED_PER_RING = 2


@focus_effect("seven_heavens_strike", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _seven_heavens_strike_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "If your Personality wins this duel": read once the duel is decided, as it ends."""
    evaluation = Evaluate("seven_heavens_strike_won", card.id, card.owner)
    return [DelayedEffect(evaluation, DUEL_CONSEQUENCES)]


@choice_resolver("seven_heavens_strike_won")
def _resolve_seven_heavens_strike_won(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Give them +1F", to your Personality when it won."""
    duel = decided_duel(game)
    outcome = decided_outcome(game)
    if duel is None or outcome is None or seat not in outcome.winners:
        return []
    yours = duel.challenger_duelist if duel.challenger is seat else duel.challenged_duelist
    bonus = GrantModifier(
        source_id, yours, Stat.FORCE, SEVEN_HEAVENS_FOCUS_BONUS, Duration.UNTIL_END_OF_TURN
    )
    return [bonus]


def _seven_heavens_strike_fire_rings(game: GameState, source: L5RCard) -> list[L5RCard]:
    return [
        ring
        for ring in rings_in_play(game, source.owner, Asking.action(source))
        if has_keyword(game, ring, keywords.FIRE)
    ]


def _seven_heavens_strike_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your unbowed Fire Personalities and Fire Rings."""
    fire_personalities = [
        card
        for card in owned_personalities(game, source.owner)
        if has_keyword(game, card, keywords.FIRE)
    ]
    candidates = [*fire_personalities, *_seven_heavens_strike_fire_rings(game, source)]
    return [card.id for card in candidates if not card.bowed]


def _seven_heavens_strike_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Bow the target, then the Ranged attack. Its strength counts the Rings once it resolves."""
    reachable = tuple(attack_targets(game, source, RangedAttack))
    if not reachable:
        return [Bow(target.id)]
    return [
        Bow(target.id),
        Choose(source.owner, reachable, 1, 1, "seven_heavens_strike_ranged", source.id),
    ]


@choice_resolver("seven_heavens_strike_ranged", prompt="Target of the Ranged attack")
def _resolve_seven_heavens_strike_ranged(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Ranged equal to twice the number of Rings you control. If you control a Fire Ring, give
    your target opposed Personality a +1F Fire token." """
    source = game.table.cards_by_id[source_id]
    rings = rings_in_play(game, seat, Asking.action(source))
    ranged = RangedAttack(SEVEN_HEAVENS_RANGED_PER_RING * len(rings), chosen[0], seat)
    opposed = opposed_units_in_battle(game, seat)
    if not _seven_heavens_strike_fire_rings(game, source) or not opposed:
        return [ranged]
    token = Choose(seat, opposed, 1, 1, "seven_heavens_strike_token", source_id)
    return [ranged, token]


@choice_resolver(
    "seven_heavens_strike_token", prompt="Give your target opposed Personality a +1F Fire token"
)
def _resolve_seven_heavens_strike_token(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [AdjustCounter(chosen[0], FIRE, 1)]


register_ability(
    "seven_heavens_strike",
    Ability(
        timings=(ActionTiming.BATTLE,),
        keywords=frozenset({keywords.KIHO}),
        cost=no_cost,
        targets=_seven_heavens_strike_targets,
        targeting_message="your unbowed Fire Personality or Fire Ring",
        effects=_seven_heavens_strike_effects,
        located_at=(CardLocation.HAND,),
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Shinjo Fields ---


CAVALRY_FOLLOWER = "cavalry"


def _shinjo_fields_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [personality.id for personality in owned_personalities(game, source.owner)]


def _shinjo_fields_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Cavalry for the rest of the turn, then the offer to spend the Holding on a rider to match.

    The keyword is given whatever the seat says next: only the Follower is optional.
    """
    return [
        GrantKeyword(source.id, target.id, keywords.CAVALRY, Duration.UNTIL_END_OF_TURN),
        Ask(
            source.owner,
            f"Destroy {source.name} to Equip a Cavalry Follower to {target.name}?",
            "shinjo_fields",
            subjects=(target.id,),
            source_id=source.id,
        ),
    ]


@choice_resolver("shinjo_fields")
def _resolve_shinjo_fields(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The Holding is what the Follower costs, so it goes before the rider arrives."""
    if not chosen:
        return []
    return [
        Destroy(source_id, seat),
        CreateToken(CAVALRY_FOLLOWER, seat, source_id, attach_to=chosen[0]),
    ]


register_ability(
    "shinjo_fields",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=_shinjo_fields_targets,
        targeting_message="your Personality",
        effects=_shinjo_fields_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Temples of Gisei Toshi ---

TEMPLES_LOOK = 4
# In the order the card names them.
TEMPLES_TYPES = (
    AttachmentType.FOLLOWER.value,
    AttachmentType.ITEM.value,
    AttachmentType.SPELL.value,
)


def _temples_of_gisei_toshi_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Name the type first, so the look that follows knows which cards it offers."""
    return [
        AskOption(
            source.owner,
            TEMPLES_TYPES,
            'Name "Follower", "Item", or "Spell".',
            "temples_of_gisei_toshi_name",
            source.id,
        )
    ]


def _temples_of_gisei_toshi_of_type(
    game: GameState, card_ids: tuple[str, ...], named: str
) -> tuple[str, ...]:
    of_type = []
    for card_id in card_ids:
        printed = game.table.cards_by_id[card_id].printed
        if isinstance(printed, AttachmentPrint) and printed.attachment_type.value == named:
            of_type.append(card_id)
    return tuple(of_type)


@choice_resolver("temples_of_gisei_toshi_name")
def _resolve_temples_of_gisei_toshi_name(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Look at the top four and offer the ones of the named type. When none is, the look is still
    shown, with nothing to pick and only the way out, because the seat has read the cards."""
    fate = DeckKey(seat, Side.FATE)
    seen = top_of_deck(game, fate, TEMPLES_LOOK)
    if not seen:
        return []
    offered = _temples_of_gisei_toshi_of_type(game, seen, chosen[0])
    key = "temples_of_gisei_toshi_take" if offered else "temples_of_gisei_toshi_none"
    return [LookAtTop(seat, fate, len(seen)), Choose(seat, offered, 0, 1, key, source_id)]


@choice_resolver(
    "temples_of_gisei_toshi_take",
    prompt="You may show one of those cards that is of the type you named, then put it in your hand",
    pick="Show it and put it in your hand",
)
def _resolve_temples_of_gisei_toshi_take(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """The rest stay where they are."""
    if not chosen:
        return [EndLook()]
    return [Show(chosen[0]), MoveToHand(chosen[0], seat), EndLook()]


@choice_resolver(
    "temples_of_gisei_toshi_none", prompt="None of those cards is of the type you named"
)
def _resolve_temples_of_gisei_toshi_none(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [EndLook()]


register_ability(
    "temples_of_gisei_toshi",
    Ability(
        printed_index=1,
        timings=(ActionTiming.LIMITED,),
        cost=bow_cost,
        targets=itself,
        hits_every_target=True,
        effects=_temples_of_gisei_toshi_effects,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)


# --- Worn Jingasa ---

JINGASA_KIHO_FORCE = 1
JINGASA_RANGED_PENALTY = 1
JINGASA_RANGED_PENALTY_FOR_MONKS_AND_SHUGENJA = 2


@attach_restriction("worn_jingasa", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _worn_jingasa_attach_restriction(game: GameState, personality: L5RCard, card: L5RCard) -> bool:
    """A Personality may only attach one Jingasa."""
    return not any(
        keywords.JINGASA in effective_keywords(game, attached)
        for attached in attachments_of(game, personality)
    )


@on(ActionResolved, "worn_jingasa", ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name))
def _worn_jingasa_action_resolved(ctx: TriggerContext) -> list[Effect]:
    """After your Kiho resolves that targeted this Personality, give them +1F."""
    wearer = attached_to(ctx.game, ctx.card)
    if wearer is None or ctx.event.seat is not ctx.card.owner:
        return []
    resolved = answered_action(ctx.game)
    if keywords.KIHO not in action_keywords(ctx.game, resolved):
        return []
    if wearer.id not in action_targets(resolved):
        return []
    bonus = GrantModifier(
        ctx.card.id, wearer.id, Stat.FORCE, JINGASA_KIHO_FORCE, Duration.UNTIL_END_OF_TURN
    )
    return [bonus]


def _worn_jingasa_applies(game: GameState, source: L5RCard, effect: RangedAttack) -> bool:
    """A Ranged Attack from an action targeting the Personality wearing it."""
    wearer = attached_to(game, source)
    return wearer is not None and wearer.id in held_action_targets(game)


def _worn_jingasa_interrupt(game: GameState, source: L5RCard, effect: RangedAttack) -> Interruption:
    """Give the Ranged Attack -1 strength, or -2 if the wearer is a Monk or Shugenja."""
    wearer = attached_to(game, source)
    monk_or_shugenja = wearer is not None and (
        has_keyword(game, wearer, keywords.MONK) or has_keyword(game, wearer, keywords.SHUGENJA)
    )
    penalty = (
        JINGASA_RANGED_PENALTY_FOR_MONKS_AND_SHUGENJA
        if monk_or_shugenja
        else JINGASA_RANGED_PENALTY
    )
    return Interruption(replacement=effect, effects=(AdjustPending(effect, -penalty),))


register_interrupt(
    "worn_jingasa",
    Interrupt(
        answers=RangedAttack,
        interrupt=_worn_jingasa_interrupt,
        applies=_worn_jingasa_applies,
        located_at=(CardLocation.BATTLEFIELD,),
        cost=bow_cost,
        ruleset=(ruleset.ONYX.name, ruleset.SHATTERED_EMPIRE.name),
    ),
)
