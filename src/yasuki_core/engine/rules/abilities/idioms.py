import re
from enum import Enum
from typing import NamedTuple
from collections.abc import Callable
from dataclasses import replace

from yasuki_core.engine.table import controller_of
from yasuki_core.engine.registrar import HandlerRegistry, RulesetNames
from yasuki_core.engine.rules.abilities.costs import no_cost
from yasuki_core.engine.players import PlayerId, Rulebook
from yasuki_core.engine.rules.abilities.model import Ability, CardLocation, Label
from yasuki_core.engine.rules.abilities.registry import ability_for, register_ability
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming
from yasuki_core.engine.rules.board.clans import is_clan
from yasuki_core.engine.rules.board.queries import favor_actions_this_turn, terrains_at
from yasuki_core.engine.rules.board.seats import seat_named
from yasuki_core.engine.rules.rulebook.joining import may_join
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.effects import (
    AdjustCounter,
    Ask,
    AskOption,
    Choose,
    Destroy,
    Discard,
    Effect,
    GainHonor,
    GrantModifier,
    PutIntoPlay,
    Simultaneously,
)
from yasuki_core.engine.rules.gold.discounts import unspent_action_discount
from yasuki_core.engine.rules.gold.producers import reachable_gold
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Stat
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.triggers import (
    Reach,
    Trigger,
    TriggerContext,
    TriggerLabel,
    WatchedCondition,
    choice_resolver,
    granted_trigger,
    on,
    trait_opening,
    watch,
)
from yasuki_core.engine.rules.negation import would_negate
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    BattleResolved,
    Destroying,
)
from yasuki_core.engine.rules.vocabulary.work import ActionNode, Provenance, ResolvingNode
from yasuki_core.ruleset import RingEntry
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.counters import WEALTH
from yasuki_core.game_pieces.text_split import strip_markup
from yasuki_core.engine.rules.rulebook.recruit_restrictions import RecruitRestriction

# The key of the ability a Ring is discarded from hand to use.
PITCH = "pitch"


def plays_clan(clan: str) -> Callable[[GameState, L5RCard], bool]:
    """The entry condition "if you are a <clan> player", read from the owner's Stronghold."""

    def condition(game: GameState, source: L5RCard) -> bool:
        return is_clan(game, source.owner, clan)

    return condition


def clan_player(clan: str) -> RecruitRestriction:
    """ "A <clan> Clan player", for a restriction on who may Recruit a card, read from the seat's
    Stronghold."""

    def restriction(game: GameState, seat: PlayerId) -> bool:
        return is_clan(game, seat, clan)

    return restriction


