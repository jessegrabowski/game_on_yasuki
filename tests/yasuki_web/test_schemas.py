import pytest
from pydantic import ValidationError

from numpy.random import default_rng

from yasuki_core.engine.intents import flip_coin, roll_dice

from yasuki_web.schemas import (
    ChatRequest,
    ClientMessage,
    CountedStat,
    CountRequest,
    IntentEnvelope,
    intent_from_envelope,
    MAX_COUNTED_CARDS,
    MAX_TARGET_SOURCES,
    WIRE_INT_LIMIT,
    ServerChat,
    ServerDeckContents,
    ServerError,
    ServerLog,
    ServerSnapshot,
    TargetRequest,
)
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import DeckKey, ZoneKey, ZoneRole, BATTLEFIELD, BoardPos
from yasuki_core.engine.intents import (
    AdjustCounter,
    IntentOp,
    MoveCard,
    MoveDeckTop,
    Raise,
    SearchDeck,
    SpawnCard,
)
from yasuki_core.game_pieces.counters import WEALTH
from yasuki_core.game_pieces.constants import Side


def test_chat_client_message_parses():
    msg = ClientMessage.model_validate({"type": "CHAT", "room": "r1", "chat": {"text": "hi"}})
    assert msg.type == "CHAT"
    assert msg.chat.text == "hi"


def test_target_client_message_parses():
    msg = ClientMessage.model_validate(
        {"type": "TARGET", "room": "r1", "target": {"sources": ["a"], "target": "b"}}
    )
    assert msg.target == TargetRequest(sources=["a"], target="b")


def test_count_client_message_parses():
    msg = ClientMessage.model_validate(
        {"type": "COUNT", "room": "r1", "count": {"stat": "GOLD", "card_ids": ["a"]}}
    )
    assert msg.count == CountRequest(stat=CountedStat.GOLD, card_ids=["a"])


@pytest.mark.parametrize(
    "card_ids,valid",
    [([], False), (["a"] * MAX_COUNTED_CARDS, True), (["a"] * (MAX_COUNTED_CARDS + 1), False)],
)
def test_count_request_bounds(card_ids, valid):
    request = {"stat": "FORCE", "card_ids": card_ids}
    if valid:
        CountRequest.model_validate(request)
    else:
        with pytest.raises(ValidationError):
            CountRequest.model_validate(request)


@pytest.mark.parametrize(
    "sources,target,valid",
    [
        ([], "b", False),
        (["a"] * MAX_TARGET_SOURCES, "b", True),
        (["a"] * (MAX_TARGET_SOURCES + 1), "b", False),
        (["a" * 65], "b", False),
        (["a"], "b" * 65, False),
    ],
)
def test_target_request_bounds(sources, target, valid):
    if valid:
        assert TargetRequest(sources=sources, target=target).sources == sources
    else:
        with pytest.raises(ValidationError):
            TargetRequest(sources=sources, target=target)


@pytest.mark.parametrize("length,valid", [(0, False), (1, True), (500, True), (501, False)])
def test_chat_text_length_bounds(length, valid):
    if valid:
        assert ChatRequest(text="N" * length).text == "N" * length
    else:
        with pytest.raises(ValidationError):
            ChatRequest(text="N" * length)


@pytest.mark.parametrize(
    "field,number,valid",
    [
        ("value", WIRE_INT_LIMIT, True),
        ("value", WIRE_INT_LIMIT + 1, False),
        ("delta", -WIRE_INT_LIMIT, True),
        ("delta", -WIRE_INT_LIMIT - 1, False),
    ],
)
def test_intent_integer_bounds(field, number, valid):
    envelope = {"op": "SET_HONOR", field: number}
    if valid:
        assert getattr(IntentEnvelope.model_validate(envelope), field) == number
    else:
        with pytest.raises(ValidationError):
            IntentEnvelope.model_validate(envelope)


def test_server_chat_serializes_sender_as_from_and_sends_a_line_without_links_without_them():
    payload = ServerChat(room="r1", sender="Ada", member="m1", text="hi").model_dump(
        by_alias=True, exclude_none=True
    )
    assert payload == {"type": "CHAT", "room": "r1", "from": "Ada", "member": "m1", "text": "hi"}


def test_server_error_defaults_to_user_facing():
    assert ServerError(room="r1", message="Table is full").model_dump() == {
        "type": "ERROR",
        "room": "r1",
        "message": "Table is full",
        "debug": False,
    }


def test_server_error_carries_a_debug_flag():
    payload = ServerError(room="r1", message="Intent rejected", debug=True).model_dump()
    assert payload["debug"] is True


