from dataclasses import replace

from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.costs import bow_cost, no_cost
from yasuki_core.engine.rules.abilities.model import (
    Ability,
    CardLocation,
    Interrupt,
    Interruption,
    itself,
)
from yasuki_core.engine.rules.abilities.registry import register_ability, register_interrupt
from yasuki_core.engine.rules.attack_effects import attack_strength_against
from yasuki_core.engine.rules.board.counts_as import Asking
from yasuki_core.engine.rules.board.queries import (
    owned_carrying,
    province_zones,
    rings_to_search,
    top_of_deck,
    units_at,
)
from yasuki_core.engine.rules.board.seats import seat_stronghold, went_second
from yasuki_core.engine.rules.gold.cost import effective_gold_cost
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    AdjustPending,
    AttackEffect,
    RangedAttack,
    Straighten,
    WinGame,
    LEAVES_PLAY,
    Banish,
    Bow,
    Choose,
    DelayStraighten,
    DelayedEffect,
    Discard,
    DiscardFromHand,
    DrawCard,
    Effect,
    Evaluate,
    GainHonor,
    GrantModifier,
    LookAtTop,
    MoveToHand,
    PayGold,
    PlaceInProvince,
    PutIntoPlay,
    Show,
    ShuffleDeck,
    TurnFaceUp,
)
from yasuki_core.engine.rules.negation import register_negation_in_play
from yasuki_core.engine.rules.triggers import TriggerContext, choice_resolver, on
from yasuki_core.engine.rules.rulebook.joining import may_join
from yasuki_core.engine.rules.rulebook.looks import TAKE_ONE_AND_SHUFFLE
from yasuki_core.engine.rules.rulebook.terrain import TERRAIN_KEYWORD_ABILITY
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.calculation import printed_stat
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.stats.stat_grants import card_stat_grant, province_stat_grant
from yasuki_core.engine.rules.stats.stat_limits import Limits, NO_LIMITS, province_stat_limit
from yasuki_core.engine.rules.units.composition import followers_of, is_follower
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, BattleDesignator
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    BattleSegmentStarted,
    EnteredPlay,
    HonorChanged,
    NextTime,
    TurnBoundary,
)
from yasuki_core.engine.rules.vocabulary.segments import BattleSegment, Boundary
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Negation, Stat
from yasuki_core.engine.table import DeckKey, ZoneKey, ZoneRole, controller_of, location_of
from yasuki_core.engine.rules.turn.structure import BEGINNING_OF_TURN
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.counters import CLOUT
from yasuki_core.game_pieces.prints import EventPrint, HoldingPrint, PersonalityPrint


# --- Ancient Feud ---


@province_stat_limit("ancient_feud", ruleset=ruleset.THREE_DYNASTIES.name)
def _ancient_feud_stat_limit(game: GameState, source: L5RCard, province: ZoneKey) -> Limits:
    """ "This battlefield's Province has a maximum strength equal to its printed strength." The
    strength a Province prints is the one its owner's Stronghold prints, since what a Sensei gives
    is a modifier (CR, Sensei)."""
    attack = game.attack
    battlefield = location_of(game.table, source).battlefield
    if attack is None or battlefield is None:
        return NO_LIMITS
    if province != attack.battlefields[battlefield].province:
        return NO_LIMITS
    stronghold = seat_stronghold(game, province.owner)
    if stronghold is None:
        return NO_LIMITS
    return Limits(maximum=printed_stat(stronghold, Stat.PROVINCE_STRENGTH))


# --- Archer's Position ---

ARCHERS_POSITION_BONUS = 1
ARCHERS_POSITION_PENALTY = -1


@attack_strength_against("archers_position", ruleset=ruleset.THREE_DYNASTIES.name)
def _archers_position_attack_strength(
    game: GameState, card: L5RCard, target: L5RCard, attack: AttackEffect
) -> int:
    """ "Your :ranged: have +1 strength. Other players' :ranged: have -1 strength." A Ranged
    Attack no player makes is neither."""
    if not isinstance(attack, RangedAttack) or not isinstance(attack.cause, PlayerId):
        return 0
    return ARCHERS_POSITION_BONUS if attack.cause is card.owner else ARCHERS_POSITION_PENALTY