def register_entry(
    printed_id: str,
    *,
    timing: ActionTiming | tuple[ActionTiming, ...] = ActionTiming.OPEN,
    condition: Callable[[GameState, L5RCard], bool] | None = None,
    clears: str | None = None,
    extra_effects: Callable[[GameState, L5RCard], list[Effect]] | None = None,
    key: str | None = None,
    label: str | None = None,
    ability_keywords: frozenset[str] = frozenset(),
    ruleset: RulesetNames = None,
) -> None:
    """Register ``printed_id``'s ability to put itself into play from hand.

    The shape every Edict, Kata and action-entry Ring prints: an ability taken from hand whose
    effect is the card entering play, with nothing to pay. Step F does not discard the card
    afterward because it is now in play (CR, Action Sequence).

    Parameters
    ----------
    printed_id : str
        The card's printed id.
    timing : ActionTiming or tuple of ActionTiming, optional
        The designators the entry is taken under, as in "Open/Dynasty". Default ``OPEN``.
    condition : callable, optional
        Maps ``(game, source_card)`` to whether the entry may be taken right now, for a card whose
        text opens with "If X". Default None, for a card anyone may put into play at any time.
    clears : str, optional
        A keyword whose other holders the owner controls are discarded as the card enters, as an
        Edict discards the owner's other Edicts (ShE datasheet, Edicts). Default None.
    extra_effects : callable, optional
        Maps ``(game, source_card)`` to effects resolved after the card enters, for a card whose
        entry prints a further clause. Default None.
    key : str, optional
        The ability's key, needed when the card prints another ability. Default None.
    label : str, optional
        What a client shows for the entry, when the card prints its entry as a trait rather than
        an ability. Default None, which shows the printed ability.
    ability_keywords : frozenset of str, optional
        The ability keywords the entry prints, as in "Political Open". Default empty.
    ruleset : str or tuple of str, optional
        The name of each ruleset the entry is in force under, for a card whose text differs
        between arcs. Default None, for a text every arc reads.
    """
    timings = timing if isinstance(timing, tuple) else (timing,)

    def targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
        if not may_join(game, source.owner, source):
            return []
        if condition is not None and not condition(game, source):
            return []
        return [source.id]

    def cleared(game: GameState, source: L5RCard) -> list[str]:
        if clears is None:
            return []
        return [
            card.id
            for card in game.table.battlefield.cards
            if controller_of(game.table, card) is source.owner
            and card.id != source.id
            and clears in effective_keywords(game, card)
        ]

    def effects(
        game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
    ) -> list[Effect]:
        return [
            PutIntoPlay(source.id),
            Simultaneously(
                tuple(Discard(card_id, source.owner) for card_id in cleared(game, source))
            ),
            *(extra_effects(game, source) if extra_effects is not None else ()),
        ]

    register_ability(
        printed_id,
        Ability(
            timings=timings,
            label=label,
            cost=no_cost,
            targets=targets,
            effects=effects,
            hits_every_target=True,
            located_at=(CardLocation.HAND,),
            key=key,
            keywords=ability_keywords,
            ruleset=ruleset,
        ),
    )


def register_ring(
    printed_id: str, *, ability: Ability, pitch: Label | None, ruleset: RulesetNames = None
) -> None:
    """Register a Ring's printed ability, and the cast that discards the Ring from hand to use it.

    A Ring's text may let its holder discard it from hand for an effect, normally to use the Ring's
    ability without cost (CR, Ring). That cast is the same ability again, taken from hand with
    nothing to pay, and step F discards the card because it is still in hand.

    Parameters
    ----------
    printed_id : str
        The Ring's printed id.
    ability : :class:`~yasuki_core.engine.rules.abilities.model.Ability`
        The ability as printed on the Ring in play. It needs a ``key`` when ``pitch`` is set,
        since the cast is a second ability on the card.
    pitch : str, callable or None
        What a client shows for the cast, in the forms an ability's ``label`` takes:
        :func:`~.printed_line_without_cost` for the trait every Ring prints, or the card's own
        wording for a Ring whose cast does something else. None for a Ring that prints no such
        trait.
    ruleset : str or tuple of str, optional
        The name of each ruleset both registrations are in force under, for a Ring whose text
        differs between arcs. Default None, for a text every arc reads.
    """
    register_ability(printed_id, replace(ability, ruleset=ruleset))
    if pitch:
        register_ability(
            printed_id,
            replace(
                ability,
                key=PITCH,
                label=pitch,
                cost=no_cost,
                located_at=(CardLocation.HAND,),
                ruleset=ruleset,
            ),
        )


# The key of the answer that puts a Ring into play from hand, whether "Play after X" or "Play if X"
# offered it.
TRAIT_ENTRY = "trait_entry"
# The watch a "Play if X" Ring registers for its condition.
CONDITION_ENTRY = "condition_entry"


