from collections.abc import Callable, Sequence
from typing import NamedTuple

from yasuki_core.engine.rules.stats.calculation import printed_stat
from yasuki_core.engine.rules.stats.card_values import effective_force
from yasuki_core.engine.rules.stats.keyword_grants import effective_keywords
from yasuki_core.engine.rules.state import GameState
from yasuki_core.engine.rules.units.membership import attachments_of
from yasuki_core.engine.rules.vocabulary import keywords
from yasuki_core.engine.rules.vocabulary.modifiers import Stat
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import AttachmentType
from yasuki_core.game_pieces.prints import AttachmentPrint, PersonalityPrint


def is_follower(card: L5RCard) -> bool:
    """Whether ``card`` is a Follower, wherever it is."""
    return (
        isinstance(card.printed, AttachmentPrint)
        and card.printed.attachment_type is AttachmentType.FOLLOWER
    )


def followers_of(game: GameState, personality: L5RCard) -> tuple[L5RCard, ...]:
    """The Followers in ``personality``'s unit, in the order they were attached.

    Followers alone, because the rules ask about them alone: they stand in the unit and carry a
    Force of their own, while an Item or Spell hands the Personality a modifier instead.
    """
    return tuple(
        card
        for card in attachments_of(game, personality)
        if card.attachment_type is AttachmentType.FOLLOWER
    )


def unit_force(game: GameState, personality: L5RCard, *, in_battle_resolution: bool = False) -> int:
    """The total Force of ``personality``'s unit (CR, Unit and Army Force).

    Outside battle resolution the total counts every card in the unit, bowed or not. Inside it, a
    bowed Personality and a bowed Follower contribute nothing unless they are Elite (ShE datasheet,
    Elite), while a bowed Item still gives its Force modifier to the Personality, so an Item's
    Force survives its own bowing but not its Personality's, riding on him either way.

    Parameters
    ----------
    game : GameState
        The board to read.
    personality : L5RCard
        The Personality whose unit is totalled. A card with nothing attached is a unit of one.
    in_battle_resolution : bool, optional
        Whether the total is being taken during a battle's resolution, which is the only time bowing
        changes it. Default False.
    """
    # An Item's modifier is already inside the Personality's effective Force, so dropping him drops
    # what his Items lend him, which is what the rule says happens.
    return _unit_total(
        personality,
        followers_of(game, personality),
        personality_force=effective_force(game, personality),
        follower_force=lambda follower: effective_force(game, follower),
        is_elite=lambda card: keywords.ELITE in effective_keywords(game, card),
        in_battle_resolution=in_battle_resolution,
    )


class ForceContribution(NamedTuple):
    """One card's printed Force as a unit total takes it, and whether it counts toward that total."""

    card: L5RCard
    force: int
    counts: bool


def printed_unit_contributions(
    personality: L5RCard,
    attachments: Sequence[L5RCard],
    *,
    in_battle_resolution: bool,
) -> tuple[ForceContribution, ...]:
    """What each card in the unit ``personality`` leads with ``attachments`` brings to its printed
    Force: his own Force, each Item's and Spell's modifier, then each Follower's own Force. Bowing
    and the printed Elite keyword decide what counts as in :func:`unit_force`, so an Item or Spell
    counts exactly when its Personality does. No modifier, counter or granted keyword is read.

    Parameters
    ----------
    personality : L5RCard
        The Personality leading the unit.
    attachments : sequence of L5RCard
        The cards attached to him.
    in_battle_resolution : bool
        Whether bowed cards drop out, as they do during a battle's resolution.
    """

    def counts(card: L5RCard) -> bool:
        return _contributes(
            card,
            is_elite=lambda held: keywords.ELITE in held.keywords,
            in_battle_resolution=in_battle_resolution,
        )

    leads = counts(personality)
    return (
        ForceContribution(personality, personality.force, leads),
        *(
            ForceContribution(card, printed_stat(card, Stat.FORCE) or 0, leads)
            for card in attachments
            if not is_follower(card)
        ),
        *(
            ForceContribution(card, card.force, counts(card))
            for card in attachments
            if is_follower(card)
        ),
    )


def printed_unit_force(
    personality: L5RCard,
    attachments: Sequence[L5RCard],
    *,
    in_battle_resolution: bool,
) -> int:
    """The total of :func:`printed_unit_contributions`, with the Personality's Force and his Items'
    and Spells' modifiers floored at zero together, as a stat is (CR, Minimums and Maximums).

    Parameters
    ----------
    personality : L5RCard
        The Personality leading the unit.
    attachments : sequence of L5RCard
        The cards attached to him.
    in_battle_resolution : bool
        Whether bowed cards drop out, as they do during a battle's resolution.
    """
    counted = [
        contribution
        for contribution in printed_unit_contributions(
            personality, attachments, in_battle_resolution=in_battle_resolution
        )
        if contribution.counts
    ]
    led = sum(contribution.force for contribution in counted if not is_follower(contribution.card))
    return max(0, led) + sum(
        contribution.force for contribution in counted if is_follower(contribution.card)
    )


def _unit_total(
    personality: L5RCard,
    followers: Sequence[L5RCard],
    *,
    personality_force: int,
    follower_force: Callable[[L5RCard], int],
    is_elite: Callable[[L5RCard], bool],
    in_battle_resolution: bool,
) -> int:
    """The unit total: ``personality_force``, which includes what his Items lend him, plus each
    Follower's ``follower_force``, counting only the cards :func:`_contributes` admits."""

    def counts(card: L5RCard) -> bool:
        return _contributes(card, is_elite=is_elite, in_battle_resolution=in_battle_resolution)

    total = personality_force if counts(personality) else 0
    return total + sum(follower_force(follower) for follower in followers if counts(follower))


def _contributes(
    card: L5RCard, *, is_elite: Callable[[L5RCard], bool], in_battle_resolution: bool
) -> bool:
    """Whether ``card`` adds its Force to a unit total: always outside battle resolution, and inside
    it only unbowed or Elite."""
    return not in_battle_resolution or not card.bowed or is_elite(card)


def unit_keywords(game: GameState, personality: L5RCard) -> frozenset[str]:
    """The keywords ``personality``'s unit has: the ones he and every Follower share (CR, Unit
    keywords). A Personality with no Followers gives the unit his own.

    Items and Spells take no part. Only the Personality and Followers count. Infantry is never a
    member, since a unit is Infantry exactly when Cavalry is missing here.
    """
    shared = effective_keywords(game, personality)
    for follower in followers_of(game, personality):
        shared &= effective_keywords(game, follower)
    return shared


def in_a_unit(game: GameState, card: L5RCard) -> bool:
    """Whether ``card`` is part of a unit: a Personality, or a card attached to one (CR, Unit)."""
    return isinstance(card.printed, PersonalityPrint) or card.id in game.table.units
