from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TypeGuard

from yasuki_core.engine.table import controller_of
from yasuki_core.ruleset import in_force
from yasuki_core.engine.registrar import read_together, FlagRegistry, HandlerRegistry
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.abilities.model import (
    Ability,
    CardLocation,
    Interrupt,
    InvestAbility,
    Label,
    once_tag,
)
from yasuki_core.engine.rules.abilities.costs import Cost
from yasuki_core.engine.rules.duel.procedure import challenge_costs
from yasuki_core.engine.rules.effects import Effect
from yasuki_core.engine.rules.gold.discounts import effective_invest_discount
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.stats.ongoing_grants import grant_applies
from yasuki_core.engine.rules.vocabulary.modifiers import (
    AbilityGrant,
    AdditionalUse,
    Ongoing,
    SeatAbilityGrant,
)
from yasuki_core.engine.rules.vocabulary.locations import location_holding
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.text_split import Ability as PrintedAbility
from yasuki_core.game_pieces.text_split import split_text_box
from yasuki_core.game_pieces.prints import HoldingPrint


# Cards their controller may leave bowed rather than straightening at the start of their turn (the
# printed "May remain bowed"), by printed id. A flag rather than a handler: the card states the
# permission and says nothing about when it is worth taking, which is the controller's business.
MAY_REMAIN_BOWED = FlagRegistry("may remain bowed", "may already remain bowed")
register_may_remain_bowed = MAY_REMAIN_BOWED.make_register()


def may_stay_bowed(game: GameState, seat: PlayerId) -> tuple[str, ...]:
    """The bowed cards ``seat`` controls that it may choose to keep bowed rather than straighten.

    Only the bowed ones: the choice is made before a card straightens, so one already standing has
    nothing to decline (CR, May Remain Bowed).
    """
    return tuple(
        card.id
        for card in game.table.battlefield.cards
        if controller_of(game.table, card) is seat
        and card.bowed
        and MAY_REMAIN_BOWED.holds(card.printed_id, ruleset_name=game.ruleset.name)
    )


_ABILITIES: dict[str, tuple[Ability, ...]] = {}
# The abilities a keyword confers on every card carrying it, by the keyword's lowercase form.
KEYWORD_ABILITIES: dict[str, tuple[Ability, ...]] = {}
# The abilities the rulebook confers on every card sitting at a location, by the location.
LOCATION_ABILITIES: dict[CardLocation, tuple[Ability, ...]] = {}
_INVEST: HandlerRegistry[InvestAbility] = HandlerRegistry(
    "invest abilities", "already has an invest ability"
)
register_invest = _INVEST.make_register()
_INTERRUPTS: dict[str, tuple[Interrupt, ...]] = {}
# The Interrupts a keyword confers on every card carrying it, by the keyword's lowercase form.
KEYWORD_INTERRUPTS: dict[str, tuple[Interrupt, ...]] = {}


@dataclass(frozen=True, slots=True)
class EntryState:
    """The state a card is in as it enters play. Arriving in a state is not a change of state: a
    card entering play bowed did not bow (CR, Bowed and Unbowed), so nothing announces it and no
    card reacts to it.

    Attributes
    ----------
    bowed : bool or None
        Whether the card arrives bowed. None leaves whatever was decided before this one. Default
        None.
    dishonorable : bool or None
        Whether the Personality arrives dishonorable. None leaves his status as it stands, since
        entering play does not change it (CR, Honorable and Dishonorable). Default None.
    """

    bowed: bool | None = None
    dishonorable: bool | None = None

    def over(self, base: "EntryState") -> "EntryState":
        """This state laid over ``base``: every field set here wins, and the rest are ``base``'s."""
        return EntryState(
            bowed=base.bowed if self.bowed is None else self.bowed,
            dishonorable=base.dishonorable if self.dishonorable is None else self.dishonorable,
        )


