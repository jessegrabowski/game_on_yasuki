import collections
from typing import NamedTuple, cast, overload
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace

from yasuki_core.engine.registrar import RulesetNames
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.vocabulary.game_events import (
    ActionResolved,
    CardDiscarded,
    ConditionFulfilled,
    Destroyed,
    Destroying,
    Impending,
    EnteredPlay,
    GameEvent,
    HiddenCardsShown,
    NextTime,
    names_both_edges,
    opens_a_window,
)
from yasuki_core.engine.rules.vocabulary.decisions import (
    CHOICE_PICKS,
    CHOICE_PROMPTS,
    ChooseNextTrigger,
)
from yasuki_core.engine.rules.effects import (
    ApplyEffects,
    DelayedEffect,
    Attributed,
    InterruptingEffect,
    Effect,
    Negated,
    Simultaneously,
    To,
)
from yasuki_core.engine.rules import state_based_actions
from yasuki_core.engine.rules.negation import negate_committed, spend_once, would_negate
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.turn.structure import END_OF_TURN, Moment
from yasuki_core.engine.rules.stats.ongoing_grants import grant_applies
from yasuki_core.engine.rules.vocabulary.modifiers import (
    AbilityGrant,
    CompassionGrant,
    StatChangeNegation,
    ConditionalModifier,
    Duration,
    Lifetime,
    LobbyModifier,
    Minimum,
    Modifier,
    Negation,
    Ongoing,
    SeatAbilityGrant,
)
from yasuki_core.engine.rules.vocabulary.actions import Action
from yasuki_core.engine.rules.vocabulary.locations import CardLocation
from yasuki_core.engine.rules.vocabulary.segments import Boundary
from yasuki_core.engine.rules.vocabulary.work import (
    ActionNode,
    ActionRecord,
    BattleResolutionNode,
    BattleResolutionRecord,
    EffectNode,
    EffectsNode,
    OccurrenceNode,
    Provenance,
    Walk,
    ResolvingNode,
)
from yasuki_core.ruleset import in_force
from yasuki_core.engine.table import ZoneKey, ZoneRole
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import PersonalityPrint
from yasuki_core.game_pieces.counters import Counter
from yasuki_core.game_pieces.text_split import split_text_box

# A sanity bound on both fixpoint walks: a converging cascade drains in a handful of events, and
# the state-based actions settle in a handful of rounds, so far more than this means a trigger
# re-emits an event that re-fires it or a rule demands what does not satisfy it: a bug, raised
# loudly.
_MAX_CASCADE = 1000

# The tail of the current walk, kept only to describe a cascade that fails to converge. Module-level
# and bounded rather than carried on GameState: the history is derived (replay regenerates it), and
# GameState compares by field, so storing it there would drag traces into every replay-equality
# assertion. A deque of this size holds several cycles of any loop a human would need to read.
_TRACE_LIMIT = 60
_trace: collections.deque[str] = collections.deque(maxlen=_TRACE_LIMIT)


@dataclass(frozen=True, slots=True)
class TriggerContext:
    """What a trigger reads: the live game, the card whose trigger is firing, and the event. A
    rulebook trigger has no card of its own and reads the card the event names instead."""

    game: GameState
    card: L5RCard
    event: GameEvent
    _frames: "Sequence[_Frame]" = ()

    @property
    def path(self) -> tuple[ActionNode | BattleResolutionNode | EffectsNode | OccurrenceNode, ...]:
        """The open path of the resolution tree down to the occurrence the event belongs to,
        outermost first. The actions and the battle resolution still resolving come first, then
        the frames of the walk. Each node holds what has resolved beneath it apart from the node
        that follows it on the path, so the walk stands once, as its frames, and not again within
        its action. Effects handed to the work stack to resolve apart begin a walk of their own,
        so they show the action and not the walk that handed them over. Empty for a trigger asked
        outside a walk, an action and a battle resolution."""
        resolving = (_standing_node(record, walking=self._frames) for record in self.game.resolving)
        return (*resolving, *(_node(frame) for frame in self._frames))

    @property
    def action(self) -> ActionNode | None:
        """The action now resolving, which the event happened under, with everything that has
        resolved beneath it so far. Inside an Interrupt step or a Response Step it is the action
        taken there and not the one it answers. None once the action has ended, or outside any,
        as during a battle's resolution."""
        resolving = self.game.resolving
        if not resolving or not isinstance(resolving[-1], ActionRecord):
            return None
        return _action_node(resolving[-1], walking=None)


Trigger = Callable[[TriggerContext], list[Effect]]


class Registration(NamedTuple):
    """A trigger as registered.

    Attributes
    ----------
    trigger : callable
        What runs when the event fires.
    ruleset : str, tuple of str, or None
        Each ruleset the trigger is read under, or None for every arc.
    boundary : Boundary or None
        The edge of its own step the trigger answers, for an event announced at each of them. None
        for an event with one firing.
    """

    trigger: Trigger
    ruleset: RulesetNames
    boundary: Boundary | None = None


# How a client names a trigger waiting to fire: maps (game, the card it fires on) to its label.
TriggerLabel = Callable[[GameState, L5RCard], str]


def printed_trait(game: GameState, card: L5RCard) -> str:
    """``card``'s printed trait when it prints exactly one, and otherwise "<name>'s triggered
    ability"."""
    traits = split_text_box(card.active_face.text).traits
    return traits[0] if len(traits) == 1 else f"{card.name}'s triggered ability"


def trait_opening(prefix: str) -> TriggerLabel:
    """A label reading the printed trait that opens with ``prefix``, as "Yu:" or "Invest"."""

    def label(game: GameState, card: L5RCard) -> str:
        traits = split_text_box(card.active_face.text).traits
        return next(
            (trait for trait in traits if trait.startswith(prefix)), printed_trait(game, card)
        )

    return label


# trigger -> how the active player is told its name. Filled as triggers are registered.
_LABELS: dict[Trigger, TriggerLabel] = {}


def trigger_label(game: GameState, card: L5RCard, trigger: Trigger) -> str:
    """``trigger``'s name for the active player as it fires on ``card``: its registered label, or
    the card's printed trait."""
    return _LABELS.get(trigger, printed_trait)(game, card)


# event type -> where the card must be -> printed id -> its registrations. Populated by the @on
# decorators below, on import, and grouped by printed id so collection is a lookup rather than a
# rebuild per event. A zone nothing registers for is never walked, so a hand is read only for an
# event some card in hand answers.
_TRIGGERS: dict[type, dict[CardLocation, dict[str, list[Registration]]]] = {}


def on(
    event_type: type,
    printed_id: str,
    *,
    where: tuple[CardLocation, ...] = (CardLocation.BATTLEFIELD,),
    ruleset: RulesetNames = None,
    boundary: Boundary | None = None,
    label: TriggerLabel = printed_trait,
) -> Callable[[Trigger], Trigger]:
    """Register the decorated function as ``printed_id``'s trigger for ``event_type``.

    Parameters
    ----------
    event_type : type
        The event the trigger answers.
    printed_id : str
        The card's printed id.
    where : tuple of :class:`~yasuki_core.engine.rules.vocabulary.locations.CardLocation`, optional
        Where the card must be for the trigger to fire. A card in hand answers only when its
        registration says so, as a Ring whose text reads "Play after X" does. Default the
        battlefield alone.
    ruleset : str or tuple of str, optional
        The name of each ruleset the trigger is in force under, for a card whose text differs
        between arcs. Default None, for a text every arc reads.
    boundary : :class:`~yasuki_core.engine.rules.vocabulary.segments.Boundary`, optional
        Which edge of its own step the trigger answers. Required for an event announced at both
        edges, and refused for an event announced once.
    label : callable, optional
        Maps ``(game, card)`` to the trigger's name for the active player. Default the card's
        printed trait.

    Raises
    ------
    ValueError
        If ``event_type`` is announced at both edges of its step and no ``boundary`` names which one
        the trigger answers, or if it is announced once and a ``boundary`` is given anyway.
    """

    if event_type is ConditionFulfilled:
        raise ValueError("a watched condition is answered by its own watch; register one instead")
    if names_both_edges(event_type) and boundary is None:
        raise ValueError(f"{event_type.__name__} fires at both edges; name the boundary answered")
    if boundary is not None and not names_both_edges(event_type):
        raise ValueError(f"{event_type.__name__} fires once and has no boundary to answer")

    def register(trigger: Trigger) -> Trigger:
        _LABELS[trigger] = label
        by_zone = _TRIGGERS.setdefault(event_type, {})
        registered = Registration(trigger, ruleset, boundary)
        for location in where:
            by_zone.setdefault(location, {}).setdefault(printed_id, []).append(registered)
        return trigger

    return register


# Whether a granting card's text reaches a card: maps (game, granting card, card) to whether the
# card has the trigger the text gives right now.
Reach = Callable[[GameState, L5RCard, L5RCard], bool]


def given_by_effect(game: GameState, source: L5RCard, card: L5RCard) -> bool:
    """Whether an effect of ``source`` has given ``card`` its trigger, as "give a target
    Personality, 'Yu: ...'" does: a :class:`~.AbilityGrant` from ``source`` naming ``card``, still
    in force. The grant outlasts its source, so a Strategy discarded once it resolved still gives
    the trigger."""
    return any(
        isinstance(recorded, AbilityGrant)
        and recorded.source_id == source.id
        and recorded.target_id == card.id
        and grant_applies(game, recorded)
        for recorded in game.ongoing
    )


class GrantedTrigger(NamedTuple):
    """A trigger one card gives others, as registered: "Your Followers at this battlefield have,
    'Yu: ...'".

    Attributes
    ----------
    reaches : callable
        Maps ``(game, granting card, card)`` to whether the grant gives ``card`` the trigger now.
    trigger : callable
        What runs when the event fires, with the reached card as its context card.
    ruleset : str, tuple of str, or None
        Each ruleset the grant is read under, or None for every arc.
    """

    reaches: Reach
    trigger: Trigger
    ruleset: RulesetNames


# event type -> the granting card's printed id -> the triggers it gives. A granting card answers
# from the battlefield, and a granted trigger answers only events naming the card it is given.
_GRANTED_TRIGGERS: dict[type, dict[str, list[GrantedTrigger]]] = {}