@choice_resolver(TRAIT_ENTRY)
def _resolve_trait_entry(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return [PutIntoPlay(card_id) for card_id in chosen]


def _offer_entry(ctx: TriggerContext) -> list[Effect]:
    """Ask the card's owner whether to put it into play from hand, as a Ring whose condition has
    just been fulfilled may enter (CR, Ring)."""
    entry = ctx.game.ruleset.ring_entry
    if entry is not RingEntry.IMMEDIATE:
        raise NotImplementedError(f"{entry.name} Ring entry is not implemented")
    card = ctx.card
    if not may_join(ctx.game, card.owner, card):
        return []
    question = f"Put {card.name} into play?"
    return [Ask(card.owner, question, TRAIT_ENTRY, subjects=(card.id,), source_id=card.id)]


def register_trait_entry(
    printed_id: str,
    event_type: type,
    guard: Callable[[TriggerContext], bool],
    *,
    ruleset: RulesetNames = None,
) -> None:
    """Register ``printed_id``'s "Play after X" trait: from hand, when ``event_type`` fires and
    ``guard`` holds, its owner is asked whether to put it into play.

    The CR's Ring rule: the card may enter immediately after its condition is fulfilled, this may
    not be delayed, and the condition may be fulfilled more than once. So the question is asked
    each time the event fires with the guard holding, and declining leaves the card in hand for
    the next time.

    Parameters
    ----------
    printed_id : str
        The card's printed id.
    event_type : type
        The event whose resolution the text names.
    guard : callable
        Maps the trigger context to whether this firing fulfills the condition.
    ruleset : str or tuple of str, optional
        The name of each ruleset the trait is in force under, for a card whose text differs
        between arcs. Default None, for a text every arc reads.
    """

    def entry(ctx: TriggerContext) -> list[Effect]:
        return _offer_entry(ctx) if guard(ctx) else []

    on(event_type, printed_id, where=(CardLocation.HAND,), ruleset=ruleset)(entry)


def register_condition_entry(
    printed_id: str, condition: WatchedCondition, *, ruleset: RulesetNames = None
) -> None:
    """Register ``printed_id``'s "Play if X" trait: from hand, each time ``condition`` becomes true,
    its owner is asked whether to put it into play.

    The CR's Ring rule, as for :func:`~.register_trait_entry`: the card may enter immediately after
    the condition is fulfilled, and the condition is fulfilled again by each new occurrence. A
    condition that already holds as the card arrives in hand is fulfilled by the arrival. The
    condition is a continuous check, so the offer is made only while it still holds: one whose
    condition another Ring's entry broke first offers nothing.

    Parameters
    ----------
    printed_id : str
        The card's printed id.
    condition : callable
        Maps ``(game, card)`` to whether the condition holds for that copy right now.
    ruleset : str or tuple of str, optional
        The name of each ruleset the trait is in force under, for a card whose text differs
        between arcs. Default None, for a text every arc reads.
    """

    def offer_while_it_holds(ctx: TriggerContext) -> list[Effect]:
        return _offer_entry(ctx) if condition(ctx.game, ctx.card) else []

    watch(
        printed_id,
        key=CONDITION_ENTRY,
        condition=condition,
        reaction=offer_while_it_holds,
        where=(CardLocation.HAND,),
        ruleset=ruleset,
    )


def resolved_favor_actions(at_least: int) -> Callable[[TriggerContext], bool]:
    """The guard for "Play after you resolve ``at_least`` or more Favor actions in one turn": the
    :class:`~.ActionResolved` firing is the owner's Favor action, and it brings the owner's count
    this turn to ``at_least``."""

    def guard(ctx: TriggerContext) -> bool:
        event = ctx.event
        if not isinstance(event, ActionResolved) or not event.favor:
            return False
        owner = ctx.card.owner
        return event.seat is owner and favor_actions_this_turn(ctx.game, owner) >= at_least

    return guard


def enemy_units_ever_present(event: BattleResolved, seat: PlayerId) -> bool:
    """Whether "any enemy units were ever at its battlefield" holds for ``seat``: a Personality
    of another seat's is on the battle's presence record."""
    return any(owner is not seat for owner, _ in event.ever_present)


def register_event_entry(
    printed_id: str,
    *,
    timing: ActionTiming = ActionTiming.OPEN,
    ability_keywords: frozenset[str] = frozenset(),
    ruleset: RulesetNames = None,
) -> None:
    """Register ``printed_id``'s "put this Event into play" action, taken from the Province it
    sits face-up in.

    Step F does not discard the card afterward because it is no longer where it was played from
    (CR, Action Sequence). The Province it vacates refills when the board settles, like any other.

    Parameters
    ----------
    printed_id : str
        The Event's printed id.
    timing : ActionTiming, optional
        The designator the entry is taken under. Default ``OPEN``, which most Events print.
    ability_keywords : frozenset of str, optional
        The ability keywords the entry prints, as in "Political Open". Default empty.
    ruleset : str or tuple of str, optional
        The ruleset the entry is in force under, for an Event whose text one arc rewrote. Default
        None, every arc.
    """

    def targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
        return [source.id] if may_join(game, source.owner, source) else []

    def effects(
        game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
    ) -> list[Effect]:
        return [PutIntoPlay(source.id)]

    register_ability(
        printed_id,
        Ability(
            timings=(timing,),
            label=f"{timing.name.capitalize()}: Put this Event into play",
            cost=no_cost,
            targets=targets,
            effects=effects,
            hits_every_target=True,
            located_at=(CardLocation.PROVINCE,),
            keywords=ability_keywords,
            ruleset=ruleset,
        ),
    )


def register_yu(
    printed_id: str,
    effects: Callable[[TriggerContext], list[Effect]],
    *,
    ruleset: RulesetNames = None,
) -> None:
    """Register ``printed_id``'s Yu trait: "Before a card with the Yu trait is destroyed by another
    player's action during battle, or during resolution, resolve the Yu effect" (ShE datasheet, The
    Yu Trait).

    The trait answers the :class:`~.Destroying` that names its own card, while the card still
    stands. A destruction a negation will stop raises no Yu, since "the negation/substitution will
    always occur first", and that includes a negation another trait granted after the destruction
    was announced. The Yu is not optional: ``effects`` returns nothing only where the Yu cannot be
    resolved, a targeted one with no target. A targeted Yu reaches the dying card's battlefield,
    the event's ``location``, unless its text says otherwise.

    Parameters
    ----------
    printed_id : str
        The card's printed id.
    effects : callable
        Maps the trigger context to the Yu effect.
    ruleset : str or tuple of str, optional
        The name of each ruleset the trait is in force under. Default None, for every arc.

    Raises
    ------
    ValueError
        If ``printed_id`` already has a Yu, since the choice a :class:`YuWidening` offers is keyed
        by the card.
    """

    label = trait_opening("Yu:")
    on(Destroying, printed_id, ruleset=ruleset, label=label)(
        _yu(effects, label, f"{printed_id}_yu_chosen")
    )


def register_granted_yu(
    printed_id: str,
    reaches: Reach,
    effects: Callable[[TriggerContext], list[Effect]],
    *,
    ruleset: RulesetNames = None,
) -> None:
    """Register the Yu trait ``printed_id`` gives the cards ``reaches`` names, as "Your Followers
    and Personalities at this battlefield have, 'Yu: ...'" reads, or, with
    :func:`~yasuki_core.engine.rules.triggers.given_by_effect`, the cards its effects gave it, as
    "give a target Personality, 'Yu: ...'" reads. Each reached card resolves it as its own Yu,
    under the conditions :func:`register_yu` states, with ``effects`` handed the reached card as the
    context card.

    Parameters
    ----------
    printed_id : str
        The granting card's printed id.
    reaches : callable
        Maps ``(game, granting card, card)`` to whether the grant gives ``card`` the Yu now.
    effects : callable
        Maps the trigger context to the Yu effect.
    ruleset : str or tuple of str, optional
        The name of each ruleset the grant is in force under. Default None, for every arc.

    Raises
    ------
    ValueError
        If ``printed_id`` already grants a Yu, since the choice a :class:`YuWidening` offers is
        keyed by the granting card.
    """
    label = _granted_yu_label(printed_id)
    granted_trigger(Destroying, printed_id, reaches=reaches, label=label, ruleset=ruleset)(
        _yu(effects, label, f"{printed_id}_granted_yu_chosen")
    )


class YuWidening(NamedTuple):
    """A card's text letting a Yu resolve though its controller's own action destroyed the card, as
    "Your cards' Yu effects trigger even when destroyed by your actions" reads. It replaces only
    "another player's": the destruction still has to come during battle (ShE datasheet, The Yu
    Trait).

    Attributes
    ----------
    covers : callable
        Maps ``(game, widening card, card)`` to whether the text reaches ``card``'s Yu now.
    chosen : bool
        Whether the controller chooses each time, as "you may choose to have the trait trigger
        even if your action destroyed it" reads, rather than the Yu always resolving.
    """

    covers: Reach
    chosen: bool


YU_WIDENINGS: HandlerRegistry[YuWidening] = HandlerRegistry(
    "Yu widenings", "already widens when a Yu resolves"
)
register_yu_widening = YU_WIDENINGS.make_register()


# The Yu a granting card's text quotes, as in 'have, "Yu: Gain 1 Honor."'.
_QUOTED_YU = re.compile(r'"(Yu:[^"]*)"')


def _granted_yu_label(printed_id: str) -> TriggerLabel:
    """A label reading the Yu that the granting card ``printed_id`` quotes, off any copy on the
    table, since an effect's grant outlasts a Strategy discarded once it resolved."""

    def label(game: GameState, card: L5RCard) -> str:
        source = next(
            (held for held in game.table.cards_by_id.values() if held.printed_id == printed_id),
            None,
        )
        quoted = (
            None if source is None else _QUOTED_YU.search(strip_markup(source.active_face.text))
        )
        return quoted.group(1) if quoted is not None else f"{card.name}'s Yu"

    return label


def _yu(
    effects: Callable[[TriggerContext], list[Effect]], label: TriggerLabel, resolver: str
) -> Trigger:
    """The Yu trigger running ``effects`` where the datasheet's conditions hold, or asking its
    controller first where a card lets them choose to resolve it. ``resolver`` names the choice
    that resolves it on a yes."""

    def yu(ctx: TriggerContext) -> list[Effect]:
        match _yu_resolution(ctx):
            case _YuResolution.RESOLVES:
                return effects(ctx)
            case _YuResolution.CHOSEN:
                if not effects(ctx):
                    return []
                card = ctx.card
                question = (
                    f'Your action is destroying {card.name}. Resolve its "{label(ctx.game, card)}"?'
                )
                seat = controller_of(ctx.game.table, card)
                return [Ask(seat, question, resolver, subjects=(card.id,), source_id=card.id)]
            case _YuResolution.NONE:
                return []

    @choice_resolver(resolver)
    def resolve_chosen(
        game: GameState,
        node: ResolvingNode | None,
        source_id: str,
        chosen: tuple[str, ...],
        seat: PlayerId,
    ) -> list[Effect]:
        if not chosen:
            return []
        card = game.table.cards_by_id[source_id]
        return effects(TriggerContext(game, card, _announced_destroying(game, source_id)))

    return yu


class _YuResolution(Enum):
    RESOLVES = "resolves"
    CHOSEN = "chosen"
    NONE = "none"


def _yu_resolution(ctx: TriggerContext) -> _YuResolution:
    """Whether the Yu resolves, waits on its controller's choice, or does not resolve at all."""
    event = ctx.event
    if event.card_id != ctx.card.id:
        return _YuResolution.NONE
    resolution = _by_cause(ctx)
    if resolution is _YuResolution.NONE:
        return resolution
    negated = would_negate(ctx.game, Destroy(event.card_id, event.cause), Provenance(), [])
    return _YuResolution.NONE if negated else resolution


def _by_cause(ctx: TriggerContext) -> _YuResolution:
    """What the destruction's cause makes of the Yu, before any negation is read: battle resolution
    and another player's action in battle resolve it, and the controller's own action in battle
    does where a card in play widens it."""
    cause = ctx.event.cause
    if cause is Rulebook.BATTLE_RESOLUTION:
        return _YuResolution.RESOLVES
    if not isinstance(cause, PlayerId) or not _in_battle(ctx.game):
        return _YuResolution.NONE
    if cause is not ctx.event.controller:
        return _YuResolution.RESOLVES
    widenings = [
        widening
        for source in ctx.game.table.battlefield.cards
        if (widening := YU_WIDENINGS.get(source.printed_id, ruleset_name=ctx.game.ruleset.name))
        is not None
        and widening.covers(ctx.game, source, ctx.card)
    ]
    if any(not widening.chosen for widening in widenings):
        return _YuResolution.RESOLVES
    return _YuResolution.CHOSEN if widenings else _YuResolution.NONE


def _announced_destroying(game: GameState, card_id: str) -> Destroying:
    """The latest announcement that ``card_id`` is about to be destroyed."""
    return next(
        event
        for event in reversed(game.turn_events)
        if isinstance(event, Destroying) and event.card_id == card_id
    )


def _in_battle(game: GameState) -> bool:
    return game.attack is not None and game.attack.current is not None


# The choice of which Terrain a Terrain entering play destroys, when more than one is there.
TERRAIN_ENTRY = "terrain_entry"


def _terrain_enters(game: GameState, source_id: str, destroyed: tuple[str, ...]) -> list[Effect]:
    """Destroy ``destroyed``, then put ``source_id`` into play at the battlefield being fought."""
    attack = game.attack
    assert attack is not None and attack.current is not None
    owner = game.table.cards_by_id[source_id].owner
    return [
        *(Destroy(card_id, cause=owner) for card_id in destroyed),
        PutIntoPlay(source_id, battlefield=attack.current),
    ]


@choice_resolver(TERRAIN_ENTRY, prompt="Choose a Terrain to destroy")
def _resolve_terrain_entry(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    return _terrain_enters(game, source_id, destroyed=chosen)


def _terrain_entry_targets(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    attack = game.attack
    if attack is None or attack.current is None:
        return []
    return [source.id] if may_join(game, source.owner, source) else []


def _terrain_entry_effects(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    attack = game.attack
    assert attack is not None and attack.current is not None
    standing = tuple(card.id for card in terrains_at(game, attack.current))
    if len(standing) > 1:
        return [
            Choose(
                seat=source.owner,
                candidates=standing,
                minimum=1,
                maximum=1,
                resolver=TERRAIN_ENTRY,
                source_id=source.id,
            )
        ]
    return _terrain_enters(game, source.id, destroyed=standing)


def terrain_entry(
    *,
    timings: tuple[ActionTiming, ...],
    ability_keywords: frozenset[str],
    ruleset: RulesetNames,
) -> Ability:
    """The ability "Battle: Destroy a Terrain (if able). Put this Terrain into play." on the
    Terrain it puts into play.

    Taken from hand during a battle. Its Terrain enters play at the current battlefield, standing
    in no unit there (CR, Terrain). The Terrain it destroys is its owner's pick when there is more
    than one to pick from, and none is no obstacle, since the destruction is only "if able".
    "A Terrain" is read as one at the current battlefield. Every Terrain is discarded when its own
    battle ends, so no other battlefield holds one.

    Parameters
    ----------
    timings : tuple of ActionTiming
        The designators the entry is taken under, as in "Battle/Engage".
    ability_keywords : frozenset of str
        The ability keywords the entry prints, as in "Political Terrain Battle".
    ruleset : str or tuple of str, optional
        The name of each ruleset the entry is in force under. None is every arc.
    """
    return Ability(
        timings=timings,
        cost=no_cost,
        targets=_terrain_entry_targets,
        effects=_terrain_entry_effects,
        hits_every_target=True,
        located_at=(CardLocation.HAND,),
        keywords=ability_keywords,
        ruleset=ruleset,
    )


def register_terrain(
    printed_id: str,
    *,
    timings: tuple[ActionTiming, ...] = (ActionTiming.BATTLE,),
    ability_keywords: frozenset[str] = frozenset(),
    ruleset: RulesetNames = None,
) -> None:
    """Register :func:`terrain_entry` as the ability ``printed_id`` prints.

    Parameters
    ----------
    printed_id : str
        The Terrain's printed id.
    timings : tuple of ActionTiming, optional
        The designators the entry is taken under, as in "Battle/Engage". Default ``BATTLE``.
    ability_keywords : frozenset of str, optional
        The ability keywords the entry prints, as in "Political Terrain Battle". Default empty.
    ruleset : str or tuple of str, optional
        The name of each ruleset the entry is in force under. Default None, for every arc.
    """
    register_ability(
        printed_id,
        terrain_entry(timings=timings, ability_keywords=ability_keywords, ruleset=ruleset),
    )


def plus_one_gp_this_turn(
    game: GameState, node: ActionNode, source: L5RCard, target: L5RCard
) -> list[Effect]:
    return [
        GrantModifier(source.id, target.id, Stat.GOLD_PRODUCTION, 1, Duration.UNTIL_END_OF_TURN)
    ]


def one_wealth(game: GameState, source: L5RCard, amount: int) -> list[Effect]:
    return [AdjustCounter(source.id, WEALTH, 1)]


def declarable_gold(game: GameState, source: L5RCard, ability_key: str | None = None) -> int:
    """The largest amount ``source``'s controller can declare for the variable Gold cost of the
    ability ``ability_key`` names: what they can raise plus what their discount on it takes off.

    The declared amount is what the action reads, and a discount lowers only what is paid for it.
    The CR's own variable costs read the same way: Recruit matches the Gold Cost against the amount
    declared and charges the off-clan 2 Gold on top of it (CR, Recruit).
    """
    seat = controller_of(game.table, source)
    return reachable_gold(game, seat) + _unspent_discount(game, source, ability_key)


def _unspent_discount(game: GameState, source: L5RCard, ability_key: str | None) -> int:
    """The most the ability's discount could take off its variable amount: all of it, as though
    nothing else in the action had spent any. The cost's pricing trims what the seat cannot pay."""
    ability = ability_for(game, source, ability_key)
    if ability is None:
        return 0
    return unspent_action_discount(game, ability.purchase(game, source, plays_card=False))


def ask_who_loses_honor(game: GameState, seat: PlayerId, amount: int, source_id: str) -> AskOption:
    """The question "a target player loses N Honor" prints: name the player, the acting seat's
    call.

    Parameters
    ----------
    game : GameState
        The game, for the seats it may name.
    seat : PlayerId
        The seat naming the player.
    amount : int
        The N the card prints.
    source_id : str
        The card asking, carried to the resolver.
    """
    return AskOption(
        seat,
        tuple(info.name for info in game.table.seats.values()),
        f"Who loses {amount} Honor?",
        "honor_loss_player",
        source_id,
        resolver_context=(str(amount),),
    )


@choice_resolver("honor_loss_player")
def _resolve_honor_loss_player(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    named = seat_named(game, chosen[0])
    return [GainHonor(named, -int(resolver_context[0]), source_id=source_id)]


def ask_whose_honor_moves(
    game: GameState, seat: PlayerId, amount: int, source_id: str
) -> AskOption:
    """The question "a target player gains or loses N Honor" prints: name the player, then the
    direction, both the acting seat's call.

    Parameters
    ----------
    game : GameState
        The game, for the seats it may name.
    seat : PlayerId
        The seat answering both questions.
    amount : int
        The N the card prints.
    source_id : str
        The card asking, carried to the resolvers.
    """
    return AskOption(
        seat,
        tuple(info.name for info in game.table.seats.values()),
        "Whose Honor moves?",
        "honor_swing_player",
        source_id,
        resolver_context=(str(amount),),
    )


@choice_resolver("honor_swing_player")
def _resolve_honor_swing_player(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    named = chosen[0]
    picked = seat_named(game, named)
    amount = int(resolver_context[0])
    return [
        AskOption(
            seat,
            (f"Gain {amount} Honor", f"Lose {amount} Honor"),
            f"Does {named} gain or lose {amount} Honor?",
            "honor_swing",
            source_id,
            resolver_context=(picked.name, str(amount)),
        )
    ]


@choice_resolver("honor_swing")
def _resolve_honor_swing(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    moved = PlayerId[resolver_context[0]]
    amount = int(resolver_context[1])
    delta = amount if chosen[0].startswith("Gain") else -amount
    return [GainHonor(moved, delta, source_id=source_id)]