# Cards whose own text says what state they enter play in ("Enters play unbowed", "Gakuya enters
# play dishonorable"). The handler answers for the card, given the game, and its answer is laid over
# the rulebook's default.
EntryStateHandler = Callable[[GameState, L5RCard], EntryState]
ENTRY_STATES: HandlerRegistry[EntryStateHandler] = HandlerRegistry(
    "entry states", "already names the state it enters play in"
)
entry_state = ENTRY_STATES.make_decorator()


def entry_state_of(game: GameState, card: L5RCard) -> EntryState:
    """The state ``card`` enters play in: the rulebook's default, a Holding bowed and anything else
    unbowed with its status unchanged, under whatever the card's own text says."""
    default = EntryState(bowed=isinstance(card.printed, HoldingPrint))
    handler = ENTRY_STATES.get(card.printed_id, ruleset_name=game.ruleset.name)
    return default if handler is None else handler(game, card).over(default)


# Personalities whose text says they cannot attack: the Attacker may not assign them to a
# battlefield, and nothing stops them defending.
_CANNOT_ATTACK = FlagRegistry("cannot attack", "already cannot attack")
register_cannot_attack = _CANNOT_ATTACK.make_register()


# Cards with something to do before they enter play ("Before Gonshiro enters play, dishonor him").
# The handler's effects resolve while the card still stands where it came from, and the card
# arrives once that cascade has settled. Unlike an entry state, these are effects: they announce
# themselves and other cards react.
BeforeEnteringPlay = Callable[[GameState, L5RCard], list[Effect]]
BEFORE_ENTERING_PLAY: HandlerRegistry[BeforeEnteringPlay] = HandlerRegistry(
    "before entering play", "already acts before entering play"
)
before_entering_play = BEFORE_ENTERING_PLAY.make_decorator()


def effects_before_entering_play(game: GameState, card: L5RCard) -> list[Effect]:
    """The effects ``card``'s own text resolves before it enters play, or none."""
    handler = BEFORE_ENTERING_PLAY.get(card.printed_id, ruleset_name=game.ruleset.name)
    return [] if handler is None else handler(game, card)


# Cards in play that give another card's abilities Tireless ("Your Stronghold's printed abilities
# have Tireless while this Holding is unbowed"). The handler says whether ``card``'s ``ability``
# (an activated ability or an Interrupt) is Tireless under the granting card, given the game.
TirelessGrant = Callable[[GameState, L5RCard, L5RCard, Ability | Interrupt], bool]
TIRELESS_GRANTS: HandlerRegistry[TirelessGrant] = HandlerRegistry(
    "tireless grants", "already grants Tireless"
)
tireless_grant = TIRELESS_GRANTS.make_decorator()


def granted_tireless(game: GameState, card: L5RCard, ability: Ability | Interrupt) -> bool:
    """Whether a card in play gives ``card``'s ``ability`` Tireless right now."""
    return any(
        grant(game, granting, card, ability)
        for granting in game.table.battlefield.cards
        if (grant := TIRELESS_GRANTS.get(granting.printed_id, ruleset_name=game.ruleset.name))
        is not None
    )


# The ability a card grants, built for the card that holds it from the context its granting action
# recorded ("While a target Personality opposes Kaede, she has 'Battle: Ranged 3'"). One per
# granting card: the record names the card, and the card's factory says what it gives. A factory
# answers None for a card its grant does not reach, as a grant to a seat that gives one of its cards
# an ability answers for every other.
AbilityFactory = Callable[[GameState, L5RCard, tuple[str, ...]], Ability | None]
GRANTED_ABILITIES: HandlerRegistry[AbilityFactory] = HandlerRegistry(
    "granted abilities", "already grants an ability"
)
granted_ability = GRANTED_ABILITIES.make_decorator()

# The Interrupt a card grants, built the way a granted ability is, from the same grant records.
InterruptFactory = Callable[[GameState, L5RCard, tuple[str, ...]], Interrupt | None]
GRANTED_INTERRUPTS: HandlerRegistry[InterruptFactory] = HandlerRegistry(
    "granted interrupts", "already grants an Interrupt"
)
granted_interrupt = GRANTED_INTERRUPTS.make_decorator()


