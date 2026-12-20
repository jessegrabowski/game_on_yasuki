from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.vocabulary.actions import Action
from yasuki_core.engine.rules.vocabulary.modifiers import Negation


if TYPE_CHECKING:
    from yasuki_core.engine.rules.effects import Effect
    from yasuki_core.engine.rules.vocabulary.game_events import GameEvent
    from yasuki_core.engine.rules.state import GameState
    from yasuki_core.engine.rules.triggers import EffectsFrame, EventsFrame, _Frame


class WorkItem(Protocol):
    """A unit of deferred engine work, held on ``GameState.stack`` and run once the current decision
    clears. Each item lives beside the procedure that pushes it and continues that procedure in
    :meth:`resume`, which may itself end in a question."""

    def resume(self, game: "GameState") -> None:
        """Continue the procedure this item was pushed by."""
        ...


class Modification(Protocol):
    """What an Interrupt makes of one of the action's effects, held on
    ``ActionRecord.modifications`` from the Interrupt step until that effect comes up to resolve
    (CR, Interrupt Actions: an Interrupt "may modify the effects of the action it interrupts", and
    what it does "is delayed until those effects occur")."""

    def answers(self, effect: "Effect") -> bool:
        """Whether ``effect``, as the action first handed it to step E, is the one this modifies."""
        ...

    def apply(self, game: "GameState", effect: "Effect") -> "Effect":
        """The effect that resolves in place of ``effect``, which may already carry an earlier
        modification of the same original."""
        ...


