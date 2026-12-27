from yasuki_core.engine.rules.abilities.idioms import register_event_entry
from yasuki_core.engine.rules.abilities.model import CardLocation, InvestAbility, itself
from yasuki_core.engine.rules.abilities.registry import register_invest
from yasuki_core.engine.rules.board.queries import (
    equipped_from_hand_since_last_turn,
    opposed_units_in_battle,
    opposing_units_in_battle,
    province_key_holding,
    units_at,
)
from yasuki_core.engine.rules.board.seats import seat_controls_printed, seat_named
from yasuki_core.engine.rules.duel.focus_effects import focus_effect
from yasuki_core.engine.rules.duel.focusing import focused_cards
from yasuki_core.engine.rules.effects import (
    Ask,
    AskOption,
    DestroyProvince,
    Fear,
    GainHonor,
    Move,
    PayGold,
    Simultaneously,
    To,
)
from yasuki_core.engine.rules.stats.card_values import effective_chi, effective_force
from yasuki_core.engine.rules.triggers import TriggerContext, on
from yasuki_core.engine.rules.units.composition import is_follower
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.vocabulary.game_events import EnteredPlay, TurnBoundary
from yasuki_core.engine.rules.vocabulary.segments import Boundary
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.table import Location, controller_of, location_of
from yasuki_core import ruleset
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.costs import bow_cost, no_cost
from yasuki_core.engine.rules.abilities.idioms import plus_one_gp_this_turn
from yasuki_core.engine.rules.abilities.model import Ability
from yasuki_core.engine.rules.abilities.registry import register_ability
from yasuki_core.engine.rules.board.queries import (
    ATTACK_TARGET,
    attack_targeting,
    followers_in_play,
    owned_holdings,
    personalities_in_play,
)
from yasuki_core.engine.rules.gold.production import gold_handler
from yasuki_core.engine.rules.legality import location_permits
from yasuki_core.engine.rules.board.seats import opposing_seats, seat_stronghold
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    BanishTopFate,
    Choose,
    CreateRaidAttack,
    DelayedEffect,
    Destroy,
    DrawCard,
    Effect,
    Evaluate,
    ExemptFromResolutionBow,
    GrantModifier,
    RangedAttack,
    Unpayable,
)
from yasuki_core.engine.rules.triggers import choice_resolver
from yasuki_core.engine.rules.units.composition import followers_of
from yasuki_core.engine.rules.turn.structure import END_OF_BATTLE
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.counters import WEALTH
from yasuki_core.game_pieces.prints import PersonalityPrint


# --- Ancestral Estate ---


