from dataclasses import asdict, dataclass

from yasuki_core.engine.intent_handlers import locked_ops
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.redaction import ViewSnapshot, HiddenCard
from yasuki_core.engine.table import ZoneKey, DeckKey, AttachTarget
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.prints import SenseiPrint, StrongholdPrint, WindPrint

_PREGAME_PRINTS = (StrongholdPrint, SenseiPrint, WindPrint)


@dataclass(frozen=True, slots=True)
class SeatStatus:
    deck: str | None
    wants_new_game: bool


_EMPTY_SEAT = SeatStatus(deck=None, wants_new_game=False)


@dataclass(frozen=True, slots=True)
class RoomStatus:
    """The room's pre-game state, which lives on the room and not on the table: whether the table
    is dealt, and for each played seat the deck its player loaded and their new-game vote."""

    dealt: bool
    seats: dict[PlayerId, SeatStatus]


def _zone_key_str(key: ZoneKey) -> str:
    base = f"{key.owner.name}:{key.role.value}"
    return f"{base}:{key.idx}" if key.idx is not None else base


def _deck_key_str(key: DeckKey) -> str:
    return f"{key.owner.name}:{key.side.value.lower()}"


def _attach_target(target: AttachTarget) -> dict:
    """Encode an attachment's parent for the client: a card target as ``{"card": id}``, a province
    target as ``{"province": "P1:province:0"}``. The discriminant keeps the two unambiguous even
    though a flattened zone string could never collide with a card id."""
    if isinstance(target, ZoneKey):
        return {"province": _zone_key_str(target)}
    return {"card": target}


def _controller(snapshot: ViewSnapshot, view: L5RCard | HiddenCard) -> dict:
    """The seat controlling ``view``, as a payload fragment, or nothing when its owner does."""
    card_id = view.card_id if isinstance(view, HiddenCard) else view.id
    seat = snapshot.controllers.get(card_id)
    return {} if seat is None else {"controller": seat.name}


def _card(
    view: L5RCard | HiddenCard,
    peeked_ids: frozenset[str] = frozenset(),
    token_names: dict[str, str] | None = None,
) -> dict:
    """Encode a viewer's card as the client renders it. A ``HiddenCard`` becomes a back stub
    carrying no identity. A full card carries the presented face's name and art plus its flags. A
    double-faced card also carries its back link and which face is showing, so the client can
    render the flip.

    The ``shown`` flag marks a card the owner has made public-facing (render a public indicator).
    The ``peeked`` flag, set from ``peeked_ids``, marks one this viewer sees only through their
    own peek (render the private-peek cue). A hidden stub carries neither, since the viewer
    cannot see it at all.

    Parameters
    ----------
    view : L5RCard or HiddenCard
        The card or back stub to encode.
    peeked_ids : frozenset of str, optional
        Ids the viewer sees solely by peeking, from the snapshot. Default empty.
    token_names : dict mapping str to str, optional
        Creatable-token card id to display name. When given, a card that creates tokens carries a
        ``creates`` list of ``{id, name}`` for the per-card "Create" menu. Default none.
    """
    if isinstance(view, HiddenCard):
        return {
            "id": view.card_id,
            "side": view.side.value,
            "owner": view.owner.name if view.owner is not None else None,
            "token": False,
            "hidden": True,
            # Rides the stub so the owner keeps the reveal outline on their own shown
            # face-down card.
            "shown": view.shown,
        }
    face = view.active_face
    card = {
        "id": view.id,
        "card_id": view.printed.printed_id,
        "name": face.name,
        "img": face.image_front.as_posix() if face.image_front is not None else None,
        "card_type": face.card_type,
        "side": face.side.value,
        "owner": view.owner.name,
        "pregame": isinstance(view.printed, _PREGAME_PRINTS),
        "token": view.is_token,
        "bowed": view.bowed,
        "face_up": view.face_up,
        "dishonorable": view.dishonorable,
        "shown": view.shown,
        "peeked": view.id in peeked_ids,
        "hidden": False,
    }
    if locked := locked_ops(view):
        # Present only on a card that refuses something, so an ordinary card carries no extra bytes.
        card["locked"] = sorted(op.value for op in locked)
    if view.printed.back_card_id is not None:
        card["back_card_id"] = view.printed.back_card_id
        card["showing_back"] = view.showing_back
    if face.art_swap is not None:
        card["art"] = face.art_swap
    if view.note:
        card["note"] = view.note
    if view.counters:
        card["counters"] = dict(view.counters)
    if view.grants:
        card["grants"] = list(view.grants)
    if token_names and view.creates:
        card["creates"] = [{"id": tid, "name": token_names.get(tid, tid)} for tid in view.creates]
    return card


def serialize_deck_cards(cards: list[L5RCard]) -> list[dict]:
    """Serialize a deck's cards for delivery to its owner, top of deck first.

    Only the deck's owner ever receives this, so each card is encoded at full identity (no
    redaction). Index 0 is the top card, the next one drawn.

    Parameters
    ----------
    cards : list of L5RCard
        The deck's cards, bottom-first as stored on the table.
    """
    return [_card(card) for card in reversed(cards)]


def serialize_snapshot(
    snapshot: ViewSnapshot, *, room: RoomStatus, token_names: dict[str, str] | None = None
) -> dict:
    """Serialize a redacted ``ViewSnapshot`` and the room's ``RoomStatus`` to the JSON-ready shape
    the board client renders from.

    Cards the viewer may not identify are already ``HiddenCard`` stubs in the snapshot, so this
    serializer cannot leak an identity it was not handed. Zone and deck keys are flattened to stable
    strings (``"P1:province:0"``, ``"P2:fate"``).

    ``token_names`` maps a creatable-token card id to its display name. When given, a battlefield or
    province card that creates tokens carries a ``creates`` list for the per-card "Create" menu (a
    face-down province card is a ``HiddenCard`` stub, so its creations stay concealed).

    Every viewer gets each seat's deck name, which the load already announced in the game log. A
    seat nobody plays has no deck and no vote.
    """
    return {
        "seq": snapshot.seq,
        "your_seat": snapshot.viewer.name if snapshot.viewer is not None else None,
        "force_counter_shown": snapshot.force_counter_shown,
        "dealt": room.dealt,
        "seats": {
            seat.name: {
                "name": view.name,
                "honor": view.honor,
                "force_counter": view.force_counter,
                "force_counter_open": view.force_counter_open,
                "ready": view.ready,
                "connected": view.connected,
                "avatar": view.avatar,
                **asdict(room.seats.get(seat, _EMPTY_SEAT)),
            }
            for seat, view in snapshot.seats.items()
        },
        "zones": {
            _zone_key_str(key): [
                _card(card, snapshot.peeked_ids, token_names) for card in zone.cards
            ]
            for key, zone in snapshot.zones.items()
        },
        "decks": {
            _deck_key_str(key): {
                "count": deck.count,
                "top": _card(deck.top) if deck.top is not None else None,
            }
            for key, deck in snapshot.decks.items()
        },
        "battlefield": [
            {
                **_card(entry.card, snapshot.peeked_ids, token_names),
                # Only a card's controller may act on it (CR, Card control), and control exists
                # only in play, so the battlefield is the one place it is sent. Absent for a card
                # its owner still controls, which is the ordinary case.
                **_controller(snapshot, entry.card),
                "x": entry.pos.x,
                "y": entry.pos.y,
            }
            for entry in snapshot.battlefield
        ],
        "attachments": {
            child_id: _attach_target(target) for child_id, target in snapshot.attachments.items()
        },
    }