def ability_registrations(*, ruleset_name: str) -> dict[str, tuple[Ability, ...]]:
    """Every printed id with the registered abilities in force for it under one ruleset.

    Parameters
    ----------
    ruleset_name : str
        The name of the ruleset asked about.
    """
    in_force_by_id = {
        printed_id: tuple(held for held in registered if in_force(held, ruleset_name=ruleset_name))
        for printed_id, registered in _ABILITIES.items()
    }
    return {printed_id: held for printed_id, held in in_force_by_id.items() if held}


def register_ability(printed_id: str, value: Ability) -> None:
    """Register ``value`` as one of ``printed_id``'s activated abilities.

    A card printing several needs a ``Ability.key`` on each, since an action names the ability
    it takes by key and an unkeyed one could not be told from its sibling. Raise ValueError if a
    second ability arrives unkeyed, or if it repeats a key already registered for the card. Two
    abilities naming different rulesets are never read together, so they do not collide. Raise
    ValueError as well for a printed ability under a key the rulebook uses, or a rulebook ability
    under a key a printed card holds, since a rulebook action is recognized by its key alone. The
    one printed ability allowed a rulebook key is the card's own version of an ability a keyword
    confers, as in "This Terrain's ability has Absent": it names that keyword as its
    ``from_keyword`` and takes the conferred ability's key, and the card has it in place of the
    conferred one.
    """
    if value.from_rulebook:
        _refuse_printed_key(value.key)
    elif value.key in _RULEBOOK_KEYS and not _confers(value.from_keyword, value.key):
        raise ValueError(f"{printed_id} keys an ability {value.key!r}, which the rulebook reserves")
    registered = _ABILITIES.get(printed_id, ())
    beside = [held for held in registered if read_together(held.ruleset, value.ruleset)]
    if beside:
        if any(held.key is None for held in (*beside, value)):
            raise ValueError(f"{printed_id} prints several abilities, so each one needs a key")
        if any(held.key == value.key for held in beside):
            raise ValueError(f"{printed_id} already has an ability keyed {value.key!r}")
    _ABILITIES[printed_id] = (*registered, value)
    if value.from_rulebook and value.key is not None:
        _RULEBOOK_KEYS.add(value.key)


def acts_from_discard(card: L5RCard) -> bool:
    """Whether ``card`` prints an ability acting from a discard pile."""
    return any(
        CardLocation.DISCARD in held.located_at for held in _ABILITIES.get(card.printed_id, ())
    )


def holds_seat_grant(game: GameState, seat: PlayerId) -> bool:
    """Whether a grant reaching every card ``seat`` owns is in force, which can give a card in its
    discard pile an ability."""
    return any(
        isinstance(recorded, SeatAbilityGrant) and recorded.seat is seat
        for recorded in game.ongoing
    )


# The keys the rulebook's own abilities are registered under, wherever they sit. A printed card
# may not take one, which is what lets a rulebook action be recognized by its key alone.
_RULEBOOK_KEYS: set[str] = set()


def _confers(keyword: str | None, key: str | None) -> bool:
    """Whether ``keyword`` confers an ability keyed ``key``."""
    if keyword is None:
        return False
    return any(held.key == key for held in KEYWORD_ABILITIES.get(keyword.lower(), ()))


def _refuse_printed_key(key: str | None) -> None:
    """Raise ValueError if a printed card already holds an ability keyed ``key``."""
    if key is None:
        return
    holder = next(
        (
            printed_id
            for printed_id, registered in _ABILITIES.items()
            for held in registered
            if held.key == key and not held.from_rulebook
        ),
        None,
    )
    if holder is not None:
        raise ValueError(f"{holder} already keys an ability {key!r}, which the rulebook uses")


