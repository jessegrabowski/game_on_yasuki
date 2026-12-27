from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import NamedTuple

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules import triggers
from yasuki_core.engine.rules.abilities.costs import can_pay, priced_cost
from yasuki_core.engine.rules.abilities.activation import ResolveAbility, action_targets
from yasuki_core.engine.rules.abilities.model import CardLocation, Interrupt, InterruptLimit
from yasuki_core.engine.rules.abilities.registry import (
    ability_for,
    granted_tireless,
    interrupts_for,
)
from yasuki_core.engine.rules.abilities.strategy import play_strategy_with
from yasuki_core.engine.rules.effects import (
    ApplyEffects,
    AttackEffect,
    Effect,
    InterruptingEffect,
    Recruit,
    SpendOncePerTurn,
    Simultaneously,
    To,
)
from yasuki_core.engine.rules.gold.discounts import Purchase, discounted_gold_cost
from yasuki_core.engine.rules.gold.producers import reachable_gold
from yasuki_core.engine.rules.rulebook.discipline import Reach, reach, under_discipline
from yasuki_core.engine.rules.legality import (
    legal_targets,
    location_permits,
    permitted_timings_in,
    seat_cards,
)
from yasuki_core.engine.rules.negation import action_provenance, strips_interrupt, would_negate
from yasuki_core.engine.rules.state import GameState, used_this_turn
from yasuki_core.engine.rules.vocabulary.modifiers import Negation
from yasuki_core.engine.rules.vocabulary.work import ActionNode, Provenance
from yasuki_core.engine.rules.action_record import ability_of, action_is_unstoppable
from yasuki_core.engine.rules.turn.structure import (
    INTERRUPT_TIMINGS,
    ActionRound,
    RoundKind,
    RoundTimings,
)
from yasuki_core.engine.rules.vocabulary.actions import Action, ActionTiming, PlayInterrupt
from yasuki_core.engine.rules.vocabulary.decisions import (
    ChooseInterruptEffect,
    ChooseInterruptTarget,
    DecisionResponse,
)
from yasuki_core.game_pieces.cards import L5RCard


def forecast(
    game: GameState, effects: tuple[Effect, ...], provenance: Provenance = Provenance()
) -> tuple[Effect, ...]:
    """What an action with ``provenance`` handing ``effects`` to step E is about to do, as the
    Interrupt step offers it: the effects in order, the contents of a :class:`~.Simultaneously`
    group or a :class:`~.To` where it stands, with a ``To``'s dependent effects only when its first
    will happen, an ability's effects behind the :class:`~.ResolveAbility` that targets them, a
    Proclaim's Honor gain behind the :class:`~.effects.Recruit` it follows, and an attack's outcome
    behind the attack when it reaches on the board as it stands, and each effect a question answered
    in place may become. An effect that is nothing to interrupt, an Honor change of zero, a question
    the action asks or one a negation will negate, is left out, and what a choice resolver produces
    later is not foreseeable and is not offered. A
    ``once`` negation leaves out only the first effect it will spend itself on."""
    return tuple(_foreseen(game, effects, provenance, []))


def _foreseen(
    game: GameState, effects: tuple[Effect, ...], provenance: Provenance, spent: list[Negation]
) -> Iterator[Effect]:
    for effect in effects:
        if isinstance(effect, Simultaneously):
            yield from _foreseen(game, effect.effects, provenance, spent)
            continue
        if isinstance(effect, To):
            first = effect.first
            happens = triggers.happens_as(game, first, triggers.as_modified(game, first))
            negated = would_negate(game, first, provenance, list(spent))
            yield from _foreseen(game, (first,), provenance, spent)
            if happens and not negated:
                yield from _foreseen(game, effect.contingent, provenance, spent)
            continue
        if isinstance(effect, InterruptingEffect):
            yield from _foreseen(game, effect.possible_answers(), provenance, spent)
        if effect.is_interruptible(game) and not would_negate(game, effect, provenance, spent):
            yield effect
        stands = triggers.as_modified(game, effect)
        if isinstance(stands, ResolveAbility | AttackEffect):
            yield from _foreseen(game, stands.follow_on(game), provenance, spent)
        elif isinstance(stands, Recruit):
            yield from _foreseen(game, stands.proclamation(game), provenance, spent)