def test_server_log_serializes_without_rows_when_it_has_none():
    assert ServerLog(room="r1", parts=[{"text": "Ada joined"}]).model_dump(exclude_none=True) == {
        "type": "LOG",
        "room": "r1",
        "parts": [{"text": "Ada joined"}],
    }


def test_intent_message_parses():
    msg = ClientMessage.model_validate(
        {"type": "INTENT", "room": "r1", "intent": {"op": "FLIP", "card_ids": ["c1"]}}
    )
    assert msg.type == "INTENT"
    assert msg.intent.op is IntentOp.FLIP


def test_intent_rejects_unknown_op():
    with pytest.raises(ValidationError):
        ClientMessage.model_validate({"type": "INTENT", "room": "r1", "intent": {"op": "HACK"}})


def test_intent_from_envelope_builds_a_core_intent():
    env = IntentEnvelope(
        op=IntentOp.MOVE_CARD, card_id="c1", to={"kind": "battlefield"}, position=[3.0, 4.0]
    )
    assert intent_from_envelope(env, default_rng(0)) == MoveCard(
        "c1", BATTLEFIELD, BoardPos(3.0, 4.0)
    )


def test_move_deck_top_envelope_builds_a_core_intent():
    env = IntentEnvelope(
        op=IntentOp.MOVE_DECK_TOP,
        deck={"owner": "P1", "side": "FATE"},
        to={"kind": "battlefield"},
        position=[1.0, 2.0],
    )
    assert intent_from_envelope(env, default_rng(0)) == MoveDeckTop(
        DeckKey(PlayerId.P1, Side.FATE), BATTLEFIELD, BoardPos(1.0, 2.0)
    )


def test_move_deck_top_to_a_zone_destination():
    env = IntentEnvelope(
        op=IntentOp.MOVE_DECK_TOP,
        deck={"owner": "P2", "side": "DYNASTY"},
        to={"kind": "zone", "zone": {"owner": "P2", "role": "province", "idx": 0}},
    )
    assert intent_from_envelope(env, default_rng(0)) == MoveDeckTop(
        DeckKey(PlayerId.P2, Side.DYNASTY), ZoneKey(PlayerId.P2, ZoneRole.PROVINCE, 0), None
    )


def test_raise_envelope_builds_a_core_intent():
    env = IntentEnvelope(op=IntentOp.RAISE, card_id="c1")
    assert intent_from_envelope(env, default_rng(0)) == Raise("c1")


def test_search_deck_value_decodes_to_limit():
    env = IntentEnvelope(op=IntentOp.SEARCH_DECK, deck={"owner": "P1", "side": "DYNASTY"}, value=4)
    assert intent_from_envelope(env, default_rng(0)) == SearchDeck(
        DeckKey(PlayerId.P1, Side.DYNASTY), limit=4
    )


def test_search_deck_without_value_searches_the_whole_deck():
    env = IntentEnvelope(op=IntentOp.SEARCH_DECK, deck={"owner": "P1", "side": "FATE"})
    assert intent_from_envelope(env, default_rng(0)) == SearchDeck(
        DeckKey(PlayerId.P1, Side.FATE), limit=None
    )


def test_duplicate_envelope_builds_a_source_spawn_with_a_minted_id():
    msg = ClientMessage.model_validate(
        {
            "type": "INTENT",
            "room": "r1",
            "intent": {"op": "SPAWN_CARD", "source_card_id": "P1-3", "position": [1, 2]},
        }
    )
    assert msg.intent.source_card_id == "P1-3"
    # The server mints the card id; supplying one, the envelope decodes to a core SpawnCard intent.
    env = msg.intent.model_copy(update={"card_id": "spawn-1"})
    assert intent_from_envelope(env, default_rng(0)) == SpawnCard(
        card_id="spawn-1", source_card_id="P1-3", position=BoardPos(1.0, 2.0)
    )


def test_create_token_envelope_builds_a_token_spawn():
    msg = ClientMessage.model_validate(
        {
            "type": "INTENT",
            "room": "r1",
            "intent": {"op": "SPAWN_CARD", "token_id": "jackal_pack", "position": [1, 2]},
        }
    )
    env = msg.intent.model_copy(update={"card_id": "spawn-1"})
    assert intent_from_envelope(env, default_rng(0)) == SpawnCard(
        card_id="spawn-1", token_id="jackal_pack", position=BoardPos(1.0, 2.0)
    )