def register_keyword_ability(value: Ability) -> None:
    """Register ``value`` as one of the abilities its ``from_keyword`` confers on every card carrying
    that keyword.

    Raise ValueError for an ability naming no keyword or no key: it sits beside whatever the card
    prints, so an action has to name it by key to tell the two apart.
    """
    if value.from_keyword is None:
        raise ValueError("a keyword ability names the keyword that confers it")
    if value.key is None:
        raise ValueError(f"the {value.from_keyword} ability needs a key")
    _refuse_printed_key(value.key)
    keyword = value.from_keyword.lower()
    registered = KEYWORD_ABILITIES.get(keyword, ())
    if any(
        held.key == value.key and read_together(held.ruleset, value.ruleset) for held in registered
    ):
        raise ValueError(f"{value.from_keyword} already confers an ability keyed {value.key!r}")
    KEYWORD_ABILITIES[keyword] = (*registered, value)
    _RULEBOOK_KEYS.add(value.key)


def register_location_ability(value: Ability) -> None:
    """Register ``value`` as an ability the rulebook confers on every card sitting at any of its
    ``located_at``.

    Raise ValueError for an ability not marked ``from_rulebook``, or naming no key, for the reason
    :func:`~.register_keyword_ability` gives.
    """
    if not value.from_rulebook:
        raise ValueError("a location ability is marked from_rulebook")
    if value.key is None:
        raise ValueError("a location ability needs a key")
    _refuse_printed_key(value.key)
    for location in value.located_at:
        registered = LOCATION_ABILITIES.get(location, ())
        if any(
            held.key == value.key and read_together(held.ruleset, value.ruleset)
            for held in registered
        ):
            raise ValueError(f"{location.value} already confers an ability keyed {value.key!r}")
        LOCATION_ABILITIES[location] = (*registered, value)
    _RULEBOOK_KEYS.add(value.key)


def may_attack(game: GameState, card: L5RCard) -> bool:
    """Whether ``card``'s text leaves it able to attack, which is what lets the Attacker assign
    it."""
    return not _CANNOT_ATTACK.holds(card.printed_id, ruleset_name=game.ruleset.name)


def register_interrupt(printed_id: str, value: Interrupt) -> None:
    """Register ``value`` as ``printed_id``'s Interrupt. Raise ValueError if the card already has
    one read under the same ruleset."""
    registered = _INTERRUPTS.get(printed_id, ())
    if any(read_together(held.ruleset, value.ruleset) for held in registered):
        raise ValueError(f"{printed_id} already has an interrupt")
    _INTERRUPTS[printed_id] = (*registered, value)


def register_keyword_interrupt(value: Interrupt) -> None:
    """Register ``value`` as an Interrupt its ``from_keyword`` confers on every card carrying that
    keyword.

    Raise ValueError for an Interrupt naming no keyword or no key, for the reason
    :func:`~.register_keyword_ability` gives, or repeating a key the keyword already confers.
    """
    if value.from_keyword is None:
        raise ValueError("a keyword Interrupt names the keyword that confers it")
    if value.key is None:
        raise ValueError(f"the {value.from_keyword} Interrupt needs a key")
    keyword = value.from_keyword.lower()
    registered = KEYWORD_INTERRUPTS.get(keyword, ())
    if any(
        held.key == value.key and read_together(held.ruleset, value.ruleset) for held in registered
    ):
        raise ValueError(f"{value.from_keyword} already confers an Interrupt keyed {value.key!r}")
    KEYWORD_INTERRUPTS[keyword] = (*registered, value)


def interrupts_for(game: GameState, card: L5RCard) -> tuple[Interrupt, ...]:
    """Every Interrupt ``card`` offers right now: the one it prints, in force under the game's
    ruleset, then those a grant gives it, then those every keyword it carries confers."""
    printed = printed_interrupt(game, card)
    granted = _granted(game, card, GRANTED_INTERRUPTS)
    conferred = _by_keyword(game, card, KEYWORD_INTERRUPTS)
    return (*(() if printed is None else (printed,)), *granted, *conferred)