@dataclass(frozen=True, slots=True)
class Replacement:
    """A card Interrupt's answer to one effect of the action, bound to the effect as the forecast
    showed it. What resolves instead is asked of the Interrupt it was taken with as the effect comes
    up, against the effect as earlier Interrupts leave it, so a negation after a Courage adjustment
    negates the adjusted Fear. The Interrupt's own effects resolved when it was taken.

    Attributes
    ----------
    bound : Effect
        The action's effect, as first handed to step E, that the Interrupt answered.
    card_id : str
        The card whose Interrupt was taken.
    target_id : str, optional
        The target the Interrupt was taken against, for one that takes a target. Default None.
    replacement : Effect, optional
        What resolves instead, settled when the Interrupt was taken, for a replacement whose
        contents read the board: a substituted :class:`~.ResolveAbility` is built against its new
        target then, so the forecast and the resolution read one object. Used while the effect
        still stands as bound. Default None, asked of ``interrupt`` as the effect comes up.
    interrupt : :class:`~yasuki_core.engine.rules.abilities.model.Interrupt`, optional
        The Interrupt taken, kept as it was taken, so one a grant or a keyword gave answers as its
        effect comes up even after the grant has lapsed or the keyword is gone. Default None, for
        one whose replacement was settled when it was taken.
    """

    bound: Effect
    card_id: str
    target_id: str | None = None
    replacement: Effect | None = None
    interrupt: Interrupt | None = None

    def answers(self, effect: Effect) -> bool:
        return effect == self.bound

    def apply(self, game: GameState, effect: Effect) -> Effect:
        if self.replacement is not None and effect == self.bound:
            return self.replacement
        if self.interrupt is None:
            raise RuntimeError(f"{self.card_id}'s answer to {effect.describe()} was never settled")
        card = game.table.cards_by_id[self.card_id]
        if self.target_id is None:
            return self.interrupt.interrupt(game, card, effect).replacement
        target = game.table.cards_by_id[self.target_id]
        return self.interrupt.interrupt(game, card, effect, target).replacement


def _unique(effects: Iterable[Effect]) -> list[Effect]:
    """``effects`` with later duplicates dropped: two alike in every field are one answer, since a
    modification binds to the effect by value and the first to resolve takes it."""
    return list(dict.fromkeys(effects))


# The once-per-turn tag an Interrupt taken from play is claimed under (CR, Using Abilities 0.3).
INTERRUPT_TAG = "interrupt"


class InterruptOffer(NamedTuple):
    """An Interrupt a seat could take: the card offering it, the Interrupt, where the card sits,
    and how it is taken from there."""

    card: L5RCard
    interrupt: Interrupt
    location: CardLocation
    reach: Reach


def card_interrupts_for(
    game: GameState, seat: PlayerId, foreseen: tuple[Effect, ...]
) -> list[InterruptOffer]:
    """The Interrupts ``seat`` could take against an action about to do ``foreseen``. The Rule of
    Presence is the round's to apply,
    through :func:`~yasuki_core.engine.rules.legality.permitted_timings_in`, so a seat with no
    unit at the battle is never asked here.

    Each is offered when it answers one of the effects, within its limit. A card's own Interrupt
    in hand is a Strategy, offered when the seat can reach its Gold Cost. Anything else is offered
    when the seat can pay the Interrupt's cost, and a card in play only while unbowed and within
    the Rules of Location.
    """
    return [
        InterruptOffer(card, interrupt, location, how)
        for location, card in seat_cards(game, seat)
        for interrupt in interrupts_for(game, card)
        if (
            how := reach(
                game, location, card, interrupt.located_at, from_rulebook=interrupt.from_rulebook
            )
        )
        is not None
        and _within_limit(game, seat, card, interrupt)
        and answered_by(game, card, interrupt, foreseen)
        and _affordable(game, seat, InterruptOffer(card, interrupt, location, how))
    ]


def _within_limit(game: GameState, seat: PlayerId, card: L5RCard, interrupt: Interrupt) -> bool:
    match interrupt.limit:
        case InterruptLimit.ONCE_PER_TURN:
            once = game.ruleset.abilities_once_per_turn
            return not (once and used_this_turn(game, card, INTERRUPT_TAG))
        case InterruptLimit.ONCE_PER_ACTION:
            use = interrupt.key or card.id
            return not any(
                taken.seat is seat and _use_taken(taken.action) == use
                for taken in triggers.taken_under_the_action(game)
            )
        case InterruptLimit.UNLIMITED:
            return True


def _use_taken(action: Action) -> str | None:
    """The once-per-action use ``action`` spent, where it took an Interrupt: the Interrupt's key,
    so a seat's second card carrying the same keyword is held to the same limit, and otherwise
    its card."""
    if not isinstance(action, PlayInterrupt):
        return None
    return action.interrupt_key or action.card_id