# --- Bamboo Harvesters ---

BAMBOO_HARVESTERS_PROVINCE_STRENGTH = 2
BAMBOO_HARVESTERS_STRAIGHTENS_IN_TURN = 2


@on(
    TurnBoundary,
    "bamboo_harvesters",
    boundary=Boundary.BEGINNING,
    ruleset=ruleset.THREE_DYNASTIES.name,
)
def _bamboo_harvesters_turn_boundary(ctx: TriggerContext) -> list[Effect]:
    """ "This Holding begins the game in play, bowed, and will not straighten before your second
    turn." The deal bows it. The prohibition is imposed as the game's first turn begins, which is
    before any turn of its controller's, who did not go first (CR XV.4 Three Dynasties)."""
    if ctx.game.turn != 1:
        return []
    return [
        DelayStraighten(
            ctx.card.id,
            until=BEGINNING_OF_TURN,
            turns=BAMBOO_HARVESTERS_STRAIGHTENS_IN_TURN,
        )
    ]


@province_stat_grant("bamboo_harvesters", ruleset=ruleset.THREE_DYNASTIES.name)
def _bamboo_harvesters_stat_grant(
    game: GameState, source: L5RCard, province: ZoneKey
) -> tuple[int, ...]:
    """ "You have +2PS." """
    if province.owner is not controller_of(game.table, source):
        return ()
    return (BAMBOO_HARVESTERS_PROVINCE_STRENGTH,)


# --- Banish All Shadows ---

BANISH_ALL_SHADOWS_LOOK = 4


def _banish_all_shadows_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Your Monks and Shugenja, Followers among them."""
    return [
        card.id for card in owned_carrying(game, source.owner, keywords.MONK, keywords.SHUGENJA)
    ]


def _banish_all_shadows_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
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
        timings=(ActionTiming.SUN_OPEN,),
        cost=no_cost,
        targets=_banish_all_shadows_targets,
        targeting_message="your Monk or Shugenja",
        effects=_banish_all_shadows_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Contentious Terrain ---

CONTENTIOUS_TERRAIN_FORCE = 1


@card_stat_grant("contentious_terrain", ruleset=ruleset.THREE_DYNASTIES.name)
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


# --- Flooded Pass ---

FLOODED_PASS_PROVINCE_STRENGTH = 2


@province_stat_grant("flooded_pass", ruleset=ruleset.THREE_DYNASTIES.name)
def _flooded_pass_stat_grant(
    game: GameState, source: L5RCard, province: ZoneKey
) -> tuple[int, ...]:
    """ "This Province has +2PS for each attacking Personality." """
    attack = game.attack
    battlefield = location_of(game.table, source).battlefield
    if attack is None or battlefield is None:
        return ()
    if province != attack.battlefields[battlefield].province:
        return ()
    attacking = units_at(game, battlefield, attack.attacker)
    return (FLOODED_PASS_PROVINCE_STRENGTH * len(attacking),)


# "This Terrain's ability has Absent."
register_ability(
    "flooded_pass",
    replace(
        TERRAIN_KEYWORD_ABILITY,
        label="Absent Battle: Destroy a Terrain (if able). Put this Terrain into play.",
        battle_designators=frozenset({BattleDesignator.ABSENT}),
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Ide Igo, Caravan Master (Experienced) ---


def _ide_igo_caravan_master_experienced_search_pool(
    game: GameState, igo: L5RCard
) -> tuple[str, ...]:
    """The Holdings in his owner's Dynasty deck with lower Gold Cost than his that may join his
    owner. One that may not could not be put into play, so it is not offered."""
    his_cost = effective_gold_cost(game, igo)
    return tuple(
        card.id
        for card in game.table.decks[DeckKey(igo.owner, Side.DYNASTY)].cards
        if isinstance(card.printed, HoldingPrint)
        and effective_gold_cost(game, card) < his_cost
        and may_join(game, igo.owner, card)
    )


@on(EnteredPlay, "ide_igo_caravan_master_experienced", ruleset=ruleset.THREE_DYNASTIES.name)
def _ide_igo_caravan_master_experienced_entered_play(ctx: TriggerContext) -> list[Effect]:
    """ "After Igo enters play: Search your Dynasty deck for a Holding with lower Gold Cost and put
    it into play, ignoring costs (bowed)." """
    if ctx.event.card_id != ctx.card.id:
        return []
    pool = _ide_igo_caravan_master_experienced_search_pool(ctx.game, ctx.card)
    if not pool:
        return []
    return [Choose(ctx.card.owner, pool, 1, 1, "ide_igo_caravan_master_experienced", ctx.card.id)]