def test_adjust_counter_envelope_names_the_counter_by_key():
    env = IntentEnvelope(op=IntentOp.ADJUST_COUNTER, card_id="c1", name="wealth", delta=1)
    assert intent_from_envelope(env, default_rng(0)) == AdjustCounter("c1", WEALTH, 1)


@pytest.mark.parametrize("delta", [None, 0, 2, -2])
def test_adjust_counter_envelope_rejects_anything_but_one_token(delta):
    env = IntentEnvelope(op=IntentOp.ADJUST_COUNTER, card_id="c1", name="wealth", delta=delta)
    with pytest.raises(ValueError):
        intent_from_envelope(env, default_rng(0))


def test_adjust_counter_envelope_rejects_an_unknown_counter():
    env = IntentEnvelope(op=IntentOp.ADJUST_COUNTER, card_id="c1", name="gold_bars", delta=1)
    with pytest.raises(KeyError):
        intent_from_envelope(env, default_rng(0))


def test_server_snapshot_wraps_the_view():
    payload = ServerSnapshot(room="r1", snapshot={"seq": 3}).model_dump()
    assert payload == {"type": "SNAPSHOT", "room": "r1", "snapshot": {"seq": 3}}


def test_server_deck_contents_serializes_top_first():
    payload = ServerDeckContents(
        room="r1",
        deck={"owner": "P1", "side": "FATE"},
        cards=[{"id": "t3", "name": "Card t3"}, {"id": "b1", "name": "Card b1"}],
    ).model_dump()
    assert payload == {
        "type": "DECK_CONTENTS",
        "room": "r1",
        "deck": {"owner": "P1", "side": "FATE"},
        "cards": [{"id": "t3", "name": "Card t3"}, {"id": "b1", "name": "Card b1"}],
    }


# --- randomizers: the server decides, not the client ---------------------------------------------


@pytest.mark.parametrize("op", [IntentOp.FLIP_COIN, IntentOp.ROLL_DICE, IntentOp.SHUFFLE])
def test_a_client_supplied_seed_is_not_carried_on_the_envelope(op):
    """The defect this replaced: a seat could send its own seed and pick its coin, die or shuffle
    order. The field is gone from the wire, so an old client sending one is ignored."""
    env = IntentEnvelope.model_validate({"op": op.value, "seed": 12345})

    assert not hasattr(env, "seed")


@pytest.mark.parametrize("stream_seed", [0, 1, 7])
def test_a_coin_comes_from_the_generator(stream_seed):
    env = IntentEnvelope(op=IntentOp.FLIP_COIN)

    assert intent_from_envelope(env, default_rng(stream_seed)) == flip_coin(
        default_rng(stream_seed)
    )


def test_a_die_comes_from_the_generator_and_keeps_the_requested_sides():
    env = IntentEnvelope(op=IntentOp.ROLL_DICE, value=20)

    rolled = intent_from_envelope(env, default_rng(3))

    assert rolled == roll_dice(default_rng(3), 20)
    assert rolled.sides == 20


def test_a_die_without_a_requested_size_is_a_d6():
    assert intent_from_envelope(IntentEnvelope(op=IntentOp.ROLL_DICE), default_rng(3)).sides == 6


def test_a_die_with_too_few_sides_is_rejected():
    # Surfaces as a rejected intent rather than a 500: the caller catches ValueError.
    with pytest.raises(ValueError):
        intent_from_envelope(IntentEnvelope(op=IntentOp.ROLL_DICE, value=1), default_rng(0))


def test_two_shuffles_from_one_stream_draw_different_seeds():
    """A stream that did not advance would deal the same order every time, which is the bug a
    per-room generator is meant to remove rather than introduce."""
    env = IntentEnvelope(op=IntentOp.SHUFFLE, deck={"owner": "P1", "side": "FATE"})
    rng = default_rng(11)

    first = intent_from_envelope(env, rng)
    second = intent_from_envelope(env, rng)

    assert first.seed != second.seed


def test_a_non_randomizer_leaves_the_seat_stream_where_it_was():
    """Only randomizers draw, so a seat's shuffles do not depend on how many cards it moved first,
    the property that makes a room's randomness reproducible from its seed. Probed with a shuffle
    seed, not a coin, whose two faces would agree half the time by chance."""
    shuffle = IntentEnvelope(op=IntentOp.SHUFFLE, deck={"owner": "P1", "side": "FATE"})
    rng = default_rng(5)
    intent_from_envelope(IntentEnvelope(op=IntentOp.CREATE_PROVINCE), rng)

    assert (
        intent_from_envelope(shuffle, rng).seed
        == intent_from_envelope(shuffle, default_rng(5)).seed
    )