def interrupt_for(game: GameState, card: L5RCard, key: str | None = None) -> Interrupt | None:
    """The Interrupt keyed ``key`` that ``card`` offers, or None.

    The card's own Interrupt answers to its key, None for one registered without, then one a grant
    gives it. Any other key is looked up among the keyword Interrupts whether or not the card still
    carries the keyword.
    """
    printed = printed_interrupt(game, card)
    if printed is not None and printed.key == key:
        return printed
    granted = next(
        (held for held in _granted(game, card, GRANTED_INTERRUPTS) if held.key == key), None
    )
    if granted is not None:
        return granted
    if key is None:
        return None
    return next(
        (
            held
            for registered in KEYWORD_INTERRUPTS.values()
            for held in registered
            if held.key == key and in_force(held, ruleset_name=game.ruleset.name)
        ),
        None,
    )


def printed_interrupt(game: GameState, card: L5RCard) -> Interrupt | None:
    """The Interrupt registered for ``card``'s printed id and in force under the game's ruleset,
    without what grants or keywords add: what a grant copying a card's own Interrupt reads."""
    return next(
        (
            held
            for held in _INTERRUPTS.get(card.printed_id, ())
            if in_force(held, ruleset_name=game.ruleset.name)
        ),
        None,
    )


def invest_amounts(game: GameState, card: L5RCard) -> tuple[int, ...] | None:
    """The sums ``card``'s Invest may be paid for now: its printed amounts less whatever its own
    text discounts, floored at zero, or None when it prints no Invest.

    Two printed amounts a discount drives to the same price collapse to one, since paying it once
    can only buy one of the two things.

    Returns
    -------
    tuple of int or None
        The payable sums, least first, or None when the card prints no Invest.
    """
    ability = _INVEST.get(card.printed_id, ruleset_name=game.ruleset.name)
    if ability is None:
        return None
    discount = effective_invest_discount(game, card)
    if not discount:
        return ability.amounts
    return tuple(dict.fromkeys(max(0, amount - discount) for amount in ability.amounts))


def fixed_invest_amount(game: GameState, card: L5RCard) -> int | None:
    """The Invest cost ``card`` charges when that cost is fixed, or None when it prints no Invest or
    lets the payer size one. A caller that cannot raise a "how much?" decision treats both alike."""
    amounts = invest_amounts(game, card)
    if amounts is None or len(amounts) != 1:
        return None
    return amounts[0]


def abilities_for(game: GameState, card: L5RCard) -> tuple[Ability, ...]:
    """Every activated ability ``card`` has right now: the ones registered for its printed id and
    in force under the game's ruleset, in registration order, then the ones recorded grants give
    it or every card of its owner's, in the order they were granted, then the ones its keywords
    confer, then the ones the rulebook confers on every card where it sits. A conferred ability
    yields to a granted one under the same key, which is how a card changes a rulebook ability for
    a while, and to a printed one, which is how a card prints its own version of the ability its
    keyword confers."""
    printed = printed_abilities(game, card)
    granted = _granted(game, card, GRANTED_ABILITIES)
    shadowed = {held.key for held in (*printed, *granted)}
    conferred = tuple(held for held in _conferred(game, card) if held.key not in shadowed)
    held = (*printed, *granted, *conferred)
    if not any(ability.challenges_target for ability in held):
        return held
    return tuple(
        version for ability in held for version in _challenge_versions(game, card, ability)
    )


def _challenge_versions(game: GameState, card: L5RCard, ability: Ability) -> tuple[Ability, ...]:
    """``ability`` as its card may take it, given the costs cards in play add to challenging its
    targets: unchanged where none does, otherwise a version that may not target the Personalities
    whose challenge costs more and, for each of them, a version that pays it and must target him.
    Each version counts its uses under the ability's own (CR, Targeting Paradoxes)."""
    targets = ability.targets
    if not ability.challenges_target or targets is None:
        return (ability,)
    costed = frozenset(t for t in targets(game, card) if challenge_costs(game, card.id, t))
    if not costed:
        return (ability,)
    uses_under = (ability.key if ability.limit_key is None else ability.limit_key) or ""
    label = ability_label(card, ability)
    free = replace(ability, targets=_excluding(targets, costed), derived_from=ability)
    return (
        free,
        *(
            replace(
                ability,
                key=f"{ability.key or ''}:challenging:{challenged}",
                limit_key=uses_under,
                label=f"{label} Pay to challenge {game.table.cards_by_id[challenged].name}.",
                cost=_paying_to_challenge(ability, challenged),
                targets=_only(challenged),
                challenges_target=False,
                derived_from=ability,
            )
            for challenged in sorted(costed)
        ),
    )