@gold_handler("ancestral_estate", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _ancestral_estate_gold(
    card: L5RCard, game: GameState, seat: PlayerId, targets: tuple[L5RCard, ...]
) -> int:
    """+1 GP while another player's Stronghold has higher Gold Production than yours.

    Your own missing Stronghold counts as producing nothing. An opponent's missing Stronghold has
    no production to compare and never grants the bonus.
    """
    own = seat_stronghold(game, seat)
    own_production = own.gold_production if own is not None else 0
    rivals = (seat_stronghold(game, other) for other in opposing_seats(game, seat))
    outproduced = any(
        rival is not None and rival.gold_production > own_production for rival in rivals
    )
    return card.gold_production + (1 if outproduced else 0)


# --- Defeat the Reserves ---


def _defeat_the_reserves_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    names = tuple(info.name for info in game.table.seats.values())
    question = "Defeat the Reserves: target a player"
    return [AskOption(source.owner, names, question, "defeat_the_reserves_player", source.id)]


@choice_resolver("defeat_the_reserves_player")
def _resolve_defeat_the_reserves_player(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Evaluate("defeat_the_reserves_move", source_id, seat_named(game, chosen[0]))]


@choice_resolver("defeat_the_reserves_move")
def _resolve_defeat_the_reserves_move(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """While ``seat`` has more units at the current battlefield than the highest Chi among its
    Personalities there, it targets one of those units to move home."""
    attack = game.attack
    if attack is None or attack.current is None:
        return []
    units = units_at(game, attack.current, seat)
    if len(units) <= max((effective_chi(game, unit) for unit in units), default=0):
        return []
    candidates = tuple(unit.id for unit in units)
    return [Choose(seat, candidates, 1, 1, "defeat_the_reserves_home", source_id)]


@choice_resolver(
    "defeat_the_reserves_home", prompt="Defeat the Reserves: move one of your units home"
)
def _resolve_defeat_the_reserves_home(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Move the unit home, and ask again only if it moved: a unit that cannot move ends the
    repetition."""
    again = Evaluate("defeat_the_reserves_move", source_id, seat)
    return [To(Move(chosen[0], Location.home(seat)), (again,))]


register_ability(
    "defeat_the_reserves",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=itself,
        effects=_defeat_the_reserves_effects,
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Dockside Market ---


@gold_handler("dockside_market", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _dockside_market_gold(
    card: L5RCard, game: GameState, seat: PlayerId, targets: tuple[L5RCard, ...]
) -> int:
    """+1 GP for controlling any Port, and +1 GP for controlling another Market."""
    bonus = (1 if seat_controls_printed(game, seat, keywords.PORT) else 0) + (
        1 if seat_controls_printed(game, seat, keywords.MARKET, other_than=card) else 0
    )
    return card.gold_production + bonus


# --- Enlistment ---

register_event_entry("enlistment", ruleset=ruleset.SHATTERED_EMPIRE.name)


@on(TurnBoundary, "enlistment", boundary=Boundary.END, ruleset=ruleset.SHATTERED_EMPIRE.name)
def _enlistment_turn_boundary(ctx: TriggerContext) -> list[Effect]:
    """ "Each player may draw an additional card before his turn ends if he Equipped any Followers
    from his hand since his last turn ended." """
    seat = ctx.event.seat
    if not any(map(is_follower, equipped_from_hand_since_last_turn(ctx.game, seat))):
        return []
    question = "Draw an additional card for Enlistment?"
    return [Ask(seat, question, "enlistment", subjects=(ctx.card.id,), source_id=ctx.card.id)]


@choice_resolver("enlistment")
def _resolve_enlistment(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [DrawCard(seat)] if chosen else []


# --- Harsh Choices ---


def _harsh_choices_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    """The Event itself. It names no target, and it acts on the Province it is sitting in."""
    return [card.id]


def _harsh_choices_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Destroy the Province the Event sits in, then draw three. Destroying it discards the
    Province's contents face-up, so the Event spends itself in the same stroke and needs no
    discard of its own.
    """
    province = province_key_holding(game, source.owner, source.id)
    if province is None:
        return []
    return [
        DestroyProvince(source.owner, province),
        Simultaneously(tuple(DrawCard(source.owner) for _ in range(3))),
    ]


register_ability(
    "harsh_choices",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=no_cost,
        targets=_harsh_choices_targets,
        effects=_harsh_choices_effects,
        hits_every_target=True,
        located_at=(CardLocation.PROVINCE,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Ichiba District ---


def _ichiba_district_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [BanishTopFate(source.owner)]


def _ichiba_district_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    return [port.id for port in owned_holdings(game, card.owner, keywords.PORT)]


register_ability(
    "ichiba_district",
    Ability(
        timings=(ActionTiming.OPEN,),
        keywords=frozenset({keywords.ECONOMIC}),
        cost=_ichiba_district_cost,
        targets=_ichiba_district_targets,
        targeting_message="your Port",
        effects=plus_one_gp_this_turn,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Incendiary Archers ---

INCENDIARY_ARCHERS_RANGED = 2
INCENDIARY_ARCHERS_FEAR = 2


def _incendiary_archers_ranged_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [RangedAttack(INCENDIARY_ARCHERS_RANGED, target.id, source.owner)]


def _incendiary_archers_fear_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [Fear(INCENDIARY_ARCHERS_FEAR, target.id, source.owner)]


register_ability(
    "incendiary_archers",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_incendiary_archers_ranged_effects,
        key="ranged",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)

register_ability(
    "incendiary_archers",
    Ability(
        printed_index=1,
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=attack_targeting(Fear),
        targeting_message=ATTACK_TARGET,
        effects=_incendiary_archers_fear_effects,
        key="fear",
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Mantis Kama ---

MANTIS_KAMA_PENALTY = -2


def _mantis_kama_penalty(source_id: str, target_id: str) -> GrantModifier:
    """The -2F the card gives, whichever of its two targets takes it."""
    return GrantModifier(
        source_id, target_id, Stat.FORCE, MANTIS_KAMA_PENALTY, Duration.UNTIL_END_OF_TURN
    )


def _mantis_kama_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Every Personality and Follower in play: the card reaches either a single Personality or a
    Follower, and a Follower target may bring in a second one through the effect."""
    return [card.id for card in personalities_in_play(game)] + [
        follower.id for follower in followers_in_play(game)
    ]


def _mantis_kama_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """-2F to the chosen target. Only a Follower target may bring in a second, since the card reads
    "a target Personality or ... one or two target Followers".

    The second Follower is filtered here rather than centrally: ``legal_targets`` narrows what an
    ability's own predicate offers, and a choice an effect raises never passes through it.
    """
    penalty = _mantis_kama_penalty(source.id, target.id)
    if isinstance(target.printed, PersonalityPrint):
        return [penalty]
    others = tuple(
        follower.id
        for follower in followers_in_play(game)
        if follower.id != target.id and location_permits(game, follower)
    )
    if not others:
        return [penalty]
    return [penalty, Choose(source.owner, others, 0, 1, "mantis_kama", source.id)]


@choice_resolver("mantis_kama", prompt="Give a second target Follower -2F")
def _resolve_mantis_kama(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [_mantis_kama_penalty(source_id, follower_id) for follower_id in chosen]


register_ability(
    "mantis_kama",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=bow_cost,
        targets=_mantis_kama_targets,
        targeting_message="a Personality or Follower",
        effects=_mantis_kama_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Otokoshi District ---


def _otokoshi_district_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [Destroy(source.id, source.owner)]


def _otokoshi_district_targets(game: GameState, node: ActionNode, card: L5RCard) -> list[str]:
    return [market.id for market in owned_holdings(game, card.owner, keywords.MARKET)]


def _otokoshi_district_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [DrawCard(source.owner), AdjustCounter(target.id, WEALTH, 1)]


register_ability(
    "otokoshi_district",
    Ability(
        timings=(ActionTiming.OPEN,),
        cost=_otokoshi_district_cost,
        targets=_otokoshi_district_targets,
        targeting_message="your Market",
        effects=_otokoshi_district_effects,
        tireless=True,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Overwhelmed ---

OVERWHELMED_MOVED = 2


def _overwhelmed_highest(game: GameState, card_ids: tuple[str, ...]) -> tuple[str, ...]:
    """The cards among ``card_ids`` with the highest Force, ties included."""
    forces = {
        card_id: effective_force(game, game.table.cards_by_id[card_id]) for card_id in card_ids
    }
    highest = max(forces.values(), default=None)
    return tuple(card_id for card_id, force in forces.items() if force == highest)


def _overwhelmed_performers(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """Your unbowed Personalities at the current battlefield with the highest Force of all you
    control there."""
    highest = _overwhelmed_highest(game, opposed_units_in_battle(game, seat))
    return tuple(card_id for card_id in highest if not game.table.cards_by_id[card_id].bowed)


def _overwhelmed_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """Destroy the performing Personality, the seat picking among ties. The seat destroys it, so
    a Yu it carries does not resolve (ShE datasheet, The Yu Trait)."""
    performers = _overwhelmed_performers(game, source.owner)
    if not performers:
        return [Unpayable(f"{source.owner.name} has no unbowed Personality with the highest Force")]
    if len(performers) == 1:
        return [Destroy(performers[0], source.owner)]
    return [Choose(source.owner, performers, 1, 1, "overwhelmed_performer", source.id)]


@choice_resolver(
    "overwhelmed_performer", prompt="Overwhelmed: choose your performing Personality to destroy"
)
def _resolve_overwhelmed_performer(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Destroy(chosen[0], seat)]


def _overwhelmed_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The Strategy itself, once you have a Personality to perform it and an enemy army stands at
    the battlefield."""
    if not _overwhelmed_performers(game, source.owner):
        return []
    return itself(game, node, source)


def _overwhelmed_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """The enemy leader may move home exactly two units, or decline. An army too small for that
    leaves him nothing to choose."""
    army = opposing_units_in_battle(game, source.owner)
    if not army:
        return []
    leader = game.table.cards_by_id[army[0]].owner
    if len(army) < OVERWHELMED_MOVED:
        return _overwhelmed_destroys(game, source.id, leader)
    moved = OVERWHELMED_MOVED
    resolver = "overwhelmed_units"
    return [Choose(leader, army, moved, moved, resolver, source.id, declinable=True)]


@choice_resolver(
    "overwhelmed_units", prompt="Overwhelmed: choose two units to move home, or decline"
)
def _resolve_overwhelmed_units(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Move both home, then read whether both actually went: "If he did not" follows what
    happened, so a move something prevents leaves the destruction to come."""
    if not chosen:
        return _overwhelmed_destroys(game, source_id, seat)
    home = Location.home(seat)
    return [
        Simultaneously(tuple(Move(card_id, home) for card_id in chosen)),
        Evaluate("overwhelmed_moved", source_id, seat, chosen),
    ]


@choice_resolver("overwhelmed_moved")
def _resolve_overwhelmed_moved(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    home = Location.home(seat)
    if all(_overwhelmed_is_at(game, card_id, home) for card_id in chosen):
        return []
    return _overwhelmed_destroys(game, source_id, seat)


def _overwhelmed_is_at(game: GameState, card_id: str, where: Location) -> bool:
    card = game.table.cards_by_id.get(card_id)
    return card is not None and location_of(game.table, card) == where


def _overwhelmed_army(game: GameState, leader: PlayerId) -> tuple[str, ...]:
    """The enemy leader's units at the current battlefield."""
    return tuple(card.id for card in units_at(game, game.attack.current, leader))


def _overwhelmed_destroys(game: GameState, strategy_id: str, leader: PlayerId) -> list[Effect]:
    """The enemy leader targets and destroys a Personality in his army with the highest Force, as
    an effect of the action of the Strategy's player, whose seat is the destruction's cause."""
    highest = _overwhelmed_highest(game, _overwhelmed_army(game, leader))
    if not highest:
        return []
    if len(highest) == 1:
        return [Destroy(highest[0], game.table.cards_by_id[strategy_id].owner)]
    return [Choose(leader, highest, 1, 1, "overwhelmed_destroy", strategy_id)]


@choice_resolver(
    "overwhelmed_destroy",
    prompt="Overwhelmed: choose a Personality in your army with the highest Force to destroy",
)
def _resolve_overwhelmed_destroy(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Destroy(chosen[0], game.table.cards_by_id[source_id].owner)]


register_ability(
    "overwhelmed",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_overwhelmed_cost,
        targets=_overwhelmed_targets,
        hits_every_target=True,
        effects=_overwhelmed_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Questionable Market ---


def _questionable_market_invest(game: GameState, source: L5RCard, amount: int) -> list[Effect]:
    return [AdjustCounter(source.id, WEALTH, 2)]


register_invest(
    "questionable_market",
    InvestAbility(amounts=(2,), effect=_questionable_market_invest),
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)


# --- Questionable Vassal ---

VASSAL_HONOR_LOSS = 1
VASSAL_GOLD = 2
VASSAL_RANGED = 3


@on(EnteredPlay, "questionable_vassal", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _questionable_vassal_entered_play(ctx: TriggerContext) -> list[Effect]:
    """After this Follower enters play, lose 1 Honor."""
    if ctx.event.card_id != ctx.card.id:
        return []
    return [GainHonor(ctx.card.owner, -VASSAL_HONOR_LOSS, source_id=ctx.card.id)]


def _questionable_vassal_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    return [PayGold(source.owner, VASSAL_GOLD, "Questionable Vassal")]


def _questionable_vassal_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [RangedAttack(VASSAL_RANGED, target.id, source.owner)]


register_ability(
    "questionable_vassal",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_questionable_vassal_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_questionable_vassal_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- Rout ---


def _rout_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """Every Personality on the board, each naming his unit: a unit is a Personality and the cards
    attached to him (CR, Unit), and the card names no side."""
    return [card.id for card in personalities_in_play(game)]


def _rout_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    """Send the unit home, then destroy one of its attachments.

    Moving home keeps the unit together, so the attachments read here are still attached when the
    choice resolves. The card names no chooser, so the seat playing it makes the choice, and "if
    any" is the whole of the clause when the unit carries nothing.
    """
    effects: list[Effect] = [Move(target.id, Location.home(controller_of(game.table, target)))]
    attached = attachments_of(game, target)
    if attached:
        candidates = tuple(card.id for card in attached)
        effects.append(Choose(source.owner, candidates, 1, 1, "rout", source.id))
    return effects


@choice_resolver("rout", prompt="Destroy one of the unit's attachments")
def _resolve_rout(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Destroy(chosen[0], seat)]


register_ability(
    "rout",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=no_cost,
        targets=_rout_targets,
        targeting_message="a unit",
        effects=_rout_effects,
        located_at=(CardLocation.HAND,),
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)


# --- The Shattered Stormfront of the Mantis ---


def _the_shattered_stormfront_of_the_mantis_targets(
    game: GameState, node: ActionNode, source: L5RCard
) -> list[str]:
    """ "Your target Holding"."""
    return [card.id for card in owned_holdings(game, source.owner)]


def _the_shattered_stormfront_of_the_mantis_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        CreateRaidAttack(source.owner),
        ExemptFromResolutionBow(source.owner, 0, keyword=keywords.NAVAL, whole_unit=False),
        DelayedEffect(
            Evaluate(
                "the_shattered_stormfront_of_the_mantis",
                source.id,
                source.owner,
                subjects=(target.id,),
            ),
            END_OF_BATTLE,
        ),
    ]


@choice_resolver("the_shattered_stormfront_of_the_mantis")
def _resolve_the_shattered_stormfront_of_the_mantis(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """ "After the battle ends, if you won it": the winner is read once there is an outcome, and
    a tie or a loss gives the Holding nothing."""
    attack = game.attack
    outcome = attack.battlefields[attack.current].outcome
    if outcome is None or outcome.winner is not seat:
        return []
    return [AdjustCounter(chosen[0], WEALTH, 1)]


STORMFRONT_ABILITY = Ability(
    timings=(ActionTiming.OPEN,),
    cost=no_cost,
    targets=_the_shattered_stormfront_of_the_mantis_targets,
    targeting_message="your Holding",
    effects=_the_shattered_stormfront_of_the_mantis_effects,
    ruleset=ruleset.SHATTERED_EMPIRE.name,
)

register_ability("the_shattered_stormfront_of_the_mantis", STORMFRONT_ABILITY)


# --- The Shattered Stormfront of the Mantis (back) ---

# The back face prints the same ability as the front.
register_ability("the_shattered_stormfront_of_the_mantis__back", STORMFRONT_ABILITY)


# --- Weigh the Cost ---

WEIGH_THE_COST_FOCUS_BONUS = 1


def _weigh_the_cost_bonus(source_id: str, target_id: str) -> Effect:
    """A point of Focus Value on one card. The text gives it no duration, so it lasts until the end
    of the turn (CR, Ongoing), which outlives the duel that reads it."""
    return GrantModifier(
        source_id=source_id,
        target_id=target_id,
        stat=Stat.FOCUS,
        amount=WEIGH_THE_COST_FOCUS_BONUS,
        duration=Duration.UNTIL_END_OF_TURN,
    )


@focus_effect("weigh_the_cost", ruleset=ruleset.SHATTERED_EMPIRE.name)
def _weigh_the_cost_focus_effect(game: GameState, card: L5RCard) -> list[Effect]:
    """ "Add 1 to the Focus Values of this card and one other of your focused cards."

    A seat that focused nothing else takes its own point alone, rather than being asked to pick
    from none.
    """
    others = tuple(other.id for other in focused_cards(game, card.owner) if other.id != card.id)
    bonus: list[Effect] = [_weigh_the_cost_bonus(card.id, card.id)]
    if not others:
        return bonus
    return [
        *bonus,
        Choose(
            seat=card.owner,
            candidates=others,
            minimum=1,
            maximum=1,
            resolver="weigh_the_cost_other",
            source_id=card.id,
        ),
    ]


@choice_resolver("weigh_the_cost_other", prompt="Add 1 to another focused card's Focus Value")
def _resolve_weigh_the_cost_other(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [_weigh_the_cost_bonus(source_id, chosen[0])]


# --- Yoritomo Bunrakuken ---

BUNRAKUKEN_RANGED = 2


def _yoritomo_bunrakuken_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """Destroy Bunrakuken's target Follower. Unpayable with none attached, since the destruction
    is the whole cost rather than something else the ability could pay instead. With more than one
    attached, the seat picks which; with exactly one there is nothing to ask.
    """
    followers = followers_of(game, source)
    if not followers:
        return [Unpayable(f"{source.id} carries no Follower to destroy")]
    if len(followers) == 1:
        return [Destroy(followers[0].id, source.owner)]
    return [
        Choose(
            source.owner,
            tuple(follower.id for follower in followers),
            1,
            1,
            "yoritomo_bunrakuken_follower",
            source.id,
        )
    ]


@choice_resolver("yoritomo_bunrakuken_follower", prompt="Destroy Bunrakuken's target Follower")
def _resolve_yoritomo_bunrakuken_follower(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [Destroy(chosen[0], seat)]


def _yoritomo_bunrakuken_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [RangedAttack(BUNRAKUKEN_RANGED, target.id, source.owner)]


register_ability(
    "yoritomo_bunrakuken",
    Ability(
        timings=(ActionTiming.BATTLE,),
        cost=_yoritomo_bunrakuken_cost,
        targets=attack_targeting(RangedAttack),
        targeting_message=ATTACK_TARGET,
        effects=_yoritomo_bunrakuken_effects,
        ruleset=ruleset.SHATTERED_EMPIRE.name,
    ),
)