def _affordable(game: GameState, seat: PlayerId, offer: InterruptOffer) -> bool:
    card, interrupt, location, how = offer
    if how is not Reach.ACTIVATED:
        purchase = _played_purchase(game, offer)
        return discounted_gold_cost(game, purchase) <= reachable_gold(game, seat, card)
    if location is not CardLocation.HAND:
        if not location_permits(game, card):
            return False
        if card.bowed and not _tireless(game, card, interrupt):
            return False
    taken = ActionNode(
        PlayInterrupt(card.id, interrupt.key), seat, answers=triggers.answered_action(game)
    )
    return can_pay(game, taken, card, interrupt.cost)


def _tireless(game: GameState, card: L5RCard, interrupt: Interrupt) -> bool:
    """Whether ``interrupt`` may be taken while ``card`` is bowed: Tireless, printed on it or
    granted to the card by another in play (CR, Tireless)."""
    return interrupt.tireless or granted_tireless(game, card, interrupt)


def _played_purchase(game: GameState, offer: InterruptOffer) -> Purchase:
    """What playing the card for ``offer`` pays for: its Gold Cost, with its Discipline added when
    it is played under Discipline (CR, Discipline)."""
    purchase = offer.interrupt.purchase(game, offer.card, plays_card=True)
    if offer.reach is Reach.PLAYED_UNDER_DISCIPLINE:
        return under_discipline(game, purchase)
    return purchase


def answered_by(
    game: GameState, card: L5RCard, interrupt: Interrupt, foreseen: tuple[Effect, ...]
) -> list[Effect]:
    """Those of ``foreseen`` that ``card``'s ``interrupt`` may be taken against: of its type as
    the Interrupts already taken leave it, within its ``applies``, and with a target to name where
    it takes one."""
    return _unique(
        effect
        for effect in foreseen
        if isinstance(triggers.as_modified(game, effect), interrupt.answers)
        and interrupt.applies(game, card, effect)
        and (interrupt.targets is None or interrupt.targets(game, card, effect))
    )


def legal_substitutes(
    game: GameState, targeting: ResolveAbility, candidate_ids: list[str]
) -> tuple[str, ...]:
    """Those of ``candidate_ids`` the ability about to resolve could target in place of its chosen
    target: legal targets of the ability that are not the one already chosen (CR, Substitution and
    Targets). What an Interrupt reading "the action targets X instead, if legal" offers. Empty for
    an ability that targets more or fewer than one card, which has no one target to stand in for."""
    source = game.table.cards_by_id[targeting.card_id]
    ability = ability_for(game, source, targeting.ability_key)
    if ability is None or len(targeting.target_ids) != 1:
        return ()
    legal = set(legal_targets(game, triggers.answered_action(game), source, ability))
    return tuple(
        candidate
        for candidate in candidate_ids
        if candidate in legal and candidate not in targeting.target_ids
    )


def held_action(game: GameState) -> triggers.HeldAction:
    """The action held at the Interrupt step, from the stack. Raise ``RuntimeError`` if none is."""
    for item in reversed(game.stack):
        if isinstance(item, triggers.HeldAction):
            return item
    raise RuntimeError("no action is held at the Interrupt step")


def held_action_timings(game: GameState) -> tuple[ActionTiming, ...]:
    """The designators of the action held at the Interrupt step, which is what "the Battle action"
    and the like name. Empty for an action taken from no ability."""
    ability = ability_of(game, held_action(game).action)
    return () if ability is None else ability.timings


def foreseen_now(game: GameState) -> tuple[Effect, ...]:
    """The forecast of the action held at the Interrupt step."""
    held = held_action(game)
    return forecast(game, held.effects, held.provenance)


def held_action_targets(game: GameState) -> tuple[str, ...]:
    """The cards the action held at the Interrupt step targets: those of every targeting already
    resolved, and the targets of a targeting still waiting there to resolve, as an Interrupt
    substituting it leaves it (CR, Action Sequence step D)."""
    waiting = (triggers.as_modified(game, effect) for effect in foreseen_now(game))
    return action_targets(triggers.answered_action(game)) + tuple(
        target_id
        for targeting in waiting
        if isinstance(targeting, ResolveAbility)
        for target_id in targeting.target_ids
    )