@choice_resolver(
    "ide_igo_caravan_master_experienced",
    prompt="Search your Dynasty deck for a Holding with lower Gold Cost",
)
def _resolve_ide_igo_caravan_master_experienced(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [PutIntoPlay(chosen[0]), ShuffleDeck(DeckKey(seat, Side.DYNASTY))]


def _ide_igo_caravan_master_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """ "Draw a card, then discard a card." """
    seat = source.owner
    return [DrawCard(seat), DiscardFromHand(seat, 1, seat, seat)]


register_ability(
    "ide_igo_caravan_master_experienced",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=bow_cost,
        targets=itself,
        effects=_ide_igo_caravan_master_experienced_effects,
        hits_every_target=True,
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Imperial Assembly (Experienced) ---

IMPERIAL_ASSEMBLY_HONOR_GAINED = 3
IMPERIAL_ASSEMBLY_CLOUT_TO_WIN = 16


def _imperial_assembly_experienced_negation(assembly: L5RCard) -> Negation:
    """ "Card effects will not remove this Holding from play." A prevention (CR, Prevention), so a
    cost still removes it and so does an effect that will not be negated."""
    return Negation(
        assembly.id,
        Duration.WHILE_SOURCE_IN_PLAY,
        effect_kind=LEAVES_PLAY,
        subject_id=assembly.id,
    )


register_negation_in_play(
    "imperial_assembly_experienced",
    _imperial_assembly_experienced_negation,
    ruleset=ruleset.THREE_DYNASTIES.name,
)


def _imperial_assembly_experienced_clout_gained(game: GameState, assembly: L5RCard) -> list[Effect]:
    """ "At the end of each turn: If you gained 3 or more Honor during it, gain a Clout token." """
    gained = sum(
        event.amount
        for event in game.turn_events
        if isinstance(event, HonorChanged) and event.seat is assembly.owner and event.amount > 0
    )
    if gained < IMPERIAL_ASSEMBLY_HONOR_GAINED:
        return []
    return [AdjustCounter(assembly.id, CLOUT, 1)]


def _imperial_assembly_experienced_victory(assembly: L5RCard, seat: PlayerId) -> list[Effect]:
    """ "After your turn begins: If you have 16 or more Clout tokens, you win the game." """
    if seat is not assembly.owner:
        return []
    if assembly.counters.get(CLOUT.key, 0) < IMPERIAL_ASSEMBLY_CLOUT_TO_WIN:
        return []
    return [WinGame(seat, "Imperial Assembly")]


@on(
    TurnBoundary,
    "imperial_assembly_experienced",
    boundary=Boundary.BEGINNING,
    ruleset=ruleset.THREE_DYNASTIES.name,
)
@on(
    TurnBoundary,
    "imperial_assembly_experienced",
    boundary=Boundary.END,
    ruleset=ruleset.THREE_DYNASTIES.name,
)
def _imperial_assembly_experienced_turn_boundary(ctx: TriggerContext) -> list[Effect]:
    if ctx.event.boundary is Boundary.END:
        return _imperial_assembly_experienced_clout_gained(ctx.game, ctx.card)
    return _imperial_assembly_experienced_victory(ctx.card, ctx.event.seat)


# --- Lakeside Retreat ---


@on(BattleSegmentStarted, "lakeside_retreat", ruleset=ruleset.THREE_DYNASTIES.name)
def _lakeside_retreat_battle_segment_started(ctx: TriggerContext) -> list[Effect]:
    """ "Before this battle resolves: Straighten a Follower or Personality." The text names no
    side and no battlefield, so any bowed one in play may be chosen."""
    event = ctx.event
    if event.segment is not BattleSegment.RESOLUTION:
        return []
    if location_of(ctx.game.table, ctx.card).battlefield != event.battlefield:
        return []
    bowed = tuple(
        card.id
        for card in ctx.game.table.battlefield.cards
        if card.bowed and (is_follower(card) or isinstance(card.printed, PersonalityPrint))
    )
    if not bowed:
        return []
    return [Choose(ctx.card.owner, bowed, 1, 1, "lakeside_retreat_straighten", ctx.card.id)]


@choice_resolver("lakeside_retreat_straighten", prompt="Straighten a Follower or Personality")
def _resolve_lakeside_retreat_straighten(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Straighten(chosen[0])]


# --- Lonely Battlefield ---

LONELY_BATTLEFIELD_PENALTY = -2
LONELY_BATTLEFIELD_COMMANDER_BONUS = 1


@card_stat_grant("lonely_battlefield", ruleset=ruleset.THREE_DYNASTIES.name)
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


# --- Outer Walls ---

OUTER_WALLS_STRENGTH = 3
OUTER_WALLS_RANGED_PENALTY = -2


def _outer_walls_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Strengthen the Province the battle is being fought at."""
    province = game.attack.current_province
    if province is None:
        return []
    return [
        GrantModifier(
            source.id,
            province,
            Stat.PROVINCE_STRENGTH,
            OUTER_WALLS_STRENGTH,
            Duration.UNTIL_END_OF_TURN,
        )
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


def _outer_walls_interrupt(game: GameState, source: L5RCard, effect: RangedAttack) -> Interruption:
    return Interruption(
        replacement=effect, effects=(AdjustPending(effect, OUTER_WALLS_RANGED_PENALTY),)
    )


# "Reaction: After a :ranged:'s target is chosen: Give it -2 strength." Three Dynasties takes a
# Reaction to an action's targets where earlier arcs had the Interrupt step (CR, Action Sequence
# step D), so the Interrupt step offers it. A Ranged Attack no action makes, or one whose target is
# chosen as its action resolves, has no such step and is not answered.
register_interrupt(
    "outer_walls",
    Interrupt(
        answers=RangedAttack,
        interrupt=_outer_walls_interrupt,
        printed_index=1,
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Shinsei's Shrine (Experienced) ---


def _shinseis_shrine_experienced_cost(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[Effect]:
    seat = source.owner
    return [*bow_cost(game, node, source), DiscardFromHand(seat, 1, seat, seat)]


@choice_resolver(
    "shinseis_shrine_experienced_ring", prompt="Search your discard pile and Fate deck for a Ring"
)
def _resolve_shinseis_shrine_experienced_ring(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    if not chosen:
        return []
    return [Show(chosen[0]), MoveToHand(chosen[0], seat)]


@choice_resolver("shinseis_shrine_experienced_search")
def _resolve_shinseis_shrine_experienced_search(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "Search your discard pile and Fate deck for a Ring, show it, and put it in your hand." The
    seat may let the search fail, and the deck it searched is shuffled whatever it found (CR,
    Search)."""
    asking = Asking.action(game.table.cards_by_id[source_id])
    rings = tuple(ring.id for ring in rings_to_search(game, seat, asking))
    search = (
        [Choose(seat, rings, 0, 1, "shinseis_shrine_experienced_ring", source_id)] if rings else []
    )
    return [*search, ShuffleDeck(DeckKey(seat, Side.FATE))]


def _shinseis_shrine_experienced_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The search, evaluated as it resolves, so it looks through the deck only after the Interrupt
    step closes."""
    return [Evaluate("shinseis_shrine_experienced_search", source.id, source.owner)]


register_ability(
    "shinseis_shrine_experienced",
    Ability(
        timings=(ActionTiming.SUN_OPEN,),
        cost=_shinseis_shrine_experienced_cost,
        targets=itself,
        effects=_shinseis_shrine_experienced_effects,
        hits_every_target=True,
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Shrine to Amaterasu ---


def _shrine_to_amaterasu_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [*bow_cost(game, node, source), Banish(source.id)]


def _shrine_to_amaterasu_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    return [key.token for key, _ in province_zones(game, source.owner)]


@choice_resolver("shrine_to_amaterasu_refill")
def _resolve_shrine_to_amaterasu_refill(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    province: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Ask which discarded Event refills the Province, read once the Province's card has reached
    the discard pile. With no Event there, the Province refills as any empty one does."""
    discard = game.table.zones[ZoneKey(seat, ZoneRole.DYNASTY_DISCARD)].cards
    events = tuple(card.id for card in discard if isinstance(card.printed, EventPrint))
    if not events:
        return []
    resolver = "shrine_to_amaterasu_event"
    return [Choose(seat, events, 1, 1, resolver, source_id, resolver_context=province)]


@choice_resolver(
    "shrine_to_amaterasu_event", prompt="Refill the Province with your discarded Event"
)
def _resolve_shrine_to_amaterasu_event(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """ "Banish the Event after the next time this game it resolves." """
    event = chosen[0]
    return [
        PlaceInProvince(event, ZoneKey.from_token(resolver_context[0])),
        DelayedEffect(Banish(event), NextTime(ActionResolved, event)),
    ]


def _shrine_to_amaterasu_effects(
    game: GameState, node: ActionNode, source: L5RCard, province: ZoneKey
) -> list[Effect]:
    """ "Discard a card from your target Province and refill it with your discarded Event,
    face-up." """
    seat = source.owner
    held = game.table.zones[province].cards
    refill = Evaluate("shrine_to_amaterasu_refill", source.id, seat, (province.token,))
    return [*(Discard(card.id, seat) for card in held), refill]


register_ability(
    "shrine_to_amaterasu",
    Ability(
        timings=(ActionTiming.SUN_OPEN,),
        cost=_shrine_to_amaterasu_cost,
        targets=_shrine_to_amaterasu_targets,
        targets_provinces=True,
        targeting_message="your Province",
        effects=_shrine_to_amaterasu_effects,
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- The Daimyo's Gift (Experienced 2) ---

DAIMYOS_GIFT_HONOR = 1


def _the_daimyos_gift_experienced_2_courtesy_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """Your Provinces, for a player who did not go first: "Courtesy traits do not take effect if
    you went first." """
    seat = source.owner
    if not went_second(game, seat):
        return []
    return [key.token for key, _ in province_zones(game, seat)]


def _the_daimyos_gift_experienced_2_courtesy_effects(
    game: GameState, node: ActionNode, source: L5RCard, province: ZoneKey
) -> list[Effect]:
    """ "Turn a card in your target Province face-up." A Province holding no face-down card turns
    nothing."""
    return [TurnFaceUp(card.id) for card in game.table.zones[province].cards if not card.face_up]


def _the_daimyos_gift_experienced_2_honor_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [GainHonor(source.owner, DAIMYOS_GIFT_HONOR)]


register_ability(
    "the_daimyos_gift_experienced_2",
    Ability(
        timings=(ActionTiming.DYNASTY,),
        cost=no_cost,
        targets=_the_daimyos_gift_experienced_2_courtesy_targets,
        targets_provinces=True,
        targeting_message="your Province",
        effects=_the_daimyos_gift_experienced_2_courtesy_effects,
        tireless=True,
        key="courtesy",
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)
register_ability(
    "the_daimyos_gift_experienced_2",
    Ability(
        timings=(ActionTiming.SUN_OPEN,),
        printed_index=1,
        cost=bow_cost,
        targets=itself,
        effects=_the_daimyos_gift_experienced_2_honor_effects,
        hits_every_target=True,
        key="honor",
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)


# --- Traveling Peddler ---

PEDDLER_DRAW_COST = 3


def _traveling_peddler_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [
        *bow_cost(game, node, source),
        PayGold(source.owner, PEDDLER_DRAW_COST, source.name),
    ]


def _traveling_peddler_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner)]


register_ability(
    "traveling_peddler",
    Ability(
        timings=(ActionTiming.SUN_OPEN,),
        cost=_traveling_peddler_cost,
        targets=itself,
        effects=_traveling_peddler_effects,
        hits_every_target=True,
        ruleset=ruleset.THREE_DYNASTIES.name,
    ),
)