def granted_trigger(
    event_type: type,
    printed_id: str,
    *,
    reaches: Reach,
    label: TriggerLabel,
    ruleset: RulesetNames = None,
) -> Callable[[Trigger], Trigger]:
    """Register the decorated function as a trigger ``printed_id`` gives every card ``reaches``
    names while the granting card is in play, answering the events that name the reached card, as
    "Yu: ..." and "after this card is destroyed" do. The reached card fires it as its own trait, so
    the active player orders it among that card's triggers.

    Parameters
    ----------
    event_type : type
        The event the trigger answers.
    printed_id : str
        The granting card's printed id.
    reaches : callable
        Maps ``(game, granting card, card)`` to whether the grant gives ``card`` the trigger now.
    label : callable
        Maps ``(game, card)`` to the trigger's name for the active player.
    ruleset : str or tuple of str, optional
        The name of each ruleset the grant is in force under. Default None, for every arc.
    """

    def register(trigger: Trigger) -> Trigger:
        _LABELS[trigger] = label
        granted = GrantedTrigger(reaches, trigger, ruleset)
        _GRANTED_TRIGGERS.setdefault(event_type, {}).setdefault(printed_id, []).append(granted)
        return trigger

    return register


# What a card watches the board for: "If X ever happens" and "Play if X" name a state, not an
# event.
WatchedCondition = Callable[[GameState, L5RCard], bool]


class Watch(NamedTuple):
    """A condition a card watches the board for, as registered.

    Attributes
    ----------
    key : str
        Names the watch among the card's others, so each is remembered and announced apart.
    condition : callable
        Maps ``(game, card)`` to whether the condition holds for that copy right now.
    reaction : callable
        The trigger run when the condition becomes true.
    where : tuple of :class:`~yasuki_core.engine.rules.vocabulary.locations.CardLocation`
        Where the card must be for the watch to be read.
    ruleset : str, tuple of str, or None
        Each ruleset the watch is read under, or None for every arc.
    """

    key: str
    condition: WatchedCondition
    reaction: Trigger
    where: tuple[CardLocation, ...]
    ruleset: RulesetNames


# printed id -> the conditions a copy of it watches. Read each time the board settles.
_WATCHES: dict[str, list[Watch]] = {}


def watch(
    printed_id: str,
    *,
    key: str,
    condition: WatchedCondition,
    reaction: Trigger,
    where: tuple[CardLocation, ...] = (CardLocation.HAND,),
    ruleset: RulesetNames = None,
) -> None:
    """Run ``reaction`` for a copy of ``printed_id`` each time ``condition`` becomes true while the
    copy is where ``where`` names, the way a triggered trait answers an event (CR, "If" Triggers).

    The condition becoming true is announced as :class:`~.ConditionFulfilled` in the cascade that
    made it so, so the reaction runs where any other triggered trait would. A copy arriving where
    the watch looks while the condition already holds is a new occurrence and is announced too.

    Parameters
    ----------
    printed_id : str
        The card's printed id.
    key : str
        Names the watch among the card's others.
    condition : callable
        Maps ``(game, card)`` to whether the condition holds for that copy right now.
    reaction : callable
        The trigger run when the condition becomes true, handed the announcement as its event.
    where : tuple of :class:`~yasuki_core.engine.rules.vocabulary.locations.CardLocation`, optional
        Where the copy must be for the watch to be read. Default the hand alone.
    ruleset : str or tuple of str, optional
        The name of each ruleset the watch is in force under, for a card whose text differs
        between arcs. Default None, for a text every arc reads.
    """
    _WATCHES.setdefault(printed_id, []).append(Watch(key, condition, reaction, where, ruleset))


# event type -> triggers the rulebook itself takes, after every card's. A rulebook effect that
# follows an occurrence, such as the Honor loss after a dishonorable Personality dies, is a trigger
# with no card behind it, and it fires on the card the event names.
_RULEBOOK_TRIGGERS: dict[type, list[Trigger]] = {}


def rulebook_trigger(
    event_type: type, *, label: TriggerLabel = printed_trait
) -> Callable[[Trigger], Trigger]:
    """Register the decorated function as a rulebook trigger for ``event_type``, fired after the
    card triggers for the same event with the card the event names as its context card, and named
    to the active player by ``label``."""

    def register(trigger: Trigger) -> Trigger:
        _LABELS[trigger] = label
        _RULEBOOK_TRIGGERS.setdefault(event_type, []).append(trigger)
        return trigger

    return register


# A choice resolver turns the ids a Choose collected into the effects the choice produces, given the
# seat that answered. Keyed by a string so a paused ChooseCards names its resolver, keeping the
# pending decision replay-stable (a stored closure would not rebuild to an equal object).
# A resolver takes the board, the card that asked, what was picked, and the seat that picked it. A
# choice raised with ``resolver_context``, one step of a card that asks two questions in a row,
# passes that too, by keyword; a resolver only declares the parameter if its card supplies one.
Resolver = Callable[..., list[Effect]]
CHOICE_RESOLVERS: dict[str, Resolver] = {}


def choice_resolver(
    key: str, *, prompt: str | None = None, pick: str | None = None
) -> Callable[[Resolver], Resolver]:
    """Register the decorated function as the choice resolver named ``key``.

    Parameters
    ----------
    key : str
        The name a :class:`~yasuki_core.engine.rules.effects.Choose` uses to reach this resolver.
    prompt : str, optional
        Fixed wording to ask the seat with. It ignores what they have picked so far, so a line that
        must track the selection belongs in a ``DecisionRequest.prompt`` override instead. A choice
        with no registered wording falls back to a generic line naming only how many cards it
        wants. Default None.
    pick : str, optional
        What picking one card does, as "Put on the bottom of your deck", for a client to offer on
        the card itself. Default None, which offers "Choose".
    """

    def register(resolver: Resolver) -> Resolver:
        if key in CHOICE_RESOLVERS:
            raise ValueError(f"{key} already has a choice resolver")
        CHOICE_RESOLVERS[key] = resolver
        if prompt is not None:
            CHOICE_PROMPTS[key] = prompt
        if pick is not None:
            CHOICE_PICKS[key] = pick
        return resolver

    return register


def resolving_node(game: GameState) -> ResolvingNode | None:
    """The action or the battle resolution now resolving, as its node of the resolution tree with
    everything that has resolved beneath it so far. Inside an Interrupt step or a Response Step it
    is the action taken there, whose :attr:`~.ActionNode.answers` is the one it answers. None where
    neither is resolving, as at a turn's end or in a duel, which the tree does not hold.

    A walk that is stepping belongs to this node, since an action taken under another finishes
    before the outer one's walk goes on.
    """
    resolving = game.resolving
    if not resolving:
        return None
    record = resolving[-1]
    node = _standing_node(record, walking=None)
    if isinstance(node, ActionNode) and record is not game.action_record:
        return replace(node, answers=step_answers(game))
    return node


def resolving_action(game: GameState) -> ActionNode:
    """The action now resolving, as :func:`resolving_node` gives it. Raise ``RuntimeError`` where
    no action is, since an ability or an Interrupt resolves only under the action that took it."""
    node = resolving_node(game)
    if not isinstance(node, ActionNode):
        raise RuntimeError("an ability or an Interrupt resolves only under the action that took it")
    return node


def answered_action(game: GameState) -> ActionNode:
    """The action last taken outside a step, which an Interrupt or a Response answers, as its node
    of the resolution tree with everything that has resolved beneath it so far."""
    return _action_node(game.action_record, walking=None)


def step_answers(game: GameState) -> ActionNode | None:
    """What an action taken in an Interrupt step or a Response Step answers, as
    :func:`answered_action` gives it, or None where no action has been taken for it to answer."""
    return None if game.action_record.action is None else answered_action(game)


def resolve_choice(
    game: GameState,
    resolver: str,
    source_id: str | None,
    chosen: tuple[str, ...],
    seat: PlayerId,
    resolver_context: tuple[str, ...] = (),
) -> list[Effect]:
    """The effects the choice resolver ``resolver`` makes of ``chosen``, handed the node
    :func:`resolving_node` gives. The context is passed only when the choice carries one, so a
    resolver whose card asks a single question never declares a parameter it would not read."""
    context = {"resolver_context": resolver_context} if resolver_context else {}
    node = resolving_node(game)
    return CHOICE_RESOLVERS[resolver](game, node, source_id, chosen, seat, **context)


def at_cap(card: L5RCard, counter: Counter, cap: int) -> bool:
    """Whether ``card`` already holds ``cap`` or more of ``counter``, a shared trigger guard."""
    return card.counters.get(counter.key, 0) >= cap


def caused_by(ctx: TriggerContext, seat: PlayerId) -> bool:
    """Whether ``seat``'s own action caused the event. The "if the action was yours" guard. Reads
    the event's ``cause``. Only meaningful for events that carry one. False when the rulebook or a
    card's trait caused it, since neither is an action."""
    return ctx.event.cause is seat


def raised_by(ctx: TriggerContext) -> EffectsNode | None:
    """The effects on the resolution tree that raised the event ``ctx`` answers, or announced it
    as about to happen. Their ``provenance`` says whether they are an action's own, a triggered
    trait's, a cost's or a rulebook procedure's, and ``card_id`` names the card of a trait that
    returned them. None when no effect raised the event: it was announced on its own, it belongs
    to the occurrence the rules demanded next, or the trigger was asked outside a walk."""
    if len(ctx._frames) < 2:
        return None
    source, occurrence = ctx._frames[-2], ctx._frames[-1]
    if not isinstance(source, _Effects) or not isinstance(occurrence, _Events):
        return None
    if any(event is ctx.event for event in occurrence.followed):
        return None
    return _node(source)


def apply_effect(game: GameState, effect: Effect) -> list[GameEvent]:
    """Commit one effect and return the events it raises, for the fixpoint walk to drain. This is
    the single mutation boundary. Triggers themselves never mutate."""
    return effect.perform(game)