def interrupt_actions(game: GameState, seat: PlayerId) -> list[Action]:
    """The Interrupts ``seat`` may take against the action held at the Interrupt step, as a
    :class:`~.PlayInterrupt` per card and Interrupt that answers the forecast."""
    return [
        PlayInterrupt(
            offer.card.id,
            offer.interrupt.key,
            disciplined=offer.reach is Reach.PLAYED_UNDER_DISCIPLINE,
        )
        for offer in card_interrupts_for(game, seat, foreseen_now(game))
    ]


def open_interrupt_window(game: GameState) -> bool:
    """Open the Interrupt step over the action just held, as a round of its own, and report
    whether it opened (CR, Action Sequence step D; ShE datasheet, Interrupt).

    Only when a seat entitled to act holds an Interrupt to take: a step nobody could act in is a
    pass nobody needs to be asked for. Nobody during a Response Step, since a Response is not
    interruptible. The active player acts first. During the acting seat's Unstoppable action no
    other seat is entitled at all (ShE datasheet, Unstoppable).
    """
    if game.round.kind is RoundKind.RESPONSE:
        return False
    step = ActionRound(
        timings=_window_timings(game), priority=game.active, kind=RoundKind.INTERRUPT
    )
    order = [game.active, *(seat for seat in game.table.seats if seat is not game.active)]
    first = next(
        (
            seat
            for seat in order
            if ActionTiming.INTERRUPT in permitted_timings_in(game, step, seat)
            and interrupt_actions(game, seat)
        ),
        None,
    )
    if first is None:
        return False
    game.round_stack.append(game.round)
    game.round = replace(step, priority=first)
    return True


def _window_timings(game: GameState) -> RoundTimings:
    if not action_is_unstoppable(game):
        return INTERRUPT_TIMINGS
    acting_is_active = game.action_record.seat is game.active
    return RoundTimings(
        active=frozenset({ActionTiming.INTERRUPT}) if acting_is_active else frozenset(),
        others=frozenset() if acting_is_active else frozenset({ActionTiming.INTERRUPT}),
    )


def play_interrupt(game: GameState, seat: PlayerId, action: PlayInterrupt) -> None:
    """Take ``action``'s Interrupt against the held action. Where the forecast holds several
    effects it could answer, ask which first.

    Raise ``RuntimeError`` if the seat can no longer take it the way ``action`` names, from hand,
    in play or under Discipline."""
    card_id, key = action.card_id, action.interrupt_key
    offer = _offer(game, seat, card_id, key)
    if (offer.reach is Reach.PLAYED_UNDER_DISCIPLINE) is not action.disciplined:
        raise RuntimeError(f"{card_id} is no longer an Interrupt {seat.name} can take that way")
    card, interrupt = offer.card, offer.interrupt
    answered = answered_by(game, card, interrupt, foreseen_now(game))
    if len(answered) == 1 or interrupt.answers_every:
        _play(game, seat, card_id, key, answered[0])
        return
    game.pending = ChooseInterruptEffect(
        seat=seat,
        candidates=tuple(triggers.as_modified(game, effect).narrate(game) for effect in answered),
        question="Which effect?",
        resolver=INTERRUPT_EFFECT_QUESTION,
        source_id=card_id,
        resolver_context=(key or "",),
    )


def _offer(game: GameState, seat: PlayerId, card_id: str, key: str | None) -> InterruptOffer:
    """The seat's offer of ``card_id``'s Interrupt keyed ``key``. Raise ``RuntimeError`` if it is
    no longer one the seat can take."""
    offer = next(
        (
            offer
            for offer in card_interrupts_for(game, seat, foreseen_now(game))
            if offer.card.id == card_id and offer.interrupt.key == key
        ),
        None,
    )
    if offer is None:
        raise RuntimeError(f"{card_id} is no longer an Interrupt {seat.name} can take")
    return offer


# The label a ChooseInterruptEffect carries in its resolver slot. It is answered by its own
# handler and names no registered resolver.
INTERRUPT_EFFECT_QUESTION = "interrupt_effect"


def apply_interrupt_effect(
    game: GameState, request: ChooseInterruptEffect, response: DecisionResponse
) -> None:
    """Take the Interrupt against the effect the seat picked. Raise ``RuntimeError`` if the card
    is no longer one the seat can take the Interrupt with."""
    key = request.resolver_context[0] or None
    answered = _answerable(game, request.seat, request.source_id, key)
    effect = _named(
        answered,
        lambda effect: triggers.as_modified(game, effect).narrate(game) == response.choices[0],
    )
    _play(game, request.seat, request.source_id, key, effect)


def _answerable(game: GameState, seat: PlayerId, card_id: str, key: str | None) -> list[Effect]:
    offer = _offer(game, seat, card_id, key)
    return answered_by(game, offer.card, offer.interrupt, foreseen_now(game))


