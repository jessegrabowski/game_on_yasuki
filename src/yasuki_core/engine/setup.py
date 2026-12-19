from numpy.random import Generator

from yasuki_core.card_identity import card_slug
from yasuki_core.engine.ops import remove_card
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole, DeckKey, BoardPos
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.factory import ResolvedDeck
from yasuki_core.game_pieces.prints import SenseiPrint, StrongholdPrint

# The Three Dynasties Holding that starts the game in play beside the stronghold instead of in the
# Dynasty deck (CR XV.4 Three Dynasties).
BAMBOO_HARVESTERS_ID = "bamboo_harvesters"
# The Harvesters a deal adds for a seat whose decklist lists none.
_BAMBOO_HARVESTERS_ENTRY = {
    "name": "Bamboo Harvesters",
    "count": 1,
    "set_name": "Three Dynasties",
    "art": None,
}
_DECK_SECTIONS = ("pre_game", "dynasty", "fate")

# Pre-game permanents start as loose, face-up battlefield cards at a negative sentinel position; the
# client recognizes an unplaced pre-game card and lays it out next to that seat's dynasty deck,
# after which a drag gives it a real on-board position.
PREGAME_UNPLACED = BoardPos(-1.0, -1.0)


def setup_seat(
    state: TableState,
    seat: PlayerId,
    resolved: ResolvedDeck,
    *,
    rng: Generator,
) -> None:
    """Build ``seat``'s table slice from its resolved deck and deal its opening table.

    Load the dynasty and fate cards into their decks face-down, shuffling each from the given
    generator, open the stronghold's provinces and fill each one face-down from the dynasty deck,
    draw the stronghold's ``starting_hand_size`` fate cards face-up into the hand, deal the pre-game
    cards (stronghold, sensei, wind, Bamboo Harvesters) face-up onto the battlefield as loose cards,
    set the seat's starting honor from its stronghold and senseis, and register every card in the
    table's identity map. The discards and banishes stay empty, and no deck legality is enforced (a
    manual sandbox).

    Parameters
    ----------
    state : TableState
        The table to populate in place.
    seat : PlayerId
        The seat being set up.
    resolved : ResolvedDeck
        The seat's cards, as produced by ``resolve_decklist``.
    rng : numpy.random.Generator
        Split into one stream per deck, so how far one shuffle draws cannot move the other.
    """
    dynasty_rng, fate_rng = rng.spawn(2)
    _load_deck(state, DeckKey(seat, Side.DYNASTY), resolved.dynasty, dynasty_rng)
    _load_deck(state, DeckKey(seat, Side.FATE), resolved.fate, fate_rng)
    for idx in range(_province_count(resolved)):
        state.zones[ZoneKey(seat, ZoneRole.PROVINCE, idx)] = ProvinceZone(owner=seat)
    _place_pregame(state, seat, resolved.pre_game)
    state.seats[seat].honor = _starting_honor(resolved)
    _fill_provinces(state, seat)
    _draw_starting_hand(state, seat, _starting_hand_size(resolved))


def _stronghold(resolved: ResolvedDeck) -> L5RCard | None:
    """The deck's stronghold pre-game card, or None if it has none."""
    return next(
        (card for card in resolved.pre_game if isinstance(card.printed, StrongholdPrint)), None
    )


def _province_count(resolved: ResolvedDeck) -> int:
    """The stronghold's province count, or the class default when there's no stronghold."""
    stronghold = _stronghold(resolved)
    if stronghold is not None:
        return stronghold.province_count
    return StrongholdPrint.__dataclass_fields__["province_count"].default


def _starting_honor(resolved: ResolvedDeck) -> int:
    """The seat's opening honor: its stronghold's, raised or lowered by every sensei.

    Honor is a seat scalar read once here, not a card stat anything reads again, so it is summed
    rather than granted the way the sensei's other characteristics are. A deck with no stronghold
    opens at zero, which is the same rule those grants follow. A sensei with nothing to modify
    contributes nothing.
    """
    stronghold = _stronghold(resolved)
    if stronghold is None:
        return 0
    return stronghold.starting_honor + sum(
        card.starting_honor for card in resolved.pre_game if isinstance(card.printed, SenseiPrint)
    )


def _starting_hand_size(resolved: ResolvedDeck) -> int:
    """The stronghold's starting hand size, or the class default when there's no stronghold."""
    stronghold = _stronghold(resolved)
    if stronghold is not None:
        return stronghold.starting_hand_size
    return StrongholdPrint.__dataclass_fields__["starting_hand_size"].default


def _fill_provinces(state: TableState, seat: PlayerId) -> None:
    """Fill every empty province face-down from the seat's dynasty deck."""
    dynasty = state.decks[DeckKey(seat, Side.DYNASTY)]
    for key, zone in state.zones.items():
        if key.owner == seat and key.role is ZoneRole.PROVINCE and zone.has_capacity():
            card = dynasty.draw_one()
            if card is None:
                break
            card.turn_face_down()
            zone.add(card)