def _departed_subject(game: GameState, event: GameEvent) -> L5RCard | None:
    """The card whose own departure ``event`` announces, once it has left the battlefield.

    A card is already in its discard by the time its destruction is announced, so this is the only
    way "after this card is destroyed" can ever fire.

    Departures only. A card off the battlefield takes no part in anything else that names it.
    A Personality killed by a state-based action as he arrived must not go on to take his
    enter-play trait, which is the whole point of settling those rules before the arrival is
    announced. A *created* card is never here either. It leaves the table outright, taking its
    printed id with it.
    """
    if not isinstance(event, Destroyed | CardDiscarded):
        return None
    card = game.table.cards_by_id.get(event.card_id)
    if card is None or any(held is card for held in game.table.battlefield.cards):
        return None
    return card


def _collect(game: GameState, event: GameEvent) -> list[tuple[L5RCard, Trigger]]:
    """The ``(card, trigger)`` pairs ``event`` fires: the cards' in canonical order, then the
    rulebook's and the delayed effects waiting for it, each on the card the event names. A watched
    condition is answered by its own watch alone."""
    if isinstance(event, ConditionFulfilled):
        return _watch_reactions(game, event)
    firing = [*_card_triggers(game, event), *_granted_triggers(game, event)]
    firing.sort(key=_canonical_order)
    rulebook = _RULEBOOK_TRIGGERS.get(type(event))
    if rulebook:
        subject = _named_subject(game, event)
        if subject is not None:
            firing.extend((subject, trigger) for trigger in rulebook)
    firing.extend(_held_until(game, event))
    return firing


@dataclass(frozen=True, slots=True)
class _Held:
    """A delayed effect waiting for the next time an event names a card, fired as a reaction to
    that event and taken out of ``game.delayed`` as it fires. A value, so a cascade paused with it
    still to fire replays equal."""

    until: NextTime
    effect: Effect

    def __call__(self, ctx: TriggerContext) -> list[Effect]:
        return [self.effect]


def _held_until(game: GameState, event: GameEvent) -> list[tuple[L5RCard, Trigger]]:
    """The delayed effects ``event`` is the occurrence of, each on the card the event names."""
    subject = _named_subject(game, event)
    if subject is None:
        return []
    return [
        (subject, _Held(until, effect))
        for until, effect in game.delayed
        if isinstance(until, NextTime) and until.matches(event)
    ]


def _granted_triggers(game: GameState, event: GameEvent) -> list[tuple[L5RCard, Trigger]]:
    """The triggers the card ``event`` names has been given for ``event``, wherever it now is: by
    the granting cards in play, and by the effects of granting cards that have since left play."""
    by_source = _GRANTED_TRIGGERS.get(type(event))
    if not by_source:
        return []
    subject = _named_subject(game, event)
    if subject is None:
        return []
    granted_here = [
        (subject, granted.trigger)
        for source in game.table.battlefield.cards
        for granted in by_source.get(source.printed_id, ())
        if in_force(granted, ruleset_name=game.ruleset.name)
        and granted.reaches(game, source, subject)
    ]
    return granted_here + [
        (subject, granted.trigger)
        for source in _departed_grantors(game, subject)
        for granted in by_source.get(source.printed_id, ())
        if in_force(granted, ruleset_name=game.ruleset.name) and granted.reaches is given_by_effect
    ]


def _departed_grantors(game: GameState, card: L5RCard) -> list[L5RCard]:
    """The cards off the battlefield whose effects have given ``card`` a grant still in force."""
    grantors = {
        recorded.source_id
        for recorded in game.ongoing
        if isinstance(recorded, AbilityGrant)
        and recorded.target_id == card.id
        and grant_applies(game, recorded)
    }
    if not grantors:
        return []
    grantors.difference_update(held.id for held in game.table.battlefield.cards)
    return [game.table.cards_by_id[source_id] for source_id in grantors]


def _card_triggers(game: GameState, event: GameEvent) -> list[tuple[L5RCard, Trigger]]:
    by_zone = _TRIGGERS.get(type(event))
    if not by_zone:
        return []
    in_play = by_zone.get(CardLocation.BATTLEFIELD, {})
    firing = [
        (card, trigger)
        for card in game.table.battlefield.cards
        for trigger in _read_triggers(game, in_play, card, event)
    ]
    # A departed card answers only for its own leaving, and for nothing that happens after.
    departed = _departed_subject(game, event)
    if departed is not None:
        firing.extend(
            (departed, trigger) for trigger in _read_triggers(game, in_play, departed, event)
        )
    in_hand = by_zone.get(CardLocation.HAND)
    if in_hand:
        firing.extend(
            (card, trigger)
            for seat in game.table.seats
            for card in game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards
            for trigger in _read_triggers(game, in_hand, card, event)
        )
    return firing


def _read_triggers(
    game: GameState, by_card: dict[str, list[Registration]], card: L5RCard, event: GameEvent
) -> list[Trigger]:
    """``card``'s registered triggers that the game's ruleset reads and that answer this firing."""
    return [
        held.trigger
        for held in by_card.get(card.printed_id, ())
        if in_force(held, ruleset_name=game.ruleset.name) and _answers_this_edge(held, event)
    ]


def _answers_this_edge(held: Registration, event: GameEvent) -> bool:
    """Whether ``held`` answers this firing of an event announced at both edges of its own step. A
    registration for one edge is silent at the other."""
    return held.boundary is None or held.boundary is getattr(event, "boundary", None)


def _named_subject(game: GameState, event: GameEvent) -> L5RCard | None:
    """The card ``event`` names, wherever it now is, or None for an event about no card."""
    card_id = getattr(event, "card_id", None)
    return None if card_id is None else game.table.cards_by_id.get(card_id)


def _canonical_order(pair: tuple[L5RCard, Trigger]) -> tuple[str, str]:
    card = pair[0]
    return (card.owner.name if card.owner else "", card.id)


@dataclass(slots=True)
class _Effects:
    """Effects a walk still has to apply, in order, and where they came from. A ``simultaneous``
    frame is a group's, whose events gather in the events frame beneath it. ``announced`` holds what
    has been announced as about to be destroyed and has not yet been: each card by its id and each
    Province by its token. ``card_id``, ``answering``, ``nodes`` and ``before`` build the frame's
    :class:`~.EffectsNode`. ``before`` is a list only between an announcement and the effect it was
    made ahead of."""

    pending: list[Effect]
    provenance: Provenance
    simultaneous: bool = False
    announced: frozenset[str] = frozenset()
    card_id: str | None = None
    answering: GameEvent | None = None
    nodes: list[EffectNode | OccurrenceNode] = field(default_factory=list)
    before: list[OccurrenceNode] | None = None


@dataclass(slots=True)
class _Events:
    """One occurrence's events still to announce, the triggered traits they triggered still to
    fire, each with the event it answers, the trigger the active player named to fire next, the
    events of the occurrence that follows this one, announced once this one has resolved, and
    whether the active player is ordering this occurrence's triggers. ``happened``, ``followed`` and
    ``nodes`` build the frame's :class:`~.OccurrenceNode`. ``following_on`` says the walk has
    reached the occurrence that follows, whose events gather in ``followed``."""

    queue: list[GameEvent]
    firing: list[tuple[L5RCard, Trigger, GameEvent]] = field(default_factory=list)
    chosen: str | None = None
    following: list[GameEvent] = field(default_factory=list)
    ordering: bool = False
    happened: list[GameEvent] = field(default_factory=list)
    followed: list[GameEvent] = field(default_factory=list)
    following_on: bool = False
    nodes: list[EffectsNode] = field(default_factory=list)


_Frame = _Effects | _Events


def _begin(
    game: GameState,
    effects: Sequence[Effect] = (),
    queue: Sequence[GameEvent] = (),
    provenance: Provenance = Provenance(),
    following: Sequence[GameEvent] = (),
) -> None:
    """Walk a cascade from ``effects`` to apply and ``queue`` to react to, announcing
    ``following`` once that has resolved. Under an action, the walk stands beneath that action
    from here on."""
    frames: list[_Frame] = [
        _Events(list(queue), following=list(following)),
        _Effects(list(effects), provenance),
    ]
    standing = None
    if game.resolving:
        standing = Walk(frames)
        game.resolving[-1].beneath.append(standing)
    _advance(game, frames, standing)


