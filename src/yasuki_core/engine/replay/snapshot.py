from dataclasses import dataclass, field, replace

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.engine.table import TableState, SeatInfo, ZoneKey, DeckKey, BoardPos, Location
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.engine.replay.serialization import (
    encode_print,
    decode_print,
    encode_card,
    decode_card,
    encode_zone_key,
    decode_zone_key,
    encode_deck_key,
    decode_deck_key,
    encode_seat,
    decode_seat,
    encode_attach_target,
    decode_attach_target,
    encode_location,
    decode_location,
)
from yasuki_core.game_pieces.prints import CardPrint

# The start-of-game table snapshot: a deep-copied capture of a dealt table, the rebuild that
# turns it back into a live TableState, and its JSON codec: a product-neutral foundation the
# manual sim's intent log and the rules layer's game log both seed a replay from.


@dataclass(slots=True)
class InitialRecord:
    """A complete table snapshot that seeds a replay.

    Captures the full state at the log head: seats, every owned zone and deck with its ordered
    contents, and the battlefield with positions, so a replay rebuilds the table exactly and then
    folds the recorded tape onto it.

    Attributes
    ----------
    seats : dict mapping PlayerId to SeatInfo
        Each seat's status (name, honor, ready, connected).
    decklists : dict mapping DeckKey to list of L5RCard
        The ordered contents of each fate and dynasty deck.
    zones : dict mapping ZoneKey to list of L5RCard
        The contents of every owned zone, including provinces.
    battlefield : list of L5RCard
        The shared battlefield's cards.
    positions : dict mapping str to BoardPos
        Battlefield card positions, keyed by card id.
    attachments : dict mapping str to (str or ZoneKey)
        Presentation stacking, keyed by the card on top, mapping to the card or province it sits
        behind.
    units : dict mapping str to str
        Unit membership, keyed by attached card id and naming the Personality it is attached to.
    province_attachments : dict mapping str to ZoneKey
        Regions and Fortifications attached to a province, keyed by card id.
    locations : dict mapping str to Location
        Where each card in play stands, keyed by card id.
    controllers : dict mapping str to PlayerId
        Which seat controls each card in play, keyed by card id, for a card controlled by a seat
        that does not own it. Partial, so a card with no entry is controlled by its owner.
    province_counters : dict mapping ZoneKey to a dict of str to int
        Counters resting on a Province rather than on a card, keyed by the Province's zone key.
    next_province_id : dict mapping PlayerId to int
        The least id each seat's next Province may take, so a rebuilt table never reissues a
        destroyed Province's id.
    creatable_tokens : dict mapping str to CardPrint
        Token templates the loaded decks can create, keyed by token card id, so a replayed token
        spawn resolves against the same templates without a database call.
    force_counter_shown : bool
        Whether the table showed the seats' Force counters.
    setup_seeds : dict mapping str to int
        Named RNG seeds used during setup that no logged entry carries.
    """

    seats: dict[PlayerId, SeatInfo]
    decklists: dict[DeckKey, list[L5RCard]]
    zones: dict[ZoneKey, list[L5RCard]] = field(default_factory=dict)
    battlefield: list[L5RCard] = field(default_factory=list)
    positions: dict[str, BoardPos] = field(default_factory=dict)
    attachments: dict[str, str | ZoneKey] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    province_attachments: dict[str, ZoneKey] = field(default_factory=dict)
    locations: dict[str, Location] = field(default_factory=dict)
    controllers: dict[str, PlayerId] = field(default_factory=dict)
    province_counters: dict[ZoneKey, dict[str, int]] = field(default_factory=dict)
    next_province_id: dict[PlayerId, int] = field(default_factory=dict)
    creatable_tokens: dict[str, CardPrint] = field(default_factory=dict)
    force_counter_shown: bool = False
    setup_seeds: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_state(
        cls, state: TableState, setup_seeds: dict[str, int] | None = None
    ) -> "InitialRecord":
        """Snapshot ``state`` into an initial record, deep-copying every card so later in-place
        mutation of the live table never touches the snapshot.

        Parameters
        ----------
        state : TableState
            The table to capture.
        setup_seeds : dict mapping str to int, optional
            Named setup seeds to record. Default empty.
        """
        return cls(
            seats={pid: replace(info) for pid, info in state.seats.items()},
            decklists={
                key: [replace(card) for card in deck.cards] for key, deck in state.decks.items()
            },
            zones={
                key: [replace(card) for card in zone.cards] for key, zone in state.zones.items()
            },
            battlefield=[replace(card) for card in state.battlefield.cards],
            positions=dict(state.positions),
            attachments=dict(state.attachments),
            units=dict(state.units),
            province_attachments=dict(state.province_attachments),
            locations=dict(state.locations),
            controllers=dict(state.controllers),
            province_counters={key: dict(held) for key, held in state.province_counters.items()},
            next_province_id=dict(state.next_province_id),
            creatable_tokens=dict(state.creatable_tokens),
            force_counter_shown=state.force_counter_shown,
            setup_seeds=dict(setup_seeds or {}),
        )


