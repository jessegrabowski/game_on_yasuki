from collections.abc import Callable
from itertools import zip_longest
from dataclasses import dataclass, field
from enum import Enum
from types import UnionType
from typing import Any

from yasuki_core.engine.registrar import RulesetNames
from yasuki_core.engine.rules.abilities.costs import Cost, no_cost, priced_cost
from yasuki_core.engine.rules.vocabulary.actions import ActionTiming, BattleDesignator
from yasuki_core.engine.rules.effects import Effect, Simultaneously
from yasuki_core.engine.rules.vocabulary.decisions import PickedTargets, PickLimit
from yasuki_core.engine.rules.vocabulary.locations import CardLocation
from yasuki_core.engine.rules.vocabulary.work import ActionNode
from yasuki_core.engine.rules.gold.discounts import Purchase
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.table import ZoneKey
from yasuki_core.game_pieces.cards import L5RCard


# What a client shows for an ability or an Interrupt: its wording, or a callable building it from
# the card and the index of the printed ability it uses.
Label = str | Callable[[L5RCard, int], str]


@dataclass(frozen=True, slots=True)
class Interruption:
    """What an Interrupt makes of the effect it interrupts.

    Attributes
    ----------
    replacement : Effect
        The effect that resolves in place of the interrupted one, the same one when the Interrupt
        leaves it alone, which binds nothing to it.
    effects : tuple of Effect, optional
        What else the Interrupt does, resolved as the Strategy's own effects before the
        replacement returns. Default none.
    """

    replacement: Effect
    effects: tuple[Effect, ...] = ()


class InterruptLimit(Enum):
    """How often one seat may take an Interrupt.

    ``ONCE_PER_TURN`` is the default for an Interrupt a card prints and takes from play (CR, Using
    Abilities 0.3), which the arc's ``abilities_once_per_turn`` switches. ``ONCE_PER_ACTION`` is
    what the ShE datasheet makes of Repeatable on an Interrupt. ``UNLIMITED`` is for an Interrupt
    that prints "any number of times per action", as Courage does.
    """

    ONCE_PER_TURN = "once_per_turn"
    ONCE_PER_ACTION = "once_per_action"
    UNLIMITED = "unlimited"