def _advance(game: GameState, frames: list[_Frame], standing: Walk | None) -> None:
    """Run the effect-and-trigger cascade to a fixpoint over ``frames``, the stack of work it still
    holds, bottom first.

    An effects frame applies its next effect, which commits at once. The events it raised become an
    events frame on top, so every trait they trigger resolves, nested triggers included, before the
    next effect applies (CR 20F, Timing: "Once a triggered trait starts, activate all its costs,
    targeting, and effects in sequence before proceeding, even if another action or triggered trait
    is under way"). What the state-based rules then demand of the board is the occurrence that
    follows, announced once that frame's triggers have resolved. A :class:`~.Simultaneously` group
    is the exception: its members' events gather in one events frame beneath the group, which fires
    once every member has happened. An effect something acts before, a destruction a trait reads
    "before this card is destroyed", is announced first as an events frame of its own, read as the
    Interrupt modifications and the negations in force will leave it, and commits once that frame
    has resolved. A group's destructions are announced together, as one occurrence, before any
    member commits. A destruction the state-based rules demand is not announced. An events frame
    announces all of its occurrence's events and collects every trait they trigger, dropping those
    that would do nothing when several were collected. While the triggers left belong to two or more
    cards outside a hand, it pauses for the active player's :class:`~.ChooseNextTrigger` (CR, Timing
    Conflicts). Otherwise it fires the next as a new effects frame, unless its card has since left
    where it answers from. A frame with nothing left is dropped, and the walk ends with the stack.
    An :class:`~.InterruptingEffect` pauses the walk: it stashes the exact remainder (every frame,
    the paused one holding the effects after the one that asked) as a :class:`~.ResumeCascade` and
    records that effect's decision, so :func:`~.resume_cascade` continues from precisely here once
    the seat answers. An effect with nothing to ask leaves the stash to drain behind the work it
    queued.

    Each effects frame carries the provenance of its effects. Its ``interruptible`` says they are an
    action's own, the only ones an Interrupt may modify (ShE datasheet, Interrupt). Each is checked
    against the modifications the action's :class:`~.InterruptWindow` collected before it is
    applied, and resolves as what the Interrupt made of it. What a trigger returns is a trait's or
    the rulebook's, never the action's, so it is applied as returned.

    Every effect, an action's or not, is checked against the negations in force as it commits,
    whatever produced it, since a negation makes an effect fail to happen whenever it would occur
    (CR, Prevention). The check comes before an effect pauses, so a negated discard asks nothing.
    The provenance's ``acting`` names the card whose action produced the effects in hand, which a
    negation naming a source reads, and its ``negations`` are the ones that action spent. A pause
    and what an effect produces keep both, and a trigger's effects carry neither. The provenance's
    ``paying`` says the effects in hand are a cost's payments instead, which are no effects (CR,
    Effects), so no negation reaches them. What reacts to them is effects again.

    The provenance's ``triggered`` says the effects in hand are a trigger's, so a decision among
    them is marked as the trigger's question, one that cannot be backed out of. The walk sets it on
    the effects frame of each trigger it fires for an event that has happened, and a stash carries
    it on to the effects that follow. A trigger firing in a window a step opens
    before committing asks on the step's behalf, and its question stays the step's own."""
    resolved = 0
    while frames:
        top = frames[-1]
        if isinstance(top, _Effects):
            if not top.pending:
                _close(frames, standing)
                continue
            popped = effect = top.pending.pop(0)
            provenance = top.provenance
            contingent: tuple[Effect, ...] = ()
            if isinstance(effect, To):
                _trace.append(f"    {effect.describe()}")
                contingent = effect.contingent
                effect = effect.first
            first = effect
            if effect.subject_id is not None and effect.subject_id in provenance.lapsed:
                _trace.append(f"    targeting failed: {effect.describe()}")
                _stop_action(frames, provenance)
                continue
            if isinstance(effect, Simultaneously):
                _trace.append(f"    {effect.describe()}")
                if top.simultaneous:
                    top.pending[:0] = effect.effects
                else:
                    top.nodes.append(EffectNode(effect))
                    frames.append(_Events([]))
                    group = _Effects(list(effect.effects), provenance, simultaneous=True)
                    frames.append(group)
                    announcing = _group_impending(game, effect.effects, provenance)
                    if announcing:
                        group.announced = frozenset(_announced_as(event) for event in announcing)
                        frames.append(_Events(list(announcing)))
                continue
            if isinstance(effect, Attributed):
                # Stashed beneath it, so the effects around it keep their order.
                _stash(game, frames, standing)
                game.stack.append(ApplyEffects((effect.effect,), effect.provenance))
                return
            stands = as_modified(game, effect) if _modifiable(game, effect, provenance) else effect
            impending = stands.impending(game)
            unannounced = [
                event for event in impending if _announced_as(event) not in top.announced
            ]
            if any(_collect(game, event) for event in unannounced) and not _will_be_negated(
                game, stands, provenance
            ):
                top.announced |= {_announced_as(event) for event in unannounced}
                top.pending.insert(0, popped)
                if top.before is None:
                    top.before = []
                frames.append(_Events(unannounced))
                continue
            if _modifiable(game, effect, provenance):
                effect = _modified(game, effect)
            if not provenance.paying:
                effect = negate_committed(game, effect, provenance)
            effect = _held_from(effect, provenance)
            if isinstance(effect, InterruptingEffect) and effect.pauses(game):
                if effect.answers_in_place:
                    # Kept where it stood, with what depends on it, for the answer to replace.
                    top.pending.insert(0, popped)
                # Stash before asking for the request: the work stack is LIFO, and an effect whose
                # request queues its own work (a recruit queues its resolution) must have that work
                # run before the remainder of this cascade resumes.
                _stash(game, frames, standing)
                request = effect.request(game)
                if request is not None:
                    game.pending = (
                        replace(request, triggered=True) if provenance.triggered else request
                    )
                return
            _trace.append(f"    {effect.describe()}")
            happens = bool(contingent) and happens_as(game, first, effect)
            raised = apply_effect(game, effect)
            top.nodes.append(EffectNode(effect, before=tuple(top.before or ())))
            top.before = None
            # A group's frame holds every member's announcement, so only this member's leaves. Any
            # other frame announced at most the effect it put back at its head, which this is.
            if top.simultaneous:
                top.announced -= {_announced_as(event) for event in impending}
            else:
                top.announced = frozenset()
            # What the effect produced goes next, ahead of the rest, so an attack's outcome resolves
            # where the attack stood and passes through the Interrupt step on its own.
            top.pending[:0] = (*effect.follow_on(game), *(contingent if happens else ()))
            # What the rules demand of the board the effect left is the next occurrence, so its
            # events follow the effect's own once their triggers have resolved.
            demanded: list[GameEvent] = []
            _settle_state_based_actions(game, demanded)
            # A condition the effect itself made true is part of its occurrence, so a Ring that
            # enters on it is offered alongside whatever else the effect set off. One a
            # state-based action made true follows with that action.
            if all(isinstance(event, ConditionFulfilled) for event in demanded):
                raised, demanded = [*raised, *demanded], []
            if top.simultaneous:
                group = _group_events(frames)
                group.queue.extend(raised)
                group.following.extend(demanded)
            elif raised or demanded:
                frames.append(_Events(raised, following=demanded))
            continue
        top.firing = _still_collected(game, top.firing)
        if top.firing:
            public = _public(game, top)
            entry_offer_first = _in_hand(game, top.firing[0][0])
            ordering = top.ordering or len(public) > 1
            if top.chosen is None and public and ordering and not entry_offer_first:
                idle = [entry for entry in public.values() if not _acts(game, entry, frames)]
                if idle:
                    top.firing = [entry for entry in top.firing if entry not in idle]
                    continue
                top.ordering = True
                _stash(game, frames, standing)
                game.pending = _trigger_window(game, public)
                return
            card, trigger, event = top.firing.pop(0)
            top.chosen = None
            if isinstance(trigger, _Held):
                game.delayed.remove((trigger.until, trigger.effect))
            _trace.append(f"  {card.printed_id} ({card.id}) reacts")
            effects = list(trigger(TriggerContext(game, card, event, frames)))
            frames.append(
                _Effects(
                    effects,
                    Provenance(triggered=not opens_a_window(event)),
                    card_id=card.id,
                    answering=event,
                )
            )
            continue
        if not top.queue and top.following:
            top.queue, top.following = top.following, []
            top.following_on = True
        if not top.queue:
            # The walk can be entered on a board something else already made illegal, and with
            # nothing to commit the per-effect check never runs. Judge it before returning.
            _settle_state_based_actions(game, top.queue)
            if not top.queue:
                _close(frames, standing)
                continue
            top.following_on = True
        top.ordering = False
        while top.queue:
            resolved += 1
            if resolved > _MAX_CASCADE:
                raise RuntimeError(
                    f"trigger cascade did not converge after {_MAX_CASCADE} events:\n"
                    f"{_render_trace()}"
                )
            event = top.queue.pop(0)
            _announce(game, event)
            (top.followed if top.following_on else top.happened).append(event)
            top.firing.extend((card, trigger, event) for card, trigger in _collect(game, event))
        if len(top.firing) > 1:
            top.firing = _triggered(game, top.firing, frames)


def _close(frames: list[_Frame], standing: Walk | None) -> None:
    """Drop the finished frame on top, hanging what resolved in it from the frame beneath. The
    walk's last frame finishes ``standing``, the walk as it stands beneath its action, and leaves
    nothing outside one."""
    if len(frames) > 1:
        _hang(frames)
        return
    first = cast(_Events, frames.pop())
    if standing is not None:
        standing.nodes = tuple(_standing(first))
        standing.frames = None


def _hang(frames: list[_Frame]) -> None:
    """Drop the frame on top, hanging what resolved in it from the frame beneath. An occurrence
    hangs after the effect that raised it, or before the effect it was announced ahead of. A frame
    nothing happened in leaves no node, unless a triggered trait returned it. A frame over one of
    its own kind, which a stash may hold and no walk builds, hands its nodes down."""
    frame = frames.pop()
    beneath = frames[-1]
    if isinstance(frame, _Effects):
        # An announcement whose effect never committed stays where it was made.
        frame.nodes.extend(frame.before or ())
        if isinstance(beneath, _Effects):
            beneath.nodes.extend(frame.nodes)
        elif frame.nodes or frame.card_id is not None:
            beneath.nodes.append(_node(frame))
        return
    if isinstance(beneath, _Events):
        beneath.nodes.extend(frame.nodes)
        return
    if not (frame.happened or frame.followed or frame.nodes):
        return
    occurrence = _node(frame)
    if beneath.before is not None:
        beneath.before.append(occurrence)
    elif beneath.nodes and isinstance(last := beneath.nodes[-1], EffectNode):
        beneath.nodes[-1] = EffectNode(
            effect=last.effect, before=last.before, after=(*last.after, occurrence)
        )
    else:
        beneath.nodes.append(occurrence)


def _action_node(record: ActionRecord, *, walking: "Sequence[_Frame] | None") -> ActionNode:
    """``record``'s action as a node of the resolution tree, holding what stands beneath it."""
    return ActionNode(
        action=record.action, seat=record.seat, children=_standing_beneath(record, walking=walking)
    )


def _standing_node(
    record: ActionRecord | BattleResolutionRecord, *, walking: "Sequence[_Frame] | None"
) -> ActionNode | BattleResolutionNode:
    """``record`` as a node of the resolution tree, holding what stands beneath it."""
    if isinstance(record, ActionRecord):
        return _action_node(record, walking=walking)
    return BattleResolutionNode(record.battlefield, _standing_beneath(record, walking=walking))


def _standing_beneath(
    record: ActionRecord | BattleResolutionRecord, *, walking: "Sequence[_Frame] | None"
) -> tuple[EffectsNode | OccurrenceNode | ActionNode, ...]:
    """Every walk begun beneath ``record`` and every action taken while it resolved, in the order
    they began. A walk still unfinished stands as what has resolved in it so far, except the one
    whose frames are ``walking``, which is left out."""
    children: list[EffectsNode | OccurrenceNode | ActionNode] = []
    for begun in record.beneath:
        if isinstance(begun, ActionNode):
            children.append(begun)
        elif begun.frames is None:
            children.extend(begun.nodes)
        elif begun.frames is not walking:
            folding = [_bare(frame) for frame in begun.frames]
            while len(folding) > 1:
                _hang(folding)
            children.extend(_standing(cast(_Events, folding[0])))
    return tuple(children)


