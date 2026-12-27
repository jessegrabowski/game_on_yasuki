from collections.abc import Callable

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.action_record import resolving_ability
from yasuki_core.engine.rules.vocabulary.actions import ActivateAbility, PlayStrategy
from yasuki_core.engine.rules.vocabulary.work import ActionNode, ResolvingNode
from yasuki_core.engine.rules.effects import (
    AskOption,
    DiscardFavor,
    Effect,
    PayFavorCost,
    Unpayable,
)
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.registrar import HandlerRegistry
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.triggers import action_performed, choice_resolver
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.game_pieces.cards import L5RCard


# What a card charges to pay somebody's Favor cost right now, or None when it cannot pay at all.
# Registered by printed id the way ``BOW_WAIVERS`` registers waivers, so a payer is a card behavior
# rather than a branch inside the cost.
FavorPayer = Callable[[GameState, L5RCard], list[Effect] | None]
FAVOR_PAYERS: HandlerRegistry[FavorPayer] = HandlerRegistry(
    "favor payers", "already pays Favor costs"
)
favor_payer = FAVOR_PAYERS.make_decorator()


FAVOR_PAYMENT = "favor_payment"
DISCARD_THE_FAVOR = "Discard the Imperial Favor"


def favor_payment_options(game: GameState, seat: PlayerId) -> dict[str, list[Effect]]:
    """Every way ``seat`` could pay a Favor cost right now, keyed by the option it reads as.

    Holding the Favor is one payer among several: Good Faith 0.4 lets a Favor action's player
    control the Favor "or have an alternate effect, substitute, or waiver".
    """
    payers: dict[str, list[Effect]] = {}
    if game.favor_holder is seat:
        payers[DISCARD_THE_FAVOR] = [DiscardFavor(seat)]
    for card in game.table.battlefield.cards:
        payer = FAVOR_PAYERS.get(card.printed_id, ruleset_name=game.ruleset.name)
        if card.owner is not seat or payer is None:
            continue
        price = payer(game, card)
        if price is not None:
            payers[card.name] = price
    return payers


def favor_cost_for_seat(game: GameState, seat: PlayerId, source_id: str) -> list[Effect]:
    """The Favor cost ``seat`` pays: discard the Favor, or take one of the offers to pay it instead.

    Every source that could pay is offered together, settled in the Pay Costs step (CR, Action
    Sequence step B). With one payer there is nothing to ask, and with none the cost is
    unpayable and the ability is never offered.
    """
    options = favor_payment_options(game, seat)
    if not options:
        return [Unpayable(f"{seat.name} has no way to pay a Favor cost")]
    if len(options) == 1:
        return [PayFavorCost(), *next(iter(options.values()))]
    return [
        PayFavorCost(),
        AskOption(seat, tuple(options), "Pay the Favor cost how?", FAVOR_PAYMENT, source_id),
    ]


def favor_cost(game: GameState, node: ActionNode, source: L5RCard) -> list[Effect]:
    """The Favor cost on ``source``'s ability, in the shape a ``Cost`` takes."""
    return favor_cost_for_seat(game, source.owner, source.id)


@choice_resolver(FAVOR_PAYMENT)
def _resolve_favor_payment(
    game: GameState,
    node: ResolvingNode | None,
    source_id: str,
    chosen: tuple[str, ...],
    seat: PlayerId,
) -> list[Effect]:
    """Charge whichever payer the seat named."""
    return favor_payment_options(game, seat).get(chosen[0], [])


def is_favor_action(game: GameState) -> bool:
    """Whether the action now resolving is a Favor action.

    True when the action pays a Favor cost. When it offers the Favor as one of two ways to pay, the
    answer is read after payment resolves, not off the announcement, since only the branch that
    takes it counts. An ability designated Favor settles it either way (ShE datasheet, The Favor
    Icon). The designator belongs to the ability, so it is read only off an action taken from one.
    """
    if action_performed(game, PayFavorCost):
        return True
    # The keyword designates an ability, so it is read only off the actions taken from the card's
    # own. A card carrying it is not turned into a Favor action by being recruited, equipped, or
    # spent, all of which are the rulebook's abilities.
    if not isinstance(game.action_record.action, ActivateAbility | PlayStrategy):
        return False
    ability = resolving_ability(game)
    if ability is not None and ability.from_rulebook:
        return False
    card = game.table.cards_by_id.get(game.action_record.action.card_id)
    return card is not None and keywords.FAVOR in effective_keywords(game, card)