def _paying_to_challenge(ability: Ability, challenged: str) -> Cost:
    def cost(game: GameState, source: L5RCard) -> list[Effect]:
        return [*ability.cost(game, source), *challenge_costs(game, source.id, challenged)]

    return cost


def _excluding(
    targets: Callable[[GameState, L5RCard], list[str]], costed: frozenset[str]
) -> Callable[[GameState, L5RCard], list[str]]:
    def free(game: GameState, source: L5RCard) -> list[str]:
        return [target for target in targets(game, source) if target not in costed]

    return free


def _only(challenged: str) -> Callable[[GameState, L5RCard], list[str]]:
    def targets(game: GameState, source: L5RCard) -> list[str]:
        return [challenged]

    return targets


def printed_abilities(game: GameState, card: L5RCard) -> tuple[Ability, ...]:
    """The abilities registered for ``card``'s printed id and in force under the game's ruleset,
    without what grants, keywords or the rulebook add: what a grant copying a card's own ability
    reads, since reading every ability from inside a grant would read the grant again."""
    return tuple(
        held
        for held in _ABILITIES.get(card.printed_id, ())
        if in_force(held, ruleset_name=game.ruleset.name)
    )


def _granted[T](
    game: GameState,
    card: L5RCard,
    factories: HandlerRegistry[Callable[[GameState, L5RCard, tuple[str, ...]], T | None]],
) -> tuple[T, ...]:
    """What the grants in force reaching ``card`` give it from ``factories``, in the order they
    were granted. A grant whose card registers no factory there gives nothing of that kind."""
    given: list[T] = []
    for grant in game.ongoing:
        if not _grants_to(grant, card, game) or not grant_applies(game, grant):
            continue
        factory = factories.get(
            game.table.cards_by_id[grant.source_id].printed_id, ruleset_name=game.ruleset.name
        )
        built = None if factory is None else factory(game, card, grant.context)
        if built is not None:
            given.append(built)
    return tuple(given)


def _grants_to(
    recorded: Ongoing, card: L5RCard, game: GameState
) -> TypeGuard[AbilityGrant | SeatAbilityGrant]:
    if isinstance(recorded, AbilityGrant):
        return recorded.target_id == card.id
    if isinstance(recorded, SeatAbilityGrant):
        return recorded.seat is controller_of(game.table, card)
    return False


def _conferred(game: GameState, card: L5RCard) -> tuple[Ability, ...]:
    return (*_by_keyword(game, card, KEYWORD_ABILITIES), *_by_location(game, card))


def _by_keyword[T: Ability | Interrupt](
    game: GameState, card: L5RCard, registry: dict[str, tuple[T, ...]]
) -> tuple[T, ...]:
    """What ``registry`` confers on ``card`` through the keywords it carries, in force now."""
    if not registry:
        return ()
    carried = {keyword.lower() for keyword in effective_keywords(game, card)}
    return tuple(
        held
        for keyword, conferred in registry.items()
        if keyword in carried
        for held in conferred
        if in_force(held, ruleset_name=game.ruleset.name)
    )


def _by_location(game: GameState, card: L5RCard) -> tuple[Ability, ...]:
    location = location_holding(game.table, card)
    if location is None:
        return ()
    return tuple(
        held
        for held in LOCATION_ABILITIES.get(location, ())
        if in_force(held, ruleset_name=game.ruleset.name)
    )


def use_tags(game: GameState, card: L5RCard, ability: Ability) -> tuple[str, ...]:
    """The tags ``ability``'s uses this turn are claimed under, one per use allowed: its
    once-per-turn tag, then one more for each further use ``uses_per_turn`` allows, and one more
    for each grant in force letting the card's printed abilities be used an additional time."""
    tag = once_tag(ability)
    uses = 1 if ability.uses_per_turn is None else ability.uses_per_turn(game, card)
    uses += _additional_uses(game, card, ability)
    return (tag, *(f"{tag}:{use}" for use in range(2, uses + 1)))


