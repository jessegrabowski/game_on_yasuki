from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from numpy.random import Generator

from yasuki_core.engine.intents import Intent, IntentOp, flip_coin, roll_dice
from yasuki_core.engine.replay.serialization import decode_intent

# A shuffle records the seed its order came from rather than the order itself. 31 bits because the
# seed rides on the intent log as a plain int.
SEED_SPACE = 2**31

# The most cards one targeting may point at a card, which is also the most arrows a client draws.
MAX_TARGET_SOURCES = 32
# The most cards one count may cover, well above both armies at a battle.
MAX_COUNTED_CARDS = 200
# The largest magnitude an intent's delta or value may carry, above any honor total or tally.
WIRE_INT_LIMIT = 9999

# A client adds or removes one counter per message. Every client draws the tally token by token, so
# an unbounded step from one seat could make the board unrenderable for the whole room.
COUNTER_STEPS = (-1, 1)


class JoinRequest(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    observe: bool = False


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class ReadyRequest(BaseModel):
    ready: bool = True
    seq: int  # the snapshot the player acted from


class LoadDeckRequest(BaseModel):
    # The deck-builder export YAML, parsed server-side into dynasty/fate/pre-game name lists. The
    # cap is well above a full decklist (~3-4 KiB) but still bounded; the WS read loop allows a
    # larger frame for this message than for realtime intents (see MAX_WS_MESSAGE_SIZE).
    yaml: str = Field(min_length=1, max_length=16384)
    # Source filename the client loaded from, a fallback deck label when the YAML carries no name.
    filename: str | None = Field(None, max_length=200)


class ModerateRequest(BaseModel):
    """A seating action on one room member, named by the member id the `MEMBERS` roster gives."""

    action: Literal["SEAT", "UNSEAT", "KICK"]
    member: str = Field(max_length=16)


class TargetRequest(BaseModel):
    """Point each of ``sources`` at ``target``, a table gesture that changes no state."""

    sources: list[Annotated[str, Field(max_length=64)]] = Field(
        min_length=1, max_length=MAX_TARGET_SOURCES
    )
    target: str = Field(max_length=64)


class CountedStat(StrEnum):
    FORCE = "FORCE"
    GOLD = "GOLD"


class CountRequest(BaseModel):
    """Count a printed stat over the selected battlefield cards."""

    stat: CountedStat
    card_ids: list[Annotated[str, Field(max_length=64)]] = Field(
        min_length=1, max_length=MAX_COUNTED_CARDS
    )


class CardMove(BaseModel):
    # One card's target battlefield position within a SET_CARD_POSITIONS group move.
    id: str = Field(max_length=64)
    x: float
    y: float


class IntentEnvelope(BaseModel):
    """A game intent on the wire: an op plus whichever targets that op needs. The same shape the
    intent log persists (see ``encode_intent``). The server maps it to a core ``Intent`` and
    applies it authoritatively. Nested key targets (``to``/``deck``/``zone``) are validated
    structurally when decoded. A malformed one is rejected as a bad intent, not a protocol error.
    """

    op: IntentOp
    card_id: str | None = Field(None, max_length=64)
    card_ids: list[Annotated[str, Field(max_length=64)]] | None = Field(None, max_length=128)
    moves: list[CardMove] | None = Field(None, max_length=128)
    to: dict | None = None
    to_bottom: bool = False
    # MOVE_CARD onto the battlefield: lay the card face down and peek it back to the acting seat
    # (focusing in a duel). Ignored for any non-battlefield destination.
    face_down: bool = False
    position: list[float] | None = Field(None, max_length=2)
    deck: dict | None = None
    zone: dict | None = None
    x: float | None = None
    y: float | None = None
    delta: int | None = Field(None, ge=-WIRE_INT_LIMIT, le=WIRE_INT_LIMIT)
    value: int | None = Field(None, ge=-WIRE_INT_LIMIT, le=WIRE_INT_LIMIT)
    # SET_FORCE_COUNTER: whose counter to adjust.
    seat: Literal["P1", "P2"] | None = None
    # A card's free-text note (SET_NOTE); bounded so a note stays a short label, not a payload.
    text: str | None = Field(None, max_length=200)
    # ADJUST_COUNTER: the counter's key in the catalogue, as the intent log names it.
    name: str | None = Field(None, max_length=64)
    # SPAWN_CARD names one source to copy onto the battlefield (the server mints the card_id, so the
    # client leaves it unset). token_id: a per-card "Create" spawn of a pre-loaded creatable token.
    # source_card_id: an in-play card to duplicate. print_card_id: a database card the search dialog
    # picked, which the server resolves to a full card.
    token_id: str | None = Field(None, max_length=64)
    source_card_id: str | None = Field(None, max_length=64)
    print_card_id: str | None = Field(None, max_length=64)


def intent_from_envelope(envelope: IntentEnvelope, rng: Generator) -> Intent:
    """Build a core ``Intent`` from a validated envelope. Raises on a structurally malformed target
    (``KeyError``/``TypeError``) or an invalid combination (``ValueError``). The caller treats a
    raised error as a rejected intent.

    Parameters
    ----------
    envelope : IntentEnvelope
        The validated client message.
    rng : numpy.random.Generator
        The acting seat's stream. Every randomizer is resolved here rather than read off the wire,
        so a player cannot choose their own shuffle order, coin or die face. Only a randomizer
        draws, so the stream advances once per randomizer rather than once per intent.
    """
    match envelope.op:
        case IntentOp.FLIP_COIN:
            return flip_coin(rng)
        case IntentOp.ROLL_DICE:
            return roll_dice(rng) if envelope.value is None else roll_dice(rng, envelope.value)
        case IntentOp.SHUFFLE:
            seed = int(rng.integers(SEED_SPACE))
        case IntentOp.ADJUST_COUNTER if envelope.delta not in COUNTER_STEPS:
            raise ValueError("a counter moves one token at a time")
        case _:
            seed = None
    return decode_intent(
        {
            "op": envelope.op.value,
            "card_id": envelope.card_id,
            "card_ids": envelope.card_ids,
            "moves": None if envelope.moves is None else [[m.id, m.x, m.y] for m in envelope.moves],
            "to": envelope.to,
            "to_bottom": envelope.to_bottom,
            "face_down": envelope.face_down,
            "position": envelope.position,
            "deck": envelope.deck,
            "zone": envelope.zone,
            "x": envelope.x,
            "y": envelope.y,
            "seed": seed,
            "delta": envelope.delta,
            "value": envelope.value,
            "seat": envelope.seat,
            "text": envelope.text,
            "name": envelope.name,
            "token_id": envelope.token_id,
            "source_card_id": envelope.source_card_id,
        }
    )


class ClientMessage(BaseModel):
    type: Literal[
        "JOIN",
        "INTENT",
        "CHAT",
        "LOAD_DECK",
        "READY",
        "RESET",
        "TAKE_FAVOR",
        "MODERATE",
        "TARGET",
        "COUNT",
        "PING",
    ]
    room: str = Field(max_length=64)
    join: JoinRequest | None = None
    intent: IntentEnvelope | None = None
    chat: ChatRequest | None = None
    load_deck: LoadDeckRequest | None = None
    ready: ReadyRequest | None = None
    moderate: ModerateRequest | None = None
    target: TargetRequest | None = None
    count: CountRequest | None = None
    since_seq: int | None = None


class ServerHello(BaseModel):
    type: Literal["HELLO"] = "HELLO"
    room: str
    you: str
    your_seat: str | None = None
    your_member: str
    players: list[str]
    seq: int


class RoomMember(BaseModel):
    id: str
    name: str
    seated: bool
    # A seat kept mid-game for a member not playing it, gone or watching, until a new game.
    held: bool
    # An admin holds the host's tools, and no one may kick or mute them.
    admin: bool


class ServerMembers(BaseModel):
    """Everyone in the room: each seat's player, playing or held, then each observer."""

    type: Literal["MEMBERS"] = "MEMBERS"
    room: str
    host: str | None
    open_seats: int
    members: list[RoomMember]


class ServerSnapshot(BaseModel):
    type: Literal["SNAPSHOT"] = "SNAPSHOT"
    room: str
    snapshot: dict  # per-viewer redacted view (see snapshot.serialize_snapshot)


class ServerError(BaseModel):
    type: Literal["ERROR"] = "ERROR"
    room: str
    message: str
    # A debug-level error (e.g. a rejected intent) the client only surfaces when its debug flag is
    # on; the authoritative SNAPSHOT revert is the player's real feedback. Default false means
    # user-facing.
    debug: bool = False


class ChatPart(BaseModel):
    text: str
    # Where the text links to, or None for prose.
    url: str | None = None


class ServerChat(BaseModel):
    type: Literal["CHAT"] = "CHAT"
    room: str
    # ``from`` is a Python keyword, so the field is ``sender`` and serializes to "from" on the wire.
    sender: str = Field(serialization_alias="from")
    member: str
    text: str
    # A judge's ruling as runs of prose and links to the sections and cards it cites. A player's
    # line is plain text, and is sent without the field.
    parts: list[ChatPart] | None = None


class ServerJudging(BaseModel):
    type: Literal["JUDGING"] = "JUDGING"
    room: str
    # Whether the judge is working on a question asked in the room, and the name of the model it
    # waits on while it is.
    working: bool
    model: str | None = None


class ServerTarget(BaseModel):
    """A seat pointing ``sources`` at ``target``, which every client draws as a fading arrow."""

    type: Literal["TARGET"] = "TARGET"
    room: str
    seat: str
    sources: list[str]
    target: str


class ServerLog(BaseModel):
    type: Literal["LOG"] = "LOG"
    room: str
    # Ordered segments: {"text": str} for prose, {"card_id": str, "name": str} for a card link.
    parts: list[dict]
    # A tree drawn under the line, as {"depth": int, "parts": [...], "value": int, "counts": bool}
    # rows in reading order. Only a count carries one.
    rows: list[dict] | None = None


class ServerDeckContents(BaseModel):
    """A deck's full ordered contents, delivered to its owner alone in response to a SEARCH_DECK.

    The normal SNAPSHOT redacts deck order, so this is the one message that reveals a deck's cards,
    and only ever to the player who owns it. ``cards`` is top-of-deck first: index 0 is the card
    that would be drawn next. ``deck`` carries the owning seat and side (e.g. ``{"owner": "P1",
    "side": "FATE"}``) so the client can label the dialog and route a pulled card.
    """

    type: Literal["DECK_CONTENTS"] = "DECK_CONTENTS"
    room: str
    deck: dict
    cards: list[dict]


ServerMessage = (
    ServerHello
    | ServerSnapshot
    | ServerError
    | ServerChat
    | ServerJudging
    | ServerLog
    | ServerTarget
    | ServerDeckContents
)