def _bare(frame: "_Frame | EffectsFrame | EventsFrame") -> _Frame:
    """A copy of ``frame`` holding only what builds its node."""
    if isinstance(frame, _Effects | EffectsFrame):
        return _Effects(
            pending=[],
            provenance=frame.provenance,
            simultaneous=frame.simultaneous,
            card_id=frame.card_id,
            answering=frame.answering,
            nodes=list(frame.nodes),
            before=None if frame.before is None else list(frame.before),
        )
    return _Events(
        queue=[],
        happened=list(frame.happened),
        followed=list(frame.followed),
        nodes=list(frame.nodes),
    )


def _standing(first: _Events) -> Sequence[EffectsNode | OccurrenceNode]:
    """A walk as it stands beneath its action, given its first frame: the occurrence it announced,
    or the effects it began with where it announced none."""
    if first.happened or first.followed:
        return (_node(first),)
    return first.nodes


def begin_action(game: GameState, action: Action, seat: PlayerId) -> ActionRecord:
    """Begin the record of ``action``, announced by ``seat``, and return it. Every walk begun
    before :func:`~.end_action` hangs beneath its node of the resolution tree."""
    record = ActionRecord(action=action, seat=seat, rounds_beneath=len(game.round_stack))
    game.resolving.append(record)
    return record


def _taken_in_this_round(game: GameState) -> bool:
    """Whether the action last begun was taken in the round now open. One held beneath a step is
    still resolving, and a question answered outside any action has none."""
    resolving = game.resolving
    return (
        bool(resolving)
        and isinstance(resolving[-1], ActionRecord)
        and resolving[-1].rounds_beneath == len(game.round_stack)
    )


def end_action(game: GameState) -> None:
    """End the action taken in the round now open, where one is resolving. Its node hangs from the
    action it was taken under. Its record keeps what resolved beneath it, for as long as anything
    keeps the record."""
    if not _taken_in_this_round(game):
        return
    ended = game.resolving.pop()
    if game.resolving:
        game.resolving[-1].beneath.append(_action_node(ended, walking=None))


def begin_battle_resolution(game: GameState, battlefield: int) -> None:
    """Begin the resolution of the battle at ``battlefield``. Every walk begun before
    :func:`~.end_battle_resolution` hangs beneath its node of the resolution tree."""
    game.resolving.append(BattleResolutionRecord(battlefield))


def end_battle_resolution(game: GameState) -> BattleResolutionNode:
    """End the battle resolution now resolving and return its node, with everything that resolved
    beneath it."""
    record = game.resolving[-1] if game.resolving else None
    if not isinstance(record, BattleResolutionRecord):
        raise RuntimeError("no battle resolution is the last thing resolving")
    game.resolving.pop()
    return BattleResolutionNode(record.battlefield, _standing_beneath(record, walking=None))


def abandon_action(game: GameState) -> None:
    """Drop the action taken in the round now open, where one is resolving, leaving no node: an
    action backed out of was never taken."""
    if _taken_in_this_round(game):
        game.resolving.pop()


@overload
def _node(frame: _Effects) -> EffectsNode: ...
@overload
def _node(frame: _Events) -> OccurrenceNode: ...
def _node(frame: _Frame) -> EffectsNode | OccurrenceNode:
    """``frame`` as a node of the resolution tree, holding what has resolved in it so far."""
    if isinstance(frame, _Effects):
        return EffectsNode(
            provenance=frame.provenance,
            card_id=frame.card_id,
            answering=frame.answering,
            simultaneous=frame.simultaneous,
            children=tuple(frame.nodes),
        )
    return OccurrenceNode(
        events=tuple(frame.happened),
        following=tuple(frame.followed),
        children=tuple(frame.nodes),
    )


def _group_impending(
    game: GameState, effects: tuple[Effect, ...], provenance: Provenance
) -> list[Impending]:
    """What is announced before a :class:`~.Simultaneously` group of ``effects`` commits, as one
    occurrence: each member read as the Interrupts and the negations in force will leave it, a
    ``once`` negation hiding only the first member it will spend itself on. Empty when nothing
    answers any of it. A member the forecast misses is announced as it comes up."""
    members = [
        as_modified(game, member) if _modifiable(game, member, provenance) else member
        for member in _group_members(effects)
    ]
    impending = [(member, member.impending(game)) for member in members]
    if not any(_collect(game, event) for _, events in impending for event in events):
        return []
    spent: list[Negation] = []
    return [
        event
        for member, events in impending
        if provenance.paying or not would_negate(game, member, provenance, spent)
        for event in events
    ]


def _announced_as(event: Impending) -> str:
    """What an impending event is remembered under until its effect commits: the card's id, or the
    Province's token."""
    return event.card_id if isinstance(event, Destroying) else event.province.token


def _group_members(effects: tuple[Effect, ...]) -> Iterator[Effect]:
    """The effects a group commits, a nested group's among them, and the first of a :class:`~.To`,
    whose dependent effects are not known until it has happened."""
    for effect in effects:
        if isinstance(effect, Simultaneously):
            yield from _group_members(effect.effects)
        else:
            yield effect.first if isinstance(effect, To) else effect


def _will_be_negated(game: GameState, stands: Effect, provenance: Provenance) -> bool:
    """Whether a negation in force will negate ``stands``, an effect as the Interrupts leave it,
    read without spending one. A negated effect is announced to nothing, since the negation
    happens first (ShE datasheet, The Yu Trait)."""
    return not provenance.paying and would_negate(game, stands, provenance, [])


def _modifiable(game: GameState, effect: Effect, provenance: Provenance) -> bool:
    """Whether the Interrupts taken against the action can modify ``effect``: one of the action's
    own effects, other than a question it asks."""
    return provenance.interruptible and (
        not isinstance(effect, InterruptingEffect) or effect.is_interruptible(game)
    )


def happens_as(game: GameState, first: Effect, committing: Effect) -> bool:
    """Whether ``committing``, what the checks made of ``first``, is ``first`` actually happening:
    the same kind of effect on the same card, which an Interrupt's adjustment leaves it and a
    negation or substitution does not, and one that would change something."""
    if type(committing) is not type(first) or committing.subject_id != first.subject_id:
        return False
    return committing.would_happen(game)


def _group_events(frames: list[_Frame]) -> _Events:
    """The events frame beneath the group on top of the stack, which gathers what its members
    raise."""
    beneath = frames[-2]
    if not isinstance(beneath, _Events):
        raise RuntimeError("a group's effects frame has no events frame beneath it")
    return beneath


def _announce(game: GameState, event: GameEvent) -> None:
    """Record ``event`` as having happened this turn."""
    game.turn_events += (event,)
    _trace.append(type(event).__name__)


_Firing = tuple[L5RCard, Trigger, GameEvent]


def _still_collected(game: GameState, firing: list[_Firing]) -> list[_Firing]:
    """The entries of ``firing`` whose event would still collect their trigger from their card,
    which a card that has since left where it answers from no longer does. Each event is
    collected once, however many entries answer it."""
    collected: dict[int, list[tuple[L5RCard, Trigger]]] = {}
    kept: list[_Firing] = []
    for entry in firing:
        card, trigger, event = entry
        pairs = collected.get(id(event))
        if pairs is None:
            pairs = collected[id(event)] = _collect(game, event)
        if any(held is card and answer == trigger for held, answer in pairs):
            kept.append(entry)
    return kept


def _acts(game: GameState, entry: _Firing, frames: list[_Frame]) -> bool:
    """Whether ``entry`` would do something on the board as it now stands, which a trigger whose
    condition an earlier one undid no longer does. Handlers never change the board, so asking one
    is safe."""
    card, trigger, event = entry
    return bool(list(trigger(TriggerContext(game, card, event, frames))))


def _triggered(game: GameState, firing: list[_Firing], frames: list[_Frame]) -> list[_Firing]:
    """The triggered traits in ``firing`` whose condition the occurrence met, which return effects
    on the board it left, those of cards in a hand first. A trait that returns nothing was not
    triggered, whatever a sibling's resolution makes of the board later. A card in a hand answers
    only to offer entering play, which may follow its condition immediately and may not be delayed
    (CR, Ring), so it is offered before any other trait resolves or any order is asked. Handlers
    never change the board, so asking one is safe."""
    acting = [
        (card, trigger, event)
        for card, trigger, event in firing
        if list(trigger(TriggerContext(game, card, event, frames)))
    ]
    return sorted(acting, key=lambda entry: not _in_hand(game, entry[0]))


def _in_hand(game: GameState, card: L5RCard) -> bool:
    return any(
        card in game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards for seat in game.table.seats
    )


def _public(game: GameState, frame: _Events) -> dict[str, _Firing]:
    """The triggers still to fire that the active player may see, in collection order, each keyed
    by its card's id, with ``#n`` appended where the card has more than one."""
    seen = [entry for entry in frame.firing if not _in_hand(game, entry[0])]
    per_card = collections.Counter(card.id for card, _, _ in seen)
    counted: collections.Counter[str] = collections.Counter()
    keyed: dict[str, _Firing] = {}
    for entry in seen:
        card_id = entry[0].id
        counted[card_id] += 1
        key = card_id if per_card[card_id] == 1 else f"{card_id}#{counted[card_id]}"
        keyed[key] = entry
    return keyed


def _trigger_window(game: GameState, public: dict[str, _Firing]) -> ChooseNextTrigger:
    """The active player's window over ``public``: each trigger with its card and label."""
    return ChooseNextTrigger(
        seat=game.active,
        candidates=tuple(public),
        cards=tuple(card.id for card, _, _ in public.values()),
        labels=tuple(trigger_label(game, card, trigger) for card, trigger, _ in public.values()),
    )