def build_initial_state(initial: InitialRecord) -> TableState:
    """Rebuild a full ``TableState`` from an initial record: the recorded seats, decks, zones,
    battlefield, and positions, with every card deep-copied so the record stays pristine and
    repeated builds are independent."""
    state = TableState.empty_two_seat()
    for pid, info in initial.seats.items():
        state.seats[pid] = replace(info)
    for key, cards in initial.decklists.items():
        state.decks[key].cards = _restore_cards(state, cards)
    for key, cards in initial.zones.items():
        zone = state.zones.get(key)
        if zone is None:
            zone = ProvinceZone(owner=key.owner)  # provinces are the only on-demand zone
            state.zones[key] = zone
        zone.cards = _restore_cards(state, cards)
    state.battlefield.cards = _restore_cards(state, initial.battlefield)
    state.positions = dict(initial.positions)
    state.attachments = dict(initial.attachments)
    state.units = dict(initial.units)
    state.province_attachments = dict(initial.province_attachments)
    state.locations = dict(initial.locations)
    state.controllers = dict(initial.controllers)
    state.province_counters = {key: dict(held) for key, held in initial.province_counters.items()}
    state.next_province_id = dict(initial.next_province_id)
    state.creatable_tokens = dict(initial.creatable_tokens)
    state.force_counter_shown = initial.force_counter_shown
    return state


def _restore_cards(state: TableState, cards: list[L5RCard]) -> list[L5RCard]:
    copied = [replace(card) for card in cards]
    for card in copied:
        state.cards_by_id[card.id] = card
    return copied


def encode_initial(initial: InitialRecord) -> dict:
    """Encode an ``InitialRecord`` to JSON-ready plain data."""
    return {
        "seats": [
            {"seat": pid.name, "info": encode_seat(info)} for pid, info in initial.seats.items()
        ],
        "decklists": [
            {"deck": encode_deck_key(key), "cards": [encode_card(card) for card in cards]}
            for key, cards in initial.decklists.items()
        ],
        "zones": [
            {"zone": encode_zone_key(key), "cards": [encode_card(card) for card in cards]}
            for key, cards in initial.zones.items()
        ],
        "battlefield": [encode_card(card) for card in initial.battlefield],
        "positions": {card_id: [pos.x, pos.y] for card_id, pos in initial.positions.items()},
        "attachments": {
            card_id: encode_attach_target(target) for card_id, target in initial.attachments.items()
        },
        "units": dict(initial.units),
        "province_attachments": {
            card_id: encode_zone_key(zone) for card_id, zone in initial.province_attachments.items()
        },
        "locations": {
            card_id: encode_location(location) for card_id, location in initial.locations.items()
        },
        "controllers": {card_id: seat.name for card_id, seat in initial.controllers.items()},
        "province_counters": [
            [encode_zone_key(key), dict(held)] for key, held in initial.province_counters.items()
        ],
        "next_province_id": {seat.name: least for seat, least in initial.next_province_id.items()},
        "creatable_tokens": {
            tid: encode_print(printed) for tid, printed in initial.creatable_tokens.items()
        },
        "force_counter_shown": initial.force_counter_shown,
        "setup_seeds": dict(initial.setup_seeds),
    }


def decode_initial(payload: dict) -> InitialRecord:
    """Rebuild the ``InitialRecord`` encoded by ``encode_initial``."""
    seats = {PlayerId[item["seat"]]: decode_seat(item["info"]) for item in payload["seats"]}
    decklists = {
        decode_deck_key(item["deck"]): [decode_card(card) for card in item["cards"]]
        for item in payload["decklists"]
    }
    zones = {
        decode_zone_key(item["zone"]): [decode_card(card) for card in item["cards"]]
        for item in payload["zones"]
    }
    battlefield = [decode_card(card) for card in payload["battlefield"]]
    positions = {card_id: BoardPos(*xy) for card_id, xy in payload["positions"].items()}
    attachments = {
        card_id: decode_attach_target(target)
        for card_id, target in payload.get("attachments", {}).items()
    }
    # Absent from a log written before the relations were split, which replays as an empty
    # unit map: correct, because nothing could attach in the rules layer then.
    units = dict(payload.get("units", {}))
    province_attachments = {
        card_id: decode_zone_key(zone)
        for card_id, zone in payload.get("province_attachments", {}).items()
    }
    locations = {
        card_id: decode_location(location)
        for card_id, location in payload.get("locations", {}).items()
    }
    controllers = {
        card_id: PlayerId[seat] for card_id, seat in payload.get("controllers", {}).items()
    }
    # A list of pairs rather than an object: a ZoneKey has no string form that round-trips as a
    # JSON key without inventing one.
    province_counters = {
        decode_zone_key(key): dict(held) for key, held in payload.get("province_counters", [])
    }
    next_province_id = {
        PlayerId[seat]: least for seat, least in payload.get("next_province_id", {}).items()
    }
    creatable_tokens = {
        tid: decode_print(printed) for tid, printed in payload.get("creatable_tokens", {}).items()
    }
    return InitialRecord(
        seats=seats,
        decklists=decklists,
        zones=zones,
        battlefield=battlefield,
        positions=positions,
        attachments=attachments,
        units=units,
        province_attachments=province_attachments,
        locations=locations,
        controllers=controllers,
        province_counters=province_counters,
        next_province_id=next_province_id,
        creatable_tokens=creatable_tokens,
        # A log without the field replays with the counters hidden.
        force_counter_shown=payload.get("force_counter_shown", False),
        setup_seeds=dict(payload["setup_seeds"]),
    )