@dataclass(frozen=True, slots=True)
class Interrupt[T: Effect]:
    """An Interrupt a card prints, offered while an effect it answers waits to resolve: from hand
    for a Strategy, which is then played, or from play for a Personality or attachment, whose card
    pays ``cost`` and is otherwise left where its own text leaves it.

    Not an :class:`~.Ability`: it has no target and no effects of its own, since what it does is
    decided against the effect it interrupts, and no round offers it. The Interrupt step offers it
    instead.

    Attributes
    ----------
    label : str or callable, optional
        What a client shows for the card, when the wording is not a printed ability, or a callable
        mapping ``(card, printed_index)`` to it, for one built from the printing. Default None,
        which shows the printed ability ``printed_index`` names, as :func:`~.interrupt_label` reads
        it off the card.
    printed_index : int, optional
        Which of the card's printed abilities this is, counting from zero in the order the text
        box prints them. Default 0.
    answers : type
        The effect type the Interrupt may be taken against, or a union of them: one naming
        ``Fear`` is offered while a Fear effect waits to resolve, one naming ``Bow | Move`` while
        either does.
    interrupt : callable
        Maps ``(game, source_card, effect)`` to the :class:`~.Interruption` it makes of the pending
        effect: what replaces it and what else happens. With ``targets`` set, the chosen target is
        passed as a fourth argument.
    targets : callable, optional
        Maps ``(game, source_card, effect)`` to the ids of the cards the Interrupt may target, for
        a card that reads "Interrupt: Target your X". The step asks for the target once the card is
        chosen, and does not offer a card that could target nothing. Default None, untargeted.
    applies : callable, optional
        Maps ``(game, source_card, effect)`` to whether this Interrupt may answer that particular
        effect, for a card whose text narrows it beyond the type, as "your other Personality's
        bowing" does. Default answers every effect of the type.
    located_at : tuple of :class:`~yasuki_core.engine.rules.vocabulary.locations.CardLocation`, optional
        Where the card has to be for the Interrupt to be offered. A Strategy's is taken from hand
        and the card is played; a Personality's or attachment's is taken from play, under the
        gates an activated ability in play answers to, and the card is not discarded for it.
        Default the hand alone.
    cost : callable, optional
        Maps ``(game, node, source_card)`` to the effects paid to take an Interrupt from play,
        resolved before the Interrupt's own. ``node`` is the Interrupt's own action, whose
        :attr:`~.ActionNode.answers` is the action it is taken against. A Strategy from hand pays
        its Gold Cost instead. Default ``no_cost``.
    answers_every : bool, optional
        Whether the Interrupt answers every effect of the action it could, at once, as "negate
        the action's effects" does, instead of one the seat picks. ``interrupt`` is then asked of
        each effect as it comes up to resolve, and its own ``effects`` resolve once. Default False.
    ruleset : str or tuple of str, optional
        The name of each :class:`~yasuki_core.ruleset.Ruleset` the Interrupt is in force under,
        for a card whose text was rewritten between arcs under one id. Default None, for an
        Interrupt every arc reads.
    key : str, optional
        Names the Interrupt among the several a card may hold, its own and those its keywords
        confer, so the action taking it names which. Default None, the card's printed Interrupt.
    keywords : frozenset of str, optional
        The ability keywords printed ahead of the designator, as in "Political Interrupt:" or
        "Courage Repeatable Interrupt:". Default empty.
    limit : :class:`~.InterruptLimit`, optional
        How often one seat may take it. Default once per turn.
    from_keyword : str, optional
        The keyword that confers this Interrupt on every card carrying it. A keyword's Interrupt is
        a rulebook one, so ``from_rulebook`` is set with it. Default None, a card's own Interrupt.
    from_rulebook : bool, optional
        Whether the rulebook confers this Interrupt rather than the card printing it. Taken from
        hand, it pays its own ``cost`` and plays nothing, where a card's own hand Interrupt plays
        the card. Default False.
    tireless : bool, optional
        The Tireless keyword: the Interrupt may be taken even while its card is bowed (CR,
        Tireless). Default False.
    """

    answers: type[T] | UnionType
    interrupt: Callable[..., Interruption]
    label: Label | None = None
    printed_index: int = 0
    applies: Callable[[GameState, L5RCard, T], bool] = lambda game, source, effect: True
    located_at: tuple[CardLocation, ...] = (CardLocation.HAND,)
    cost: Cost = no_cost
    targets: Callable[[GameState, L5RCard, T], tuple[str, ...]] | None = None
    answers_every: bool = False
    ruleset: RulesetNames = None
    key: str | None = None
    keywords: frozenset[str] = frozenset()
    limit: InterruptLimit = InterruptLimit.ONCE_PER_TURN
    from_keyword: str | None = None
    from_rulebook: bool = False
    tireless: bool = False

    def __post_init__(self) -> None:
        """Raise ValueError for a keyword's Interrupt not marked ``from_rulebook``."""
        if self.from_keyword is not None and not self.from_rulebook:
            raise ValueError(f"the {self.from_keyword} Interrupt is a rulebook Interrupt")

    @property
    def acts_from_its_card(self) -> bool:
        """Whether taking this Interrupt is an action from the card it is on, as against a rulebook
        Interrupt, whose source is the rulebook even when it discards the card (CR, From)."""
        return not self.from_rulebook

    def purchase(self, game: GameState, card: L5RCard, *, plays_card: bool) -> Purchase:
        """What taking this Interrupt on ``card`` pays for, as :meth:`Ability.purchase` says."""
        return _purchase(
            game,
            card,
            keywords=self.keywords,
            from_rulebook=self.from_rulebook,
            plays_card=plays_card,
        )