def _held_from(effect: Effect, provenance: Provenance) -> Effect:
    """``effect``, with the effect a delay holds wrapped in :class:`~.Attributed` when an action
    from a card schedules it, so it resolves as that action's. Anything else is returned unchanged.
    """
    if not isinstance(effect, DelayedEffect) or provenance.acting is None:
        return effect
    action = Provenance(acting=provenance.acting, negations=provenance.negations)
    return replace(effect, effect=Attributed(effect.effect, action))


def as_modified(game: GameState, effect: Effect) -> Effect:
    """``effect`` as the Interrupts taken against the action will have it resolve, read without
    spending them: every modification bound to it applies in the order the Interrupts were taken.
    One that would negate an effect that cannot be negated changes nothing."""
    original = effect
    for modification in game.action_record.modifications:
        if modification.answers(original):
            modified = modification.apply(game, effect)
            if not (isinstance(modified, Negated) and not effect.is_negatable(game)):
                effect = modified
    return effect


def _modified(game: GameState, effect: Effect) -> Effect:
    """``effect`` as :func:`as_modified` reads it, spending every modification bound to it."""
    modified = as_modified(game, effect)
    modifications = game.action_record.modifications
    modifications[:] = [m for m in modifications if not m.answers(effect)]
    return modified


def _refuse_mid_decision(game: GameState, driver: str) -> None:
    """Raise ``RuntimeError`` if a decision is pending, naming ``driver`` and the request.

    A cascade driven over an open question would overwrite the request the moment it paused, and
    the question would be lost without anything failing.
    """
    if game.pending is not None:
        raise RuntimeError(
            f"{driver} drove a cascade while {type(game.pending).__name__} is pending"
        )


def enforce_state_based_actions(game: GameState) -> None:
    """Satisfy the state-based rules against the board as it stands, resolving what that raises.

    For the board changes the cascade does not make (a card placed on the battlefield by
    ``flow``, a modifier expiring at a turn boundary), the walk enforces the rules after each
    effect it commits: how a caller that mutated the board directly gets the same guarantee.

    Raise ``RuntimeError`` if a decision is pending.
    """
    _refuse_mid_decision(game, "enforce_state_based_actions")
    queue: list[GameEvent] = []
    _settle_state_based_actions(game, queue)
    if queue:
        _begin(game, queue=queue)


def lapse_ongoing(game: GameState, moment: Moment) -> None:
    """Drop the ongoing records that last until ``moment``, now the flow has reached it, and
    satisfy the state-based rules against the board their expiry leaves.

    An expiring stat change can make the board illegal with no effect committing, as a Chi bonus
    ending under a Personality does, so nothing else would catch it. Settling it may ask a
    question, so a caller queues what follows the moment before calling this.

    Raise ``RuntimeError`` if a decision is pending.
    """
    if _lapse(game, moment):
        enforce_state_based_actions(game)


def reach_moment(game: GameState, moment: Moment, *announcing: GameEvent) -> None:
    """Lapse the ongoing records that last until ``moment``, then resolve the effects held until
    it, as one cascade that first settles the board the lapse leaves and then announces
    ``announcing``, the events that mark the moment.

    One cascade, so a question any part of it asks pauses the rest rather than being overtaken.

    Raise ``RuntimeError`` if a decision is pending.
    """
    _refuse_mid_decision(game, "reach_moment")
    _lapse(game, moment)
    held = _take_held(game, moment)
    settled: list[GameEvent] = []
    _settle_state_based_actions(game, settled)
    _begin(game, held, settled, following=announcing)


def _lapse(game: GameState, moment: Moment) -> bool:
    """Drop the ongoing records that last until ``moment``, saying whether any did."""
    kept = [recorded for recorded in game.ongoing if not _lapses_at(recorded.duration, moment)]
    lapsed = len(kept) < len(game.ongoing)
    game.ongoing = kept
    return lapsed


def _lapses_at(duration: Lifetime, moment: Moment) -> bool:
    """Whether a record lasting for ``duration`` ends at ``moment``. The end of the turn ends
    every one but the two that outlast it: an ongoing effect lasts until the end of the turn unless
    it says otherwise (CR, Duration of Effects), and a phase or a battle does not outlast its turn,
    so a record whose moment the turn never reached ends there too."""
    if moment == END_OF_TURN:
        return duration not in (Duration.WHILE_SOURCE_IN_PLAY, Duration.PERMANENT)
    return duration == moment


def _forget_ongoing_on_cards_off_the_table(game: GameState) -> None:
    """Drop ongoing records whose target has left the battlefield and the Provinces.

    A card that leaves play ceases to exist (CR), so nothing granted to it outlives the departure,
    ``PERMANENT`` included, whose permanence is against its *source* going away rather than its
    target. A Province card counts as still on the table. Repairing the Ruins raises a Holding's
    Gold Cost while it waits in one, and that has to survive being Recruited out of it. A focused
    card counts too, so that a card raising another's Focus Value survives to the reveal that totals
    it. The duel discards what it focused, which is what ends those changes (CR, Duel).

    Forgotten rather than skipped when read: a card can return to a Province, and a record merely
    filtered out would come back attached to the card that replaced it. One laid on a condition, a
    Province slot or a player is kept whatever happens: none of those is a card that can leave the
    table. A negation is forgotten with the card it names, and kept when it names none (CR, Card
    Memory Rule). A negation of stat changes forgets each subject that leaves, and the tokens
    removed since it was laid, so a token added later is a new change.
    """
    if not game.ongoing:
        return
    # A card announced from hand stands in the area a card entering play waits in while its costs
    # are checked and paid (CR, Entering-Play Areas), so what was laid on it then, an Invest among
    # them, reaches play with it.
    on_table = {card.id for card in game.table.battlefield.cards} | game.announced_cards
    for key, zone in game.table.zones.items():
        if key.role in (ZoneRole.PROVINCE, ZoneRole.FOCUS):
            on_table.update(card.id for card in zone.cards)
    by_id = game.table.cards_by_id
    narrowed = (
        record.narrowed(on_table, lambda card_id: by_id[card_id].counters)
        if isinstance(record, StatChangeNegation)
        else record
        for record in game.ongoing
    )
    game.ongoing[:] = [record for record in narrowed if _names_no_card_off(record, on_table)]


def _names_no_card_off(record: Ongoing, on_table: set[str]) -> bool:
    """Whether ``record`` names no card that is off the table."""
    match record:
        case ConditionalModifier() | LobbyModifier() | SeatAbilityGrant():
            return True
        case Modifier(target_id=ZoneKey()) | Minimum(target_id=ZoneKey()):
            return True
        case Negation(subject_id=subject_id):
            return subject_id is None or subject_id in on_table
        case CompassionGrant(card_id=card_id):
            return card_id is None or card_id in on_table
        case StatChangeNegation(subjects=subjects):
            return bool(subjects)
        case _:
            return record.target_id in on_table


def _settle_state_based_actions(game: GameState, queue: list[GameEvent]) -> None:
    """Satisfy every state-based rule before anything else happens, queueing what the enforcement
    raises.

    These rules are conditions the board must satisfy at all times rather than reactions to an
    event, so the ordering is the rule: enforced after each committed effect rather than once the
    cascade settles, an illegal board never survives long enough for anything to read it. Nothing
    commits behind the change that broke a condition, no trigger fires on the broken state, and the
    walk cannot pause for a decision while it stands, because the pause is tested before an effect
    applies and every applied effect has already been judged.

    Enforcement runs to its own fixpoint: satisfying one condition can break another, and the CR's
    conditions chain that way by design. A destroyed card can orphan what was attached to it, and
    a seat losing its last Province loses the game. Each round begins by forgetting the ongoing
    records of whatever the last one drove off the table, so no rule reads a stat off a card
    that has gone.

    A state-based action is not checked against a lasting negation: one it stopped would be
    demanded again on every round, so the enforcement would never settle. A rule that a continuous
    effect can hold off asks before demanding instead, as Chi death does. A ``once`` negation is
    spent on the action and negates it for that round, and the rule demands it again on the next.
    """
    for _ in range(_MAX_CASCADE):
        _forget_ongoing_on_cards_off_the_table(game)
        demanded = state_based_actions.demanded(game)
        if not demanded:
            queue.extend(_newly_fulfilled(game))
            return
        for effect in demanded:
            effect = spend_once(game, effect)
            _trace.append(f"    {effect.describe()} (state-based action)")
            queue.extend(apply_effect(game, effect))
    raise RuntimeError(
        f"state-based actions did not settle after {_MAX_CASCADE} rounds:\n{_render_trace()}"
    )


def _watched_cards(game: GameState) -> Iterator[tuple[CardLocation, L5RCard]]:
    """Each card in a hand, on the battlefield or in a Province, with where it is."""
    for seat in game.table.seats:
        for card in game.table.zones[ZoneKey(seat, ZoneRole.HAND)].cards:
            yield CardLocation.HAND, card
    for card in game.table.battlefield.cards:
        yield CardLocation.BATTLEFIELD, card
    for key, zone in game.table.zones.items():
        if key.role is ZoneRole.PROVINCE:
            for card in zone.cards:
                yield CardLocation.PROVINCE, card


def _reading(game: GameState, watches: Sequence[Watch], location: CardLocation) -> Iterator[Watch]:
    return (
        each
        for each in watches
        if location in each.where and in_force(each, ruleset_name=game.ruleset.name)
    )


def _newly_fulfilled(game: GameState) -> list[ConditionFulfilled]:
    """Record which watched conditions hold on the settled board, and announce each that did not
    hold when the board last settled (CR, "If" Triggers).

    Nothing is judged while a card announced out of a hand waits in its entering-play or resolution
    area: the board it leaves behind is mid-action, between the announcement and the card landing
    or returning. The next settle after that compares against the board from before the
    announcement, so a condition still fulfilled once the card has landed is announced then.
    """
    if game.announced_cards:
        return []
    if not _WATCHES and not game.conditions_holding:
        return []
    holding = [
        (card.id, each.key)
        for location, card in _watched_cards(game)
        if card.printed_id in _WATCHES
        for each in _reading(game, _WATCHES[card.printed_id], location)
        if each.condition(game, card)
    ]
    fulfilled = [
        ConditionFulfilled(card_id, key)
        for card_id, key in holding
        if (card_id, key) not in game.conditions_holding
    ]
    game.conditions_holding = frozenset(holding)
    return fulfilled


