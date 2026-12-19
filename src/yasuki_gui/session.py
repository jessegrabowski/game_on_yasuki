from pathlib import Path

from numpy.random import Generator, default_rng

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.setup import setup_seat
from yasuki_core.engine.table import TableState
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.factory import ResolvedDeck
from yasuki_core.game_pieces.prints import (
    ActionPrint,
    AttachmentPrint,
    CardPrint,
    EventPrint,
    HoldingPrint,
    PersonalityPrint,
    RingPrint,
    StrongholdPrint,
)

# Bundled in the repo so the desktop has a real board out of the box. Rendering a deck's art needs
# the set images on disk (SETS_DIR / YASUKI_SETS_DIR).
_DECKS_DIR = Path(__file__).parent / "assets" / "decks"
DEMO_DECK_PATH = _DECKS_DIR / "spider_oni_control.yaml"

# The decks dealt on launch, two Three Dynasties starters to match the ruleset the client opens on.
HUMAN_DECK_PATH = _DECKS_DIR / "three_dynasties_unicorn_starter.yaml"
OPPONENT_DECK_PATH = _DECKS_DIR / "three_dynasties_lion_starter.yaml"

# A placeholder deck large enough to fill four provinces and draw an opening hand with cards to
# spare. Real decks will come from the database once campaign loading lands; this keeps the client
# launchable with no PostgreSQL connection.
_DYNASTY_PER_SEAT = 14
_FATE_PER_SEAT = 14

_DYNASTY_CYCLE: tuple[tuple[type[CardPrint], str], ...] = (
    (PersonalityPrint, "Personality"),
    (HoldingPrint, "Holding"),
    (PersonalityPrint, "Personality"),
    (EventPrint, "Event"),
)
_FATE_CYCLE: tuple[tuple[type[CardPrint], str], ...] = (
    (ActionPrint, "Strategy"),
    (AttachmentPrint, "Item"),
    (RingPrint, "Ring"),
)


def _resolved_demo_deck(seat: PlayerId) -> ResolvedDeck:
    """Fabricate a placeholder resolved deck for one seat without touching the database."""
    prefix = seat.name
    dynasty: list[L5RCard] = []
    for i in range(_DYNASTY_PER_SEAT):
        print_cls, label = _DYNASTY_CYCLE[i % len(_DYNASTY_CYCLE)]
        dynasty.append(
            L5RCard.of(
                print_cls,
                id=f"{prefix}-D{i}",
                printed_id=f"{prefix}-D{i}",
                name=f"{label} {i + 1}",
                side=Side.DYNASTY,
                owner=seat,
            )
        )
    # One Legacy holding so the Legacy rulebook ability has something to find; without it every
    # Legacy search would whiff and lose the game.
    dynasty.append(
        L5RCard.of(
            HoldingPrint,
            id=f"{prefix}-LEG",
            printed_id=f"{prefix}-LEG",
            name="Ancestral Shrine",
            side=Side.DYNASTY,
            owner=seat,
            keywords=("Legacy",),
        )
    )
    # A Millet Farm so the activated-ability path is exercisable: once recruited it can bow to give
    # a Farm (itself, at least) +2 Gold Production.
    dynasty.append(
        L5RCard.of(
            HoldingPrint,
            id=f"{prefix}-MILLET",
            name="Millet Farm",
            side=Side.DYNASTY,
            owner=seat,
            printed_id="millet_farm",
            keywords=("Farm",),
            gold_cost=1,
            gold_production=1,
        )
    )
    fate: list[L5RCard] = []
    for i in range(_FATE_PER_SEAT):
        print_cls, label = _FATE_CYCLE[i % len(_FATE_CYCLE)]
        fate.append(
            L5RCard.of(
                print_cls,
                id=f"{prefix}-F{i}",
                printed_id=f"{prefix}-F{i}",
                name=f"{label} {i + 1}",
                side=Side.FATE,
                owner=seat,
            )
        )
    stronghold = L5RCard.of(
        StrongholdPrint,
        id=f"{prefix}-SH",
        printed_id=f"{prefix}-SH",
        name=f"{prefix} Stronghold",
        side=Side.STRONGHOLD,
        owner=seat,
        starting_honor=10,
        gold_production=8,
    )
    return ResolvedDeck(pre_game=[stronghold], dynasty=dynasty, fate=fate)


def build_demo_state(rng: Generator | None = None) -> tuple[TableState, PlayerId]:
    """Build a fully set-up two-seat table from placeholder decks, returning it and the human seat.

    The human plays P1. P2 is the AI-reserved opponent, dealt the same way so the board is
    populated on both sides.

    Parameters
    ----------
    rng : numpy.random.Generator, optional
        Split into one stream per seat, so a seeded generator lays out the same board: what a
        test pins. Default None, which deals from system entropy, so each launch opens
        differently.
    """
    state = TableState.empty_two_seat("You", "Opponent")
    deal = default_rng() if rng is None else rng
    seat_rngs = dict(zip(PlayerId, deal.spawn(len(PlayerId)), strict=True))
    for seat in PlayerId:
        setup_seat(state, seat, _resolved_demo_deck(seat), rng=seat_rngs[seat])
    state.validate()
    return state, PlayerId.P1