@dataclass(frozen=True, slots=True)
class TargetGroup:
    """One "target ..." phrase of an ability: the cards it offers, how many of them the seat takes
    at once, and the conditions on the set it takes (CR, Action Sequence step C).

    An ability printing two such phrases declares one group each, in print order. Desperate Melee
    reads "Target your Personality. Target and destroy one to two enemy Followers ... with total
    Gold Cost less than your Personality's": two groups, the second asked once the first is
    settled, which is why a group is handed the picks already made and can work out its candidates,
    its count and its limits from them.

    Attributes
    ----------
    candidates : callable
        Maps ``(game, node, source_card, picked)`` to the ids this phrase may be pointed at, where
        ``node`` is the ability's action as :attr:`Ability.targets` is handed it and ``picked`` is
        the groups already settled, in order. The Rules of Location are applied to what it
        returns, as they are to a one-phrase ability's ``targets``.
    count : callable, optional
        Maps ``(game, node, source_card, picked, offered)`` to the fewest and the most targets this
        phrase takes: ``(1, 2)`` for "one or two". ``offered`` is what the phrase may be pointed at
        once the Rules of Location and its own limits have had their say, for a card whose count
        is "any number of them" or as many as the board allows. The maximum is clamped to it.
        Default exactly one.
    limits : callable, optional
        Maps ``(game, node, source_card, picked)`` to the
        :class:`~yasuki_core.engine.rules.vocabulary.decisions.PickLimit` conditions the phrase
        puts on the set, which narrow the board as the seat picks. Default none.
    targeting_message : str, optional
        What this phrase targets, worded as the card prints it. Default None, which asks for a
        card.
    provinces : bool, optional
        Whether the phrase targets Provinces instead of cards, as "your target Province" does (CR,
        Targeting: "one or more cards or other game entities (such as a Province or player)").
        ``candidates`` then returns each Province's :attr:`~.ZoneKey.token`, and the ability's
        effects are handed its :class:`~.ZoneKey`. Default False.
    """

    candidates: Callable[[GameState, ActionNode, L5RCard, PickedTargets], list[str]]
    count: (
        Callable[[GameState, ActionNode, L5RCard, PickedTargets, tuple[str, ...]], tuple[int, int]]
        | None
    ) = None
    limits: (
        Callable[[GameState, ActionNode, L5RCard, PickedTargets], tuple[PickLimit, ...]] | None
    ) = None
    targeting_message: str | None = None
    provinces: bool = False

    def wanted(
        self,
        game: GameState,
        node: ActionNode,
        source: L5RCard,
        picked: PickedTargets,
        offered: tuple[str, ...],
    ) -> tuple[int, int]:
        """The fewest and the most targets this phrase takes, given the picks already made and the
        ids on offer."""
        return (1, 1) if self.count is None else self.count(game, node, source, picked, offered)

    def conditions(
        self, game: GameState, node: ActionNode, source: L5RCard, picked: PickedTargets
    ) -> tuple[PickLimit, ...]:
        """The limits on this phrase's set, given the picks already made."""
        return () if self.limits is None else self.limits(game, node, source, picked)