def _additional_uses(game: GameState, card: L5RCard, ability: Ability) -> int:
    granted = sum(
        1
        for held in game.ongoing
        if isinstance(held, AdditionalUse)
        and held.target_id == card.id
        and grant_applies(game, held)
    )
    return granted if granted and is_printed_ability(card, ability) else 0


def is_printed_ability(card: L5RCard, ability: Ability) -> bool:
    """Whether using ``ability`` is a printed action from ``card``: an action its own text carries,
    as against a trait, a rulebook ability, or one another card grants it (CR, Printed)."""
    origin = ability.derived_from or ability
    return origin.acts_from_its_card and any(
        held is origin for held in _ABILITIES.get(card.printed_id, ())
    )


def is_printed_interrupt(card: L5RCard, interrupt: Interrupt) -> bool:
    """Whether ``interrupt`` is one ``card``'s own text carries, as against one another card grants
    it or the rulebook gives every seat (CR, Printed)."""
    return interrupt.acts_from_its_card and any(
        held is interrupt for held in _INTERRUPTS.get(card.printed_id, ())
    )


def ability_for(game: GameState, card: L5RCard, key: str | None = None) -> Ability | None:
    """The activated ability ``key`` names on ``card``, or None if no ability it has answers to it.

    ``key`` is None for the card's one unkeyed ability, or its only ability. Raise ValueError when
    a card with several keyed abilities is asked without a key, because the caller is holding an
    action that failed to say which it takes.
    """
    registered = abilities_for(game, card)
    if key is not None:
        return next((held for held in registered if held.key == key), None)
    unkeyed = [held for held in registered if held.key is None]
    if len(unkeyed) == 1:
        return unkeyed[0]
    if len(registered) > 1:
        raise ValueError(f"{card.printed_id} prints several abilities; name one by key")
    return next(iter(registered), None)


def invest_for(game: GameState, card: L5RCard) -> InvestAbility | None:
    """The Invest ability registered for ``card``'s printed id and in force under the game's
    ruleset, or None."""
    return _INVEST.get(card.printed_id, ruleset_name=game.ruleset.name)


def printed_ability_line(card: L5RCard, index: int) -> str:
    """The ``index``-th ability ``card``'s text prints, as printed: prefix, icons and all.

    The card's name when its text prints no such ability, which a card built without its text
    does. The registration audit is what holds a real registration's index to the printing.
    """
    printed = _printed_ability(card, index)
    return card.name if printed is None else printed.printed


def printed_line_without_cost(card: L5RCard, index: int) -> str:
    """The ``index``-th ability ``card``'s text prints, less the cost printed after its
    designator: what a client shows for a use that pays none of it, as a Ring's cast from hand."""
    printed = _printed_ability(card, index)
    if printed is None:
        return card.name
    if printed.cost is None:
        return printed.printed
    return printed.printed.replace(f", {printed.cost}", "", 1)


def _printed_ability(card: L5RCard, index: int) -> PrintedAbility | None:
    abilities = split_text_box(card.active_face.text).abilities
    return abilities[index] if index < len(abilities) else None


def ability_label(card: L5RCard, ability: Ability) -> str:
    """What a client shows for ``ability`` on ``card``: its own ``label`` when it has one, and
    otherwise the printed ability it implements, read off the card's text."""
    return _shown(card, ability.label, ability.printed_index)


def interrupt_label(card: L5RCard, interrupt: Interrupt[Effect]) -> str:
    """What a client shows for ``interrupt`` on ``card``, the way :func:`~.ability_label` does."""
    return _shown(card, interrupt.label, interrupt.printed_index)


def _shown(card: L5RCard, label: Label | None, index: int) -> str:
    if label is None:
        return printed_ability_line(card, index)
    return label if isinstance(label, str) else label(card, index)