def _draw_starting_hand(state: TableState, seat: PlayerId, count: int) -> None:
    """Draw ``count`` fate cards face-up into the seat's hand, stopping if the deck runs dry."""
    fate = state.decks[DeckKey(seat, Side.FATE)]
    hand = state.zones[ZoneKey(seat, ZoneRole.HAND)]
    for _ in range(count):
        card = fate.draw_one()
        if card is None:
            break
        card.turn_face_up()
        hand.add(card)


def flip_second_player_stronghold(
    state: TableState, seats: tuple[PlayerId, PlayerId], *, rng: Generator
) -> PlayerId:
    """Resolve turn order by honor and flip the second player's stronghold to its back face.

    The lower-honor seat goes second. Flip its stronghold to the back side, but only when that
    stronghold actually has a back face (single-faced strongholds are left front-up). Two seats on
    equal honor are separated by a draw. Return the seat that goes second.

    Parameters
    ----------
    state : TableState
        The table, already set up for both seats.
    seats : tuple of PlayerId
        The two seated players to compare.
    rng : numpy.random.Generator
        Breaks an honor tie.
    """
    loser = _lower_honor_seat(state, seats)
    if loser is None:
        loser = seats[int(rng.integers(len(seats)))]
    stronghold = _find_stronghold(state, loser)
    if stronghold is not None and stronghold.printed.back_card_id is not None:
        stronghold.flip_face()
    return loser


def is_bamboo_harvesters(entry: dict) -> bool:
    """Whether a decklist entry names Bamboo Harvesters."""
    return card_slug(entry["name"]) == BAMBOO_HARVESTERS_ID


def with_bamboo_harvesters(parsed: dict) -> dict:
    """``parsed`` with its Bamboo Harvesters in the pre-game section: the entry the player listed,
    moved there from whichever section holds it, or a Three Dynasties copy when no section lists
    one. The Harvesters never starts the game in the deck (CR XV.4 Three Dynasties), so one listed
    under Dynasty is still dealt beside the stronghold."""
    listed = next(
        (
            entry
            for section in _DECK_SECTIONS
            for entry in parsed[section]
            if is_bamboo_harvesters(entry)
        ),
        _BAMBOO_HARVESTERS_ENTRY,
    )
    rest = {
        section: [entry for entry in parsed[section] if not is_bamboo_harvesters(entry)]
        for section in _DECK_SECTIONS
    }
    return {**parsed, **rest, "pre_game": [*rest["pre_game"], listed]}


def settle_bamboo_harvesters(
    state: TableState, seats: tuple[PlayerId, ...], *, second: PlayerId | None = None
) -> None:
    """Bow every Bamboo Harvesters dealt onto the battlefield, and take the first player's off the
    table once turn order between two seats is known.

    The Harvesters begins the game in play, bowed, for a player with Courtesy, one who did not go
    first, and otherwise remains out of play (CR XV.4 Three Dynasties).

    Parameters
    ----------
    state : TableState
        The table, already set up for every seat.
    seats : tuple of PlayerId
        The seated players. Turn order is decided only between exactly two.
    second : PlayerId, optional
        The seat going second, for a caller that has settled turn order. Default None, which reads
        it from Family Honor and on a tie leaves turn order to the players, so both seats keep
        theirs.
    """
    harvesters = [
        card for card in state.battlefield.cards if card.printed_id == BAMBOO_HARVESTERS_ID
    ]
    for card in harvesters:
        card.bow()
    if len(seats) != 2:
        return
    if second is None:
        second = _lower_honor_seat(state, seats)
    if second is None:
        return
    for card in harvesters:
        if card.owner != second:
            remove_card(state, card)


def _lower_honor_seat(state: TableState, seats: tuple[PlayerId, PlayerId]) -> PlayerId | None:
    """The seat with less Family Honor, which goes second, or None on a tie."""
    first, second = seats
    honor_first, honor_second = state.seats[first].honor, state.seats[second].honor
    if honor_first == honor_second:
        return None
    return first if honor_first < honor_second else second


def _find_stronghold(state: TableState, seat: PlayerId) -> L5RCard | None:
    """The seat's stronghold among its loose battlefield cards, or None."""
    return next(
        (
            card
            for card in state.battlefield.cards
            if isinstance(card.printed, StrongholdPrint) and card.owner == seat
        ),
        None,
    )


def _place_pregame(state: TableState, seat: PlayerId, cards: list[L5RCard]) -> None:
    for card in cards:
        card.turn_face_up()
        state.cards_by_id[card.id] = card
        state.battlefield.add(card)
        state.positions[card.id] = PREGAME_UNPLACED


def _load_deck(state: TableState, key: DeckKey, cards: list[L5RCard], rng: Generator) -> None:
    for card in cards:
        card.turn_face_down()
        state.cards_by_id[card.id] = card
    deck = state.decks[key]
    deck.cards = list(cards)
    deck.shuffle(rng)