@dataclass(frozen=True, slots=True)
class Ability:
    """An activated ability, on a card in play or on one waiting face-up in a Province.

    Attributes
    ----------
    timings : tuple of ActionTiming
        The designators printed on the card, saying when the ability may be used and by whom. A card
        printing more than one, as in "Battle/Open", may be used in any round that permits any
        of them.
    label : str or callable, optional
        What the activation menu shows, when the wording is not a printed ability: a rulebook
        procedure, or a way of using the card its text does not print as an ability. A callable
        maps ``(card, printed_index)`` to it, for a use built from the printing, as a Ring's cast
        from hand is. Default None, which shows the printed ability ``printed_index`` names, as
        :func:`~.ability_label` reads it off the card, icons and all.
    printed_index : int, optional
        Which of the card's printed abilities this registration implements, counting from zero in
        the order the text box prints them. Default 0, the card's first or only ability.
    cost : callable
        Maps ``(game, node, source_card)`` to the effects paid to activate, applied before the
        ability's own. ``node`` is the ability's action, as ``targets`` is handed it.
    targets : callable, optional
        Maps ``(game, node, source_card)`` to the ids of the cards the ability may target, empty
        when none are legal, which also means the ability can't be offered. ``node`` is the
        ability's action as its node of the resolution tree: bare as the action is announced, and
        holding what it has declared and done once it is resolving. Its
        :attr:`~.ActionNode.answers` is the action a Response answers. The shorthand for a card
        printing one "target" phrase that takes exactly one card, which is nearly all of them. Set
        it or ``target_groups``, never both. Default None.
    targeting_message : str, optional
        What the ability targets, worded as the card prints it: "your Courtier at any location".
        The target prompt reads "Target your Courtier at any location for Inexplicable Challenge".
        Default None, which prompts for a card by the card's name alone.
    effects : callable, optional
        Maps ``(game, node, source_card, target)`` to the effects the ability emits against a
        target: a card, or a Province's :class:`~.ZoneKey` for an ability that sets
        ``targets_provinces``. ``node`` is the action whose ability this is, as its node of the
        resolution tree, where the amount it declared and what it has done are read.
        Default None, for an ability that sets ``effects_for_groups`` instead.
    hits_every_target : bool
        Whether the ability hits every card ``targets`` returns rather than one chosen among them,
        as an untargeted "your other Farms" grant instead of a single pick. Default False.
    located_at : tuple of :class:`~yasuki_core.engine.rules.vocabulary.locations.CardLocation`, optional
        Where the card has to be for the ability to be offered. An Event acts from the Province it
        sits face-up in, never from play. Default the battlefield alone.
    battle_designators : frozenset of BattleDesignator, optional
        The designators qualifying how the ability escapes the Rule of Presence or the Rules of
        Location during a battle. Default empty, which takes both rules as written.
    targets_provinces : bool, optional
        Whether ``targets`` names Provinces instead of cards, by each one's
        :attr:`~.ZoneKey.token`, as "your target Province" does. A phrase declared in
        ``target_groups`` says so itself. Default False.
    targets_any_location : bool, optional
        Whether the ability reaches a target wherever it stands, granted by the "at any location"
        a card prints, which lifts the Rules of Location off what it may be pointed at but not off
        the card it is taken from. Default False.
    key : str, optional
        Names this ability among the several its card prints, so an action can say which one it
        takes. A card printing one ability needs no key, because there is nothing to tell apart.
        Default None.
    limit_key : str, optional
        The key whose uses this ability is counted under, for a copy of a printed ability granted
        under a key of its own: using either is the printed ability's use, so each spends the
        other's once-per-turn allowance. Default None, for the ability's own key.
    tireless : bool, optional
        The Tireless keyword: the ability may be used even while its card is bowed (CR, Tireless).
        Default False, which leaves it to the rule that a bowed card's abilities cannot be used.
    unstoppable : bool, optional
        Whether other players may not play Interrupts to the action, the Unstoppable modifier
        printed ahead of the designator (ShE datasheet, Unstoppable). Default False.
    keywords : frozenset of str, optional
        The ability keywords printed ahead of the designator, as in "Political Battle:". They
        classify the action the ability produces and rise to the card that holds it, and the
        registration audit checks them against the printed text. Default empty.
    repeatable : bool, optional
        The Repeatable modifier: the ability may be used more than once per turn in an arc whose
        ruleset makes abilities once per turn (CR, Using Abilities 0.3). Default False. The
        registration audit checks it against the printed text.
    uses_per_turn : callable, optional
        Maps ``(game, source_card)`` to how many times the ability may be used this turn, for a
        card whose text allows "an additional time per turn". Default None, once.
    trait : bool, optional
        Whether this is a trait worded "after X, you may ..." rather than an action: offered in the
        Response Step, so its controller orders it among the Responses to the same action and may
        decline it, but resolved as a trait's effects, with no Interrupt step against them. A trait
        is not an action (CR, Traits), so a card reading "your action" does not see its effects.
        Default False.
    ruleset : str or tuple of str, optional
        The name of each :class:`~yasuki_core.ruleset.Ruleset` the ability is in force under,
        for a card whose text was rewritten between arcs under one id. Default None, for an
        ability every arc reads.
    from_keyword : str, optional
        The keyword whose rulebook ability this is, as the two Kharmic abilities are the Kharmic
        keyword's: set on an ability the keyword confers on every card carrying it, and on a
        variant of one that another card grants. One marked ``from_rulebook`` is activated
        wherever its card sits, the hand included. One left unmarked is on its card although the
        keyword gives it, as the Three Dynasties Terrain ability is (CR, Terrain), so a Strategy
        carrying it is played. Default None, for a card's own ability.
    from_rulebook : bool, optional
        Whether the rulebook confers this ability rather than the card printing it: through a
        keyword, on every card at a location as Dynasty Discard is, or on a proxy in a seat's
        rulebook zone as Cycle is. It is a player ability, so it plays no card, carries only its own
        keywords, and is not announced as printed. Default False.
    targets_after_cost : bool, optional
        Whether ``targets`` is read once the cost is paid instead of when the ability is announced,
        for an ability whose targets depend on the amount its cost declares, which ``targets``
        reads through :func:`~.declared_amount` (CR, Action Sequence steps B and C). The
        ability is offered whenever its cost is payable, and an amount that reaches no target
        targets nothing. Default False.
    target_groups : tuple of :class:`~.TargetGroup`, optional
        The ability's "target" phrases in print order, for one that targets a range of cards, puts
        a condition on the set, or prints a second phrase whose targets depend on the first.
        Set it or ``targets``, never both. Default empty.
    effects_for_groups : callable, optional
        Maps ``(game, node, source_card, groups)`` to the effects the ability emits against all of
        its targets together, where ``groups`` is one tuple of cards per phrase, in print order.
        For an ability whose effects read the whole set, or read one phrase against another.
        Required with more than one group, since effects built per target could not tell the
        phrases apart. Set it or ``effects``, never both. Default None.
    challenges_target : bool, optional
        Whether the ability's card challenges the Personality it targets. A cost a card in play
        adds to challenging one of its targets splits it into a version that pays the cost and
        must target him, and one that may not target him (CR, Targeting Paradoxes). Default False.
    derived_from : Ability, optional
        The registered ability this one is a version of, built for such a cost, which it stands
        for wherever the card's printed abilities are asked about. Default None.
    """

    timings: tuple[ActionTiming, ...]
    cost: Cost
    targets: Callable[[GameState, ActionNode, L5RCard], list[str]] | None = None
    effects: Callable[[GameState, ActionNode, L5RCard, Any], list[Effect]] | None = None
    label: Label | None = None
    printed_index: int = 0
    hits_every_target: bool = False
    located_at: tuple[CardLocation, ...] = (CardLocation.BATTLEFIELD,)
    battle_designators: frozenset[BattleDesignator] = frozenset()
    targets_provinces: bool = False
    targets_any_location: bool = False
    key: str | None = None
    limit_key: str | None = None
    tireless: bool = False
    keywords: frozenset[str] = frozenset()
    repeatable: bool = False
    uses_per_turn: Callable[[GameState, L5RCard], int] | None = None
    unstoppable: bool = False
    trait: bool = False
    targeting_message: str | None = None
    ruleset: RulesetNames = None
    from_keyword: str | None = None
    from_rulebook: bool = False
    targets_after_cost: bool = False
    target_groups: tuple[TargetGroup, ...] = ()
    _phrases: tuple[TargetGroup, ...] = field(init=False, default=(), compare=False, repr=False)
    effects_for_groups: (
        Callable[[GameState, ActionNode, L5RCard, tuple[tuple[Any, ...], ...]], list[Effect]] | None
    ) = None
    challenges_target: bool = False
    derived_from: "Ability | None" = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        """Raise ValueError for an ability that declares neither or both of ``targets`` and
        ``target_groups``, one that gives neither or both of ``effects`` and
        ``effects_for_groups``, or one printing several target phrases whose effects are built per
        target, which could not tell the phrases apart."""
        if (self.targets is None) == (not self.target_groups):
            raise ValueError("an ability declares its targets in one phrase or in groups, not both")
        if (self.effects is None) == (self.effects_for_groups is None):
            raise ValueError("an ability builds its effects per target or over the set, not both")
        if len(self.target_groups) > 1 and self.effects_for_groups is None:
            raise ValueError("an ability targeting several phrases builds its effects over the set")
        object.__setattr__(self, "_phrases", self.target_groups or self._sugar_phrase())

    def _sugar_phrase(self) -> tuple[TargetGroup, ...]:
        """The single group a ``targets`` predicate is shorthand for."""
        targets = self.targets
        if targets is None:
            raise ValueError("an ability declares its targets in one phrase or in groups")
        return (
            TargetGroup(
                candidates=lambda game, node, source, picked: targets(game, node, source),
                targeting_message=self.targeting_message,
                provinces=self.targets_provinces,
            ),
        )

    @property
    def phrases(self) -> tuple[TargetGroup, ...]:
        """The ability's "target" phrases: the groups it declares, or the single one its ``targets``
        is shorthand for. Built once, because legality reads it for every ability it offers."""
        return self._phrases

    def targets_named(
        self, game: GameState, picked: PickedTargets
    ) -> tuple[tuple[L5RCard | ZoneKey, ...], ...]:
        """What the ids in ``picked`` name, one tuple per phrase in print order: cards, or Provinces
        for a phrase that targets them."""
        by_id = game.table.cards_by_id
        return tuple(
            tuple(ZoneKey.from_token(each) if phrase.provinces else by_id[each] for each in group)
            for phrase, group in zip(self.phrases, picked)
        )

    def effects_against(
        self,
        game: GameState,
        node: ActionNode,
        source: L5RCard,
        groups: tuple[tuple[Any, ...], ...],
    ) -> list[Effect]:
        """The effects the ability emits against what each of its phrases targeted: built over
        the whole set where it sets ``effects_for_groups``, otherwise against each target of its one
        phrase. Against several, one text acts on them all at once, so each step happens to every
        target together before the next (CR, Timing Conflicts: "each step of each procedure takes
        place simultaneously, in parallel")."""
        if self.effects_for_groups is not None:
            return self.effects_for_groups(game, node, source, groups)
        if self.effects is None:
            raise ValueError("an ability builds its effects per target or over the set")
        targets = tuple(card for group in groups for card in group)
        per_target = [self.effects(game, node, source, target) for target in targets]
        if len(per_target) == 1:
            return per_target[0]
        steps = zip_longest(*per_target)
        return [
            Simultaneously(tuple(effect for effect in step if effect is not None)) for step in steps
        ]

    @property
    def acts_from_its_card(self) -> bool:
        """Whether using this ability is an action from the card it is on: neither a trait, which
        is no action (CR, Traits), nor a rulebook ability, whose source is the rulebook (CR,
        From)."""
        return not self.trait and not self.from_rulebook

    def purchase(self, game: GameState, card: L5RCard, *, plays_card: bool) -> Purchase:
        """What taking this ability on ``card`` pays for, when taking it plays the card or not.

        An ability the rulebook confers is a player ability, so it is no action of the card's,
        carries only its own keywords, and plays nothing (CR, Kharmic).
        """
        return _purchase(
            game,
            card,
            keywords=self.keywords,
            from_rulebook=self.from_rulebook,
            plays_card=plays_card,
        )

    def discounted_cost(
        self, game: GameState, node: ActionNode, card: L5RCard, *, plays_card: bool
    ) -> list[Effect]:
        """The effects ``card`` spends to take this ability, less its seat's discount on it."""
        purchase = self.purchase(game, card, plays_card=plays_card)
        return priced_cost(game, purchase, self.cost(game, node, card))