def _watch_reactions(game: GameState, event: ConditionFulfilled) -> list[tuple[L5RCard, Trigger]]:
    """The reaction of the watch ``event`` announces, while its card is still where it looks."""
    card = game.table.cards_by_id.get(event.card_id)
    location = next((where for where, each in _watched_cards(game) if each is card), None)
    if card is None or location is None:
        return []
    return [
        (card, each.reaction)
        for each in _reading(game, _WATCHES.get(card.printed_id, ()), location)
        if each.key == event.key
    ]


def _render_trace() -> str:
    """The tail of the walk as an indented trace, with any repeating cycle collapsed to one copy.

    A non-converging cascade repeats the same handful of steps, so printing sixty of them buries the
    answer. Naming the shortest repeating block and how many times it recurred is the diagnosis.
    """
    lines = list(_trace)
    for length in range(1, len(lines) // 2 + 1):
        cycle = lines[-length:]
        repeats = 1
        while lines[-length * (repeats + 1) : -length * repeats] == cycle:
            repeats += 1
        if repeats > 1:
            return "\n".join(
                [*cycle, f"  ... repeating, {repeats} times in the last {len(lines)} steps"]
            )
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class EffectsFrame:
    """Effects a paused cascade still has to apply, and where they came from.

    Attributes
    ----------
    effects : tuple of Effect
        The effects still to apply, in order.
    provenance : Provenance, optional
        Where they came from. Default a rulebook procedure's.
    simultaneous : bool, optional
        Whether they are the rest of a :class:`~.Simultaneously` group, whose events gather in the
        events frame beneath. Default False.
    announced : frozenset of str, optional
        The cards whose destruction has been announced and has not yet committed. Default none.
    card_id : str or None, optional
        The card whose triggered trait returned the effects. Default None.
    answering : GameEvent or None, optional
        The event that trait answered. Default None.
    nodes : tuple of EffectNode or OccurrenceNode, optional
        The resolution tree of what has resolved here so far. Default none.
    before : tuple of OccurrenceNode or None, optional
        The occurrences announced ahead of the next effect to commit. None unless an announcement
        has been made and its effect has not yet committed, which is the default.
    """

    effects: tuple[Effect, ...]
    provenance: Provenance = Provenance()
    simultaneous: bool = False
    announced: frozenset[str] = frozenset()
    card_id: str | None = None
    answering: GameEvent | None = None
    nodes: tuple[EffectNode | OccurrenceNode, ...] = ()
    before: tuple[OccurrenceNode, ...] | None = None


@dataclass(frozen=True, slots=True)
class EventsFrame:
    """One occurrence a paused cascade still has to announce and fire triggered traits for.

    Attributes
    ----------
    queue : tuple of GameEvent
        The occurrence's events still to announce.
    firing : tuple of (str, callable, GameEvent), optional
        The card id, trigger and event of each triggered trait still to fire. Default none.
    chosen : str or None, optional
        The trigger the active player named, which stands first. Default None.
    following : tuple of GameEvent, optional
        The events of the occurrence that follows this one. Default none.
    ordering : bool, optional
        Whether the active player is ordering this occurrence's triggers, and so is asked for each
        until none they may see is left. Default False.
    happened : tuple of GameEvent, optional
        The occurrence's events announced so far. Default none.
    followed : tuple of GameEvent, optional
        The events announced so far of the occurrence that follows. Default none.
    following_on : bool, optional
        Whether the walk has reached the occurrence that follows. Default False.
    nodes : tuple of EffectsNode, optional
        The resolution tree of what has resolved in answer so far. Default none.
    """

    queue: tuple[GameEvent, ...]
    firing: tuple[tuple[str, Trigger, GameEvent], ...] = ()
    chosen: str | None = None
    following: tuple[GameEvent, ...] = ()
    ordering: bool = False
    happened: tuple[GameEvent, ...] = ()
    followed: tuple[GameEvent, ...] = ()
    following_on: bool = False
    nodes: tuple[EffectsNode, ...] = ()


@dataclass(frozen=True, slots=True)
class ResumeCascade:
    """The exact remainder of an effect-and-trigger cascade a choice paused, as the stack of frames
    it still held, bottom first. The top frame holds the effects after the one that raised the
    choice, and the answered choice's own effects splice in ahead of them. It is ephemeral like the
    rest of the stack, since its effects and triggers are value-equal and stable module-level
    functions, so it rebuilds and compares equal under replay.

    Attributes
    ----------
    frames : tuple of EffectsFrame or EventsFrame
        The paused cascade's frames, bottom first.
    standing : Walk, optional
        The walk as it stands beneath its action, for a walk begun under one. No part of what the
        stash is compared by. Default none.
    """

    frames: tuple[EffectsFrame | EventsFrame, ...]
    standing: Walk | None = field(default=None, compare=False, repr=False)

    def resume(self, game: GameState) -> None:
        # An interrupting effect whose answer produces no effects of its own, a payment, say, leaves
        # its stash here for the generic drain. A Choose goes through `resume_paused_cascade`, which
        # splices the resolver's effects in.
        resume_cascade(game, self, [])


def _stop_action(frames: list[_Frame], provenance: Provenance) -> None:
    """Drop every effect the action has left, wherever its frames stand: "the effects stop
    immediately, and no further effects or targeting happen" (CR, Action Sequence step E)."""
    for frame in frames:
        if isinstance(frame, _Effects) and frame.provenance == provenance:
            frame.pending.clear()


def _stash(game: GameState, frames: list[_Frame], standing: Walk | None) -> None:
    paused = ResumeCascade(tuple(_frozen(frame) for frame in frames), standing)
    game.stack.append(paused)
    if standing is not None:
        standing.frames = paused.frames


def _frozen(frame: _Frame) -> EffectsFrame | EventsFrame:
    if isinstance(frame, _Effects):
        return EffectsFrame(
            effects=tuple(frame.pending),
            provenance=frame.provenance,
            simultaneous=frame.simultaneous,
            announced=frame.announced,
            card_id=frame.card_id,
            answering=frame.answering,
            nodes=tuple(frame.nodes),
            before=None if frame.before is None else tuple(frame.before),
        )
    firing = tuple((card.id, trigger, event) for card, trigger, event in frame.firing)
    return EventsFrame(
        queue=tuple(frame.queue),
        firing=firing,
        chosen=frame.chosen,
        following=tuple(frame.following),
        ordering=frame.ordering,
        happened=tuple(frame.happened),
        followed=tuple(frame.followed),
        following_on=frame.following_on,
        nodes=tuple(frame.nodes),
    )


def _thawed(game: GameState, frame: EffectsFrame | EventsFrame) -> _Frame:
    """``frame`` for the walk to resume, dropping the triggers whose card has left the table."""
    if isinstance(frame, EffectsFrame):
        return _Effects(
            pending=list(frame.effects),
            provenance=frame.provenance,
            simultaneous=frame.simultaneous,
            announced=frame.announced,
            card_id=frame.card_id,
            answering=frame.answering,
            nodes=list(frame.nodes),
            before=None if frame.before is None else list(frame.before),
        )
    firing = [
        (game.table.cards_by_id[card_id], trigger, event)
        for card_id, trigger, event in frame.firing
        if card_id in game.table.cards_by_id
    ]
    return _Events(
        queue=list(frame.queue),
        firing=firing,
        chosen=frame.chosen,
        following=list(frame.following),
        ordering=frame.ordering,
        happened=list(frame.happened),
        followed=list(frame.followed),
        following_on=frame.following_on,
        nodes=list(frame.nodes),
    )


def resume_cascade(game: GameState, item: ResumeCascade, produced: list[Effect]) -> None:
    """Continue a cascade an interrupting effect paused, splicing ``produced`` (the effects the
    answer produced) in where that effect stood, ahead of the effects, triggers, and events the
    pause stashed. Triggers whose card has since left play are dropped.

    Raise ``RuntimeError`` if the stash has no events frame at its bottom or no effects frame on
    top, which every pause leaves, before anything resumes.
    """
    frames = _resumed_frames(game, item)
    top = frames[-1]
    if not isinstance(top, _Effects):
        raise RuntimeError("a paused cascade resumed with no effects frame on top")
    top.pending[:0] = produced
    _advance(game, frames, item.standing)


def _resumed_frames(game: GameState, item: ResumeCascade) -> list[_Frame]:
    """``item``'s frames for the walk to resume, which the walk as it stands beneath its action
    holds from here on. Raise ``RuntimeError`` if there is no events frame at the bottom, which
    every stash has."""
    frames = [_thawed(game, frame) for frame in item.frames]
    if not isinstance(frames[0], _Events):
        raise RuntimeError("a paused cascade resumed with no events frame at the bottom")
    if item.standing is not None:
        item.standing.frames = frames
    return frames


def _popped_stash(game: GameState) -> ResumeCascade:
    """The stash on top of the work stack, which a pause always leaves there. Raise
    ``RuntimeError`` if something else is."""
    item = game.stack.pop()
    if not isinstance(item, ResumeCascade):
        raise RuntimeError("an answer resumed without its stashed cascade")
    return item


@dataclass(frozen=True, slots=True)
class AnnounceEvent:
    """Announce ``event`` once the work queued above it has run, for a procedure that settles the
    board before telling anything a card arrived, where the settling may stop to ask a question.

    Attributes
    ----------
    event : GameEvent
        What to announce.
    """

    event: GameEvent

    def resume(self, game: GameState) -> None:
        fire(game, self.event)


@dataclass(frozen=True, slots=True)
class HeldAction:
    """An action's effects held at the Interrupt step, beneath the Interrupt round open over them.
    :func:`~yasuki_core.engine.rules.turn.sequence.run_stack` leaves it in place while that round
    is open, and once the round closes it resumes the action: the effects resolve as the
    Interrupts taken make of them.

    Attributes
    ----------
    effects : tuple of Effect
        The action's effects, in the order they will resolve.
    provenance : Provenance
        Where the action's effects come from.
    action : Action, optional
        The action whose effects these are, so an Interrupt can read what kind of action it
        answers. Default None, for effects held without one.
    """

    effects: tuple[Effect, ...]
    provenance: Provenance
    action: Action | None = None

    def resume(self, game: GameState) -> None:
        """Begin step E once the Interrupt round has closed. A target an Interrupt left illegal
        stops the effects that require it (CR, Action Sequence step E)."""
        # Imported where it is used: reading a phrase's legal targets needs the ability machinery,
        # which imports this module.
        from yasuki_core.engine.rules.abilities.activation import lapsed_targets

        provenance = replace(self.provenance, lapsed=lapsed_targets(game, self.effects))
        _begin(game, self.effects, provenance=provenance)


def resume_paused_cascade(game: GameState, produced: list[Effect]) -> None:
    """Pop the cascade the answered choice paused and continue it with ``produced`` spliced in.

    The stash is always the top of the stack: a choice pauses the walk the moment it is raised, and
    nothing pushes between the pause and the answer. Raise ``RuntimeError`` if it is not there.
    """
    resume_cascade(game, _popped_stash(game), produced)


def resume_in_place(game: GameState, choices: tuple[str, ...]) -> None:
    """Pop the cascade a question answered in place paused, and continue it with what ``choices``
    make of that question where it stood, still the first of the :class:`~.To` it stood in.

    Raise ``RuntimeError`` if the stash does not hold such a question at the head of its top frame,
    where its pause leaves it.
    """
    item = _popped_stash(game)
    frames = _resumed_frames(game, item)
    top = frames[-1]
    held = top.pending.pop(0) if isinstance(top, _Effects) and top.pending else None
    asked = held.first if isinstance(held, To) else held
    if not isinstance(asked, InterruptingEffect) or not asked.answers_in_place:
        raise RuntimeError("an answer came back with no question paused to take it")
    answer = asked.answered(choices)
    top.pending.insert(0, To(answer, held.contingent) if isinstance(held, To) else answer)
    _advance(game, frames, item.standing)


def resume_trigger_order(game: GameState, chosen: str) -> None:
    """Pop the cascade a :class:`~.ChooseNextTrigger` paused and continue it, firing the trigger
    keyed ``chosen`` first.

    Raise ``RuntimeError`` if the stash is not the top of the stack, holds no events frame on top,
    which that pause always leaves, or holds no trigger keyed ``chosen``.
    """
    item = _popped_stash(game)
    frames = _resumed_frames(game, item)
    top = frames[-1]
    if not isinstance(top, _Events):
        raise RuntimeError("a trigger order resumed with no events frame on top")
    entry = _public(game, top).get(chosen)
    if entry is None:
        raise RuntimeError(f"{chosen} has no trigger to resolve")
    top.firing.remove(entry)
    top.firing.insert(0, entry)
    top.chosen = chosen
    _advance(game, frames, item.standing)


def fire(game: GameState, event: GameEvent) -> None:
    """Resolve ``event`` and the cascade it triggers, running the worklist to a fixpoint.

    The single-event case of :func:`~.fire_all`. Occurrences that happen at the same instant go
    through that one together; firing them one after another imposes an order the rules do not.

    Raise ``RuntimeError`` if a decision is pending.
    """
    _refuse_mid_decision(game, "fire")
    _begin(game, queue=(event,))


def fire_all(game: GameState, events: Sequence[GameEvent]) -> None:
    """Resolve ``events`` as one cascade, for occurrences that happen at the same instant.

    Firing them one at a time is not the same thing: a trigger that pauses for a decision leaves
    the machine stopped, and the next call would start a second cascade on top of the pending
    request and overwrite it.

    Raise ``RuntimeError`` if a decision is pending.
    """
    _refuse_mid_decision(game, "fire_all")
    _begin(game, queue=events)


def resolve_effects(
    game: GameState, effects: list[Effect], *, provenance: Provenance = Provenance()
) -> None:
    """Apply ``effects`` and run the derived-event cascade the same way :func:`~.fire` does, so a
    triggered reaction to those effects still resolves. The effects are not an action's own, so
    none is held at the Interrupt step: a rulebook procedure's effects, a trait's, and an
    Interrupt's own effects all come through here, and a cost through :func:`~.pay_costs`.
    ``provenance`` says where they came from.

    Raise ``ValueError`` if ``provenance`` names an action's own effects, which
    :func:`~.resolve_action_effects` resolves, and ``RuntimeError`` if a decision is pending.
    """
    if provenance.interruptible:
        raise ValueError("an action's own effects resolve through resolve_action_effects")
    _refuse_mid_decision(game, "resolve_effects")
    _begin(game, effects, provenance=provenance)


def pay_costs(game: GameState, costs: list[Effect]) -> None:
    """Pay ``costs`` and run the cascade their payment raises, as :func:`~.resolve_effects` does.
    A cost is no effect (CR, Effects), so no negation reaches it, and a decision it pauses on keeps
    the rest of it a cost when answered.

    Raise ``RuntimeError`` if a decision is pending.
    """
    _refuse_mid_decision(game, "pay_costs")
    _begin(game, costs, provenance=Provenance(paying=True))


def resolve_action_effects(
    game: GameState,
    effects: list[Effect],
    *,
    provenance: Provenance = Provenance(),
) -> None:
    """Apply ``effects`` as an action's own, which is what step E of the Action Sequence hands
    over. The first effects an action hands over are held beneath an Interrupt round first (CR,
    Action Sequence step D), when any seat holds an Interrupt to take, and every effect resolves
    as the Interrupts taken there make of it. What the action hands over after that round, such as
    an effect a delay held, opens no second one. The derived-event cascade runs as in
    :func:`~.resolve_effects`. ``provenance`` says whose action this is, as
    :func:`~.action_provenance` builds it, and an action from no card by default. What a
    :class:`~yasuki_core.engine.rules.abilities.activation.ResolveAbility` among them targets is
    checked again as the action's resolution begins after an Interrupt round.

    Raise ``RuntimeError`` if a decision is pending.
    """
    # Imported where it is used: the Interrupt step reads the hands and the round, and the module
    # that does so imports this one.
    from yasuki_core.engine.rules.interrupts import open_interrupt_window

    _refuse_mid_decision(game, "resolve_action_effects")
    provenance = replace(provenance, interruptible=True)
    if game.action_record.interrupts_offered:
        _begin(game, effects, provenance=provenance)
        return
    game.action_record.interrupts_offered = True
    held = HeldAction(tuple(effects), provenance, game.action_record.action)
    game.stack.append(held)
    if not open_interrupt_window(game):
        # Nothing was played between targeting and resolution, so no target can have lapsed.
        game.stack.pop()
        _begin(game, effects, provenance=provenance)


def action_did[E: GameEvent](game: GameState, kind: type[E]) -> tuple[E, ...]:
    """Every event of ``kind`` the action last taken outside a step has announced, walk by walk
    in the order the walks began. Empty where no action has been taken.

    What a Response reads to know what it is answering: "discarded a Fate card" and "Recruits this
    Holding" are facts about the action rather than about the board it leaves behind.
    """
    if game.action_record.action is None:
        return ()
    return _action_node(game.action_record, walking=None).did(kind)


def action_performed[E: Effect](game: GameState, kind: type[E]) -> tuple[E, ...]:
    """Every effect of ``kind`` the action last taken outside a step has performed, in the order
    they committed. What an Interrupt or a Response performs is left out, as its own doing. Empty
    where no action has been taken."""
    if game.action_record.action is None:
        return ()
    return _action_node(game.action_record, walking=None).performed(kind)


def taken_under_the_action(game: GameState) -> tuple[ActionNode, ...]:
    """The actions taken under the action last taken outside a step that have ended, as an
    Interrupt has once it resolves, in the order they began. One still resolving is left out."""
    return tuple(begun for begun in game.action_record.beneath if isinstance(begun, ActionNode))


def shown_hidden_cards(game: GameState) -> bool:
    """Whether anything still resolving has shown a seat a card it had not seen, an action taken
    under it included. A seat cannot give back what it saw, so nothing that did may be unwound.
    An action that has announced its resolution is past unwinding and no longer counts."""
    return any(
        not standing.did(ActionResolved) and _showed_hidden_cards(standing)
        for standing in (_standing_node(record, walking=None) for record in game.resolving)
    )


def _showed_hidden_cards(standing: ActionNode | BattleResolutionNode) -> bool:
    return bool(standing.did(HiddenCardsShown)) or any(
        _showed_hidden_cards(taken) for taken in standing.children if isinstance(taken, ActionNode)
    )


def action_recruited(action: ActionNode | None, card_id: str) -> bool:
    """Whether ``action`` Recruited ``card_id``, as "after the action Recruits X" reads, rather
    than putting it into play some other way. False for no action."""
    if action is None:
        return False
    return any(event.recruited and event.card_id == card_id for event in action.did(EnteredPlay))


def action_destroyed_personality(
    game: GameState, action: ActionNode | None, seat: PlayerId
) -> bool:
    """Whether ``action`` destroyed a Personality ``seat`` controlled, as "if the action destroyed
    your Personality" reads. False for no action.

    Whose it was comes from the record of how it stood as it left play, since a card lying in a
    pile is on nobody's side of the table.
    """
    if action is None:
        return False
    return any(
        event.left_as.controller is seat
        and isinstance(game.table.cards_by_id[event.card_id].printed, PersonalityPrint)
        for event in action.did(Destroyed)
    )


def resolve_delayed(game: GameState, moment: Moment) -> None:
    """Resolve the effects held until ``moment``, and drop them whether they did anything or not.

    A held effect whose card has since left the table is a no-op, so one destroyed or banished
    earlier in the turn is not chased into the next.
    """
    held = _take_held(game, moment)
    if held:
        resolve_effects(game, held)


def discard_delayed(game: GameState, moment: Moment) -> None:
    """Forget the effects held until ``moment`` without resolving them.

    What a stretch of play owes when it ends before reaching ``moment``. An effect left held would
    resolve off the next stretch of play to reach that edge instead.
    """
    game.delayed = [entry for entry in game.delayed if entry[0] != moment]


def _take_held(game: GameState, moment: Moment) -> list[Effect]:
    """Remove and return the effects held until ``moment``."""
    held = [effect for held_until, effect in game.delayed if held_until == moment]
    discard_delayed(game, moment)
    return held