@dataclass(frozen=True, slots=True)
class Targeting:
    """The targets an action chose in step C, which step E checks are still legal before carrying
    out the effects that require them (CR, Action Sequence).

    Attributes
    ----------
    card_id : str
        The card whose ability the action is.
    ability_key : str or None
        Names the ability among the several the card prints, or None for its only one.
    picked : tuple of tuple of str
        The cards each "target" phrase took, in print order.
    """

    card_id: str
    ability_key: str | None
    picked: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where the effects a cascade holds came from, which decides what may reach them. The cascade
    carries it across every pause and deferral, so an effect a question or a delay holds back
    resolves as what it was.

    Attributes
    ----------
    interruptible : bool, optional
        Whether the effects are an action's own, the only ones an Interrupt may modify (ShE
        datasheet, Interrupt). Default False.
    triggered : bool, optional
        Whether the effects are a trigger's, so a decision among them is the trigger's question and
        cannot be backed out of. Default False.
    paying : bool, optional
        Whether the effects are a cost's payments, which are no effects (CR, Effects), so no
        negation reaches them. Default False.
    acting : str, optional
        The card whose action produced the effects, which a negation naming a source is matched
        against. Default None, for a trait's, the rulebook's, a delayed effect's or a cost's.
    negations : tuple of Negation, optional
        The ``once`` negations naming only a source that the action spent as it handed its effects
        over, which negate every effect of that action and no other. Default none.
    lapsed : frozenset of str, optional
        The cards the action targeted that were no longer legal targets as its resolution began.
        The action's effects stop at the first that acts on one, and nothing after it happens (CR,
        Action Sequence step E). Default none.
    """

    interruptible: bool = False
    triggered: bool = False
    paying: bool = False
    acting: str | None = None
    negations: tuple[Negation, ...] = ()
    lapsed: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class EffectNode:
    """One effect on the resolution tree, as it committed.

    Attributes
    ----------
    effect : Effect
        The effect as it was applied, after any modification or negation. A
        :class:`~.Simultaneously` group stands here as itself, with its members beneath the
        occurrence in ``after``.
    before : tuple of OccurrenceNode, optional
        What was announced as about to happen before the effect committed, and what answered it.
        Default none.
    after : tuple of OccurrenceNode, optional
        What the effect raised, and what answered it. Default none.
    """

    effect: "Effect"
    before: tuple["OccurrenceNode", ...] = ()
    after: tuple["OccurrenceNode", ...] = ()


@dataclass(frozen=True, slots=True)
class OccurrenceNode:
    """One occurrence on the resolution tree: the events announced together and what answered
    them.

    Attributes
    ----------
    events : tuple of GameEvent
        The occurrence's events, in the order they were announced.
    following : tuple of GameEvent, optional
        The events of the occurrence that followed this one, announced once this one had resolved.
        Default none.
    children : tuple of EffectsNode, optional
        The effects that resolved in answer, in order: each triggered trait that fired, and the
        effects a walk or a :class:`~.Simultaneously` group began with. Default none.
    """

    events: tuple["GameEvent", ...]
    following: tuple["GameEvent", ...] = ()
    children: tuple["EffectsNode", ...] = ()


@dataclass(frozen=True, slots=True)
class EffectsNode:
    """Effects from one source on the resolution tree, in the order they resolved.

    Attributes
    ----------
    provenance : Provenance
        Where the effects came from.
    card_id : str or None, optional
        The card whose triggered trait returned the effects. Default None, for effects no trait
        returned.
    answering : GameEvent or None, optional
        The event that trait answered. Default None.
    simultaneous : bool, optional
        Whether the effects are a :class:`~.Simultaneously` group's members. Default False.
    children : tuple of EffectNode or OccurrenceNode, optional
        Each effect that committed. An occurrence stands among them where it was announced ahead
        of a whole group, or ahead of an effect that then never committed. Default none.
    """

    provenance: Provenance
    card_id: str | None = None
    answering: "GameEvent | None" = None
    simultaneous: bool = False
    children: tuple["EffectNode | OccurrenceNode", ...] = ()


@dataclass(frozen=True, slots=True)
class ActionNode:
    """One action on the resolution tree, from its announcement to its end.

    Attributes
    ----------
    action : Action
        The action taken.
    seat : PlayerId
        The seat that took it.
    children : tuple of EffectsNode, OccurrenceNode or ActionNode, optional
        What has resolved beneath the action. Each walk begun while it was resolving stands as
        the effects it began with, or as the occurrence it announced, in the order the walks
        began. An action taken while this one was still resolving, as an Interrupt is, stands as
        its own node once it has ended. A walk still unfinished holds what has resolved in it so
        far. Default none.
    """

    action: Action
    seat: PlayerId
    children: tuple["EffectsNode | OccurrenceNode | ActionNode", ...] = ()

    def did[E: GameEvent](self, kind: type[E]) -> tuple[E, ...]:
        """Every event of ``kind`` the action has announced so far, walk by walk in the order the
        walks began. What an action taken while this one was resolving did is left out: an
        Interrupt played to an action is its own player's doing and not the action's."""
        return tuple(event for event in _resolved_beneath(self) if isinstance(event, kind))

    def performed[E: Effect](self, kind: type[E]) -> tuple[E, ...]:
        """Every effect of ``kind`` that has committed beneath the action so far, in the order
        they committed. What an action taken while this one was resolving performed is left
        out."""
        return tuple(
            entry.effect
            for entry in _resolved_beneath(self)
            if isinstance(entry, EffectNode) and isinstance(entry.effect, kind)
        )


@dataclass(frozen=True, slots=True)
class BattleResolutionNode:
    """One battle's resolution on the resolution tree (CR, Battle Resolution). It is no action:
    nothing is taken, and no Interrupt answers it.

    Attributes
    ----------
    battlefield : int
        The battlefield whose battle resolved.
    children : tuple of EffectsNode, OccurrenceNode or ActionNode, optional
        What has resolved beneath the resolution, as beneath an :class:`~.ActionNode`. Default
        none.
    """

    battlefield: int
    children: tuple["EffectsNode | OccurrenceNode | ActionNode", ...] = ()

    def did[E: GameEvent](self, kind: type[E]) -> tuple[E, ...]:
        """Every event of ``kind`` the resolution has announced so far, in the order it
        happened. What an action taken while it was resolving did is left out."""
        return tuple(event for event in _resolved_beneath(self) if isinstance(event, kind))


type _Node = EffectNode | OccurrenceNode | EffectsNode | ActionNode


def _resolved_beneath(
    standing: ActionNode | BattleResolutionNode,
) -> Iterator["_Node | GameEvent"]:
    """Every node beneath ``standing``, and every event where it was announced. Events come in
    the order they happened, and so do effects: what the rules demanded next comes after
    everything that answered the occurrence. An effect comes ahead of what was announced before
    it. An action taken while ``standing`` was resolving is yielded, and what is beneath it is
    not."""
    waiting: list[_Node | GameEvent] = list(reversed(standing.children))
    while waiting:
        entry = waiting.pop()
        yield entry
        if isinstance(entry, EffectNode):
            waiting.extend(reversed((*entry.before, *entry.after)))
        elif isinstance(entry, OccurrenceNode):
            waiting.extend(reversed((*entry.events, *entry.children, *entry.following)))
        elif isinstance(entry, EffectsNode):
            waiting.extend(reversed(entry.children))


@dataclass(slots=True)
class Walk:
    """One walk begun beneath an action, which is part of the resolution tree from the moment it
    begins.

    Attributes
    ----------
    frames : sequence of frames or None
        The walker's frames, first frame first, while the walk is unfinished: the ones it is
        working in, or the ones it stashed to wait for an answer. None once the walk has finished.
    nodes : tuple of EffectsNode or OccurrenceNode, optional
        What the walk left once it finished: the occurrence it announced, or the effects it began
        with where it announced none. Default none.
    """

    frames: "Sequence[_Frame] | Sequence[EffectsFrame | EventsFrame] | None"
    nodes: tuple[EffectsNode | OccurrenceNode, ...] = ()


@dataclass(slots=True)
class BattleResolutionRecord:
    """One battle's resolution while it resolves, which its :class:`~.BattleResolutionNode` is
    built from.

    Attributes
    ----------
    battlefield : int
        The battlefield whose battle is resolving.
    beneath : list of Walk or ActionNode, optional
        Each walk begun beneath the resolution, and each action taken while it resolved, once
        ended, in the order they began. Default none.
    """

    battlefield: int
    beneath: list[Walk | ActionNode] = field(default_factory=list)


@dataclass(slots=True)
class ActionRecord:
    """What is known of one action, from its announcement on. The record of no action is empty.

    An Interrupt or a Response has a record of its own while it resolves, which carries only its
    ``action``, ``seat``, ``rounds_beneath`` and ``beneath``. Everything else it declares is
    written to the record of the action it answers.

    Attributes
    ----------
    action : Action or None, optional
        The action taken. Default None.
    seat : PlayerId or None, optional
        The seat that announced it. An ability may be activated on a card the seat does not
        control, as a Kharmic ability on a card in hand is, so the seat is recorded and not read
        off the card. Default None.
    rounds_beneath : int, optional
        How many rounds stood suspended beneath the round the action was taken in. An action
        taken in a step opened over another is one deeper than the action the step answers.
        Default 0.
    taken : str, optional
        The action worded for a player, as "the Recruit of Courts of Otosan Uchi". Default empty.
    targets : tuple of str, optional
        Every card the action has targeted or, where it hits every target, affected. A card
        picked inside a later question is not among them. Default none.
    amount_declared : int or None, optional
        The amount the action's player declared for it (CR, Action Sequence step B). Default
        None.
    options_declared : tuple of str, optional
        The options the action's player declared for it (CR, Action Sequence step B). Set by
        :class:`~.DeclareOptions`, so an option question asked by anything else leaves it alone.
        Default none.
    interrupts_taken : set of (str, PlayerId), optional
        The once-per-action rulebook Interrupts taken against the action, as the Interrupt's key
        and the seat that took it. Default none.
    interrupts_offered : bool, optional
        Whether the action has opened its Interrupt step (CR, Action Sequence step D). Default
        False.
    modifications : list of Modification, optional
        What the Interrupts taken against the action make of its effects, each bound to the
        effect it answers and applied as that effect comes up to resolve. Default none.
    hidden_card_shown : bool, optional
        Whether the action has shown a seat a hidden card, as a search does, after which no
        decision it raises may be backed out of. Default False.
    beneath : list of Walk or ActionNode, optional
        Each walk begun beneath the action, and each action taken while it resolved, once ended,
        in the order they began. Its :class:`~.ActionNode` is built from them, and they stay once
        the action has ended. Default none.
    """

    action: Action | None = None
    seat: PlayerId | None = None
    rounds_beneath: int = 0
    taken: str = ""
    targets: tuple[str, ...] = ()
    amount_declared: int | None = None
    options_declared: tuple[str, ...] = ()
    interrupts_taken: set[tuple[str, PlayerId]] = field(default_factory=set)
    interrupts_offered: bool = False
    modifications: list[Modification] = field(default_factory=list)
    hidden_card_shown: bool = False
    beneath: list[Walk | ActionNode] = field(default_factory=list)