def _purchase(
    game: GameState,
    card: L5RCard,
    *,
    keywords: frozenset[str],
    from_rulebook: bool,
    plays_card: bool,
) -> Purchase:
    if from_rulebook:
        return Purchase(seat=card.owner, card=None, keywords=keywords, plays_card=False)
    return Purchase(
        seat=card.owner,
        card=card,
        keywords=keywords | frozenset(effective_keywords(game, card)),
        plays_card=plays_card,
    )


def once_tag(ability: Ability) -> str:
    """The once-per-turn tag an ability's use is claimed under, distinct per keyed ability unless it
    counts its uses under another's key."""
    key = ability.key if ability.limit_key is None else ability.limit_key
    return f"ability:{key or ''}"


@dataclass(frozen=True, slots=True)
class InvestAbility:
    """A card's Invest ability, an optional gold cost paid while recruiting for a one-time
    enter-play effect (the kicker-style second purchase option).

    Attributes
    ----------
    amounts : tuple of int
        Every sum the Invest may be paid for, least first. A single entry is a fixed Invest.
        Several are the choice the recruiting seat makes, which a card prints either as a span
        ("Invest :g1: to :g3:") or as separate prices that buy different things ("Invest :g2: or
        :g6:").
    effect : callable
        Maps ``(game, source_card, invested)`` to the effects the Invest emits once the card
        enters play. It takes the board because an Invest may search a zone for what it fetches.
    """

    amounts: tuple[int, ...]
    effect: Callable[[GameState, L5RCard, int], list[Effect]]


def itself(game: GameState, node: ActionNode, source: L5RCard) -> list[str]:
    """The target list of an ability that names no target: its own card. Paired with
    ``hits_every_target``, so the ability resolves against itself without asking the seat to pick
    the only card it could mean."""
    return [source.id]