def _named(effects: list[Effect], matches: Callable[[Effect], bool]) -> Effect:
    """The first of ``effects`` that ``matches``. Raise ``RuntimeError`` if none does: the answer
    names an effect the forecast no longer holds."""
    found = next((effect for effect in effects if matches(effect)), None)
    if found is None:
        raise RuntimeError("the effect answered is no longer among the action's")
    return found


def apply_interrupt_target(
    game: GameState, request: ChooseInterruptTarget, response: DecisionResponse
) -> None:
    """Take the Interrupt against the chosen target. Raise ``RuntimeError`` if the target is no
    longer one the Interrupt can be taken against."""
    key = request.interrupt_key
    answered = _answerable(game, request.seat, request.card_id, key)
    effect = _named(answered, lambda effect: effect.describe() == request.effect)
    _play(game, request.seat, request.card_id, key, effect, response.choices[0])


def _play(
    game: GameState,
    seat: PlayerId,
    card_id: str,
    key: str | None,
    effect: Effect,
    target_id: str | None = None,
) -> None:
    foreseen = foreseen_now(game)
    offer = _offer(game, seat, card_id, key)
    card, interrupt = offer.card, offer.interrupt
    if effect not in answered_by(game, card, interrupt, foreseen):
        raise RuntimeError(f"{card_id} no longer answers {effect.describe()}")
    if interrupt.targets is None:
        interruption = interrupt.interrupt(game, card, effect)
    else:
        candidates = interrupt.targets(game, card, effect)
        if target_id is None:
            game.pending = ChooseInterruptTarget(
                seat=seat,
                candidates=candidates,
                card_id=card.id,
                card_name=card.name,
                effect=effect.describe(),
                interrupt_key=key,
            )
            return
        if target_id not in candidates:
            raise RuntimeError(f"{target_id} is no longer a target {card_id} can be taken against")
        target = game.table.cards_by_id[target_id]
        interruption = interrupt.interrupt(game, card, effect, target)
    # A negated Interrupt is still taken, paid for and, from hand, discarded. It binds nothing,
    # since a bound replacement is asked of its Interrupt again as its effect resolves. A rulebook
    # Interrupt is no action from its card, so no negation naming a source reaches it.
    provenance = action_provenance(game, card.id if interrupt.acts_from_its_card else None)
    if not strips_interrupt(game, interruption.replacement, provenance):
        if interrupt.answers_every:
            bound = answered_by(game, card, interrupt, foreseen)
            game.action_record.modifications.extend(
                Replacement(bound=each, card_id=card.id, target_id=target_id, interrupt=interrupt)
                for each in bound
            )
        elif interruption.replacement != effect:
            game.action_record.modifications.append(
                Replacement(
                    bound=effect,
                    card_id=card.id,
                    target_id=target_id,
                    replacement=_settled(game, interruption.replacement),
                    interrupt=interrupt,
                )
            )
    if offer.reach is not Reach.ACTIVATED:
        disciplined = offer.reach is Reach.PLAYED_UNDER_DISCIPLINE
        play_strategy_with(game, card, interruption.effects, provenance, disciplined=disciplined)
        return
    purchase = interrupt.purchase(game, card, plays_card=False)
    paid = priced_cost(game, purchase, interrupt.cost(game, triggers.resolving_action(game), card))
    claimed = _claim(card, interrupt)
    # Queued beneath the payment, so the cost is paid, and what reacts to it resolves, first.
    game.stack.append(ApplyEffects(interruption.effects, provenance))
    triggers.pay_costs(game, [*claimed, *paid])


def _claim(card: L5RCard, interrupt: Interrupt) -> list[Effect]:
    """The effects that spend the use of ``interrupt`` its limit counts, to resolve with the cost.
    A once-per-action use needs none: it is read from the Interrupts taken under the action."""
    match interrupt.limit:
        case InterruptLimit.ONCE_PER_TURN:
            return [SpendOncePerTurn(card.id, INTERRUPT_TAG)]
        case InterruptLimit.ONCE_PER_ACTION | InterruptLimit.UNLIMITED:
            return []


def _settled(game: GameState, replacement: Effect) -> Effect | None:
    """A substituted targeting built against its new target now, so what the step forecasts is
    what resolves; None for any other replacement, which the card is asked for as the effect comes
    up."""
    if isinstance(replacement, ResolveAbility) and replacement.effects is None:
        return replacement.built(game, triggers.answered_action(game))
    return None
