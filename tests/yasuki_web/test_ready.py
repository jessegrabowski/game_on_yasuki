import asyncio

import pytest

from yasuki_web import websocket as ws_module
from yasuki_web.websocket import GameRoom
from yasuki_web.rooms import new_room, rooms
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import DeckKey, ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import Side

from tests.yasuki_web._support import FakeWS, account

# Card records shaped like database.get_cards_by_names
# output; the fetch is faked in the room fixture.
RECORDS = [
    {
        "card_id": "kyuden_hida",
        "name": "Kyuden Hida",
        "extended_title": "Kyuden Hida",
        "types": ["Stronghold"],
        "decks": ["Pre-Game"],
        "starting_honor": 10,
        "back_card_id": "kyuden_hida__back",
        "prints": [{"print_id": 1, "set_name": "IE", "image_path": "sets/ie/kh.png"}],
    },
    {
        "card_id": "kuni_yori",
        "name": "Kuni Yori",
        "extended_title": "Kuni Yori",
        "types": ["Personality"],
        "decks": ["Dynasty"],
        "prints": [{"print_id": 2, "set_name": "IE", "image_path": "sets/ie/ky.png"}],
    },
    {
        "card_id": "ambush",
        "name": "Ambush",
        "extended_title": "Ambush",
        "types": ["Strategy"],
        "decks": ["Fate"],
        "prints": [{"print_id": 3, "set_name": "IE", "image_path": "sets/ie/a.png"}],
    },
]

# The stronghold's back face, as database.get_back_faces returns it for the id the front links.
BACKS = [
    {
        "card_id": "kyuden_hida__back",
        "name": "Kyuden Hida",
        "extended_title": "Kyuden Hida",
        "types": ["Stronghold"],
        "decks": ["Pre-Game"],
        "starting_honor": 10,
        "province_strength": 9,
        "prints": [{"print_id": 4, "set_name": "IE", "image_path": "sets/ie/kh_back.png"}],
    }
]

# Decks sized to outlast the opening deal (4 provinces + 5-card starting hand): dynasty keeps
# 10 - 4 = 6 and fate keeps 10 - 5 = 5.
DECK_YAML = (
    "name: D\nPre-Game:\n  - Kyuden Hida\nDynasty:\n  - 10x Kuni Yori\nFate:\n  - 10x Ambush\n"
)


@pytest.fixture
def room(monkeypatch):
    monkeypatch.setattr(ws_module, "get_cards_by_names", lambda names: RECORDS)
    monkeypatch.setattr(
        ws_module, "get_back_faces", lambda ids: [b for b in BACKS if b["card_id"] in ids]
    )
    rooms["r1"] = new_room(
        room_id="r1", name="Table", max_players=2, host_user_id=account("Ada")["id"]
    )
    try:
        yield GameRoom("r1")
    finally:
        rooms.pop("r1", None)


def _seat(room, name):
    ws = FakeWS()
    asyncio.run(room.add_player(ws, account(name)))
    return ws


def _both_loaded(room):
    ada, kenji = _seat(room, "Ada"), _seat(room, "Kenji")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    asyncio.run(room.handle_load_deck(kenji, DECK_YAML))
    return ada, kenji


def test_one_ready_seat_does_not_trigger_setup(room):
    ada, _ = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    assert not room.setup_done


@pytest.mark.db
def test_a_lone_ready_deals_a_one_seat_goldfish_table(room):
    ada = _seat(room, "Ada")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))

    assert room.setup_done
    assert len(room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards) == 6
    assert room.state.decks[DeckKey(PlayerId.P2, Side.DYNASTY)].cards == []  # no opponent dealt


@pytest.mark.db
def test_a_deck_left_behind_by_a_departed_player_is_not_dealt(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.remove_player(ada))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    assert room.setup_done
    assert room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards == []
    assert len(room.state.decks[DeckKey(PlayerId.P2, Side.DYNASTY)].cards) == 6


def test_standing_down_keeps_the_table_waiting(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(ada, False, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    assert not room.setup_done


def _last_snapshot(ws):
    return next(m["snapshot"] for m in reversed(ws.sent) if m["type"] == "SNAPSHOT")


def test_the_snapshot_carries_each_seats_deck_and_whether_the_table_is_dealt(room):
    ada, kenji = _seat(room, "Ada"), _seat(room, "Kenji")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))

    snapshot = _last_snapshot(kenji)
    assert snapshot["dealt"] is False
    assert snapshot["seats"]["P1"]["deck"] == "D"
    assert snapshot["seats"]["P2"]["deck"] is None


def test_loading_a_deck_and_a_lone_new_game_vote_each_advance_the_snapshot_seq(room):
    ada, kenji = _seat(room, "Ada"), _seat(room, "Kenji")
    before_load = room.state.seq
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    assert _last_snapshot(kenji)["seq"] > before_load

    before_vote = room.state.seq
    asyncio.run(room.handle_reset(ada))
    assert _last_snapshot(kenji)["seq"] > before_vote


@pytest.mark.db
def test_the_snapshot_carries_each_seats_new_game_vote(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    asyncio.run(room.handle_reset(ada))

    snapshot = _last_snapshot(kenji)
    assert snapshot["dealt"] is True
    assert snapshot["seats"]["P1"]["wants_new_game"] is True
    assert snapshot["seats"]["P2"]["wants_new_game"] is False


@pytest.mark.db
def test_the_deal_tells_only_the_owner_which_decklist_names_no_card_matched(room):
    ada, kenji = _seat(room, "Ada"), _seat(room, "Kenji")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML + "  - 2x Kuni Yorri\n  - Ambsh\n"))
    asyncio.run(room.handle_load_deck(kenji, DECK_YAML))
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    def log_lines(messages):
        return ["".join(p["text"] for p in m["parts"]) for m in messages if m["type"] == "LOG"]

    missing = "Not found, so left out of your deck: Kuni Yorri, Ambsh"
    assert missing in log_lines(ada.sent)
    assert missing not in log_lines(kenji.sent)
    assert missing not in log_lines(room.log_history)


@pytest.mark.db
def test_the_deal_reports_a_listed_bamboo_harvesters_no_card_matched(room):
    ada, kenji = _seat(room, "Ada"), _seat(room, "Kenji")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML + "  - Bamboo Harvesters\n"))
    asyncio.run(room.handle_load_deck(kenji, DECK_YAML))
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    def log_lines(messages):
        return ["".join(p["text"] for p in m["parts"]) for m in messages if m["type"] == "LOG"]

    assert "Not found, so left out of your deck: Bamboo Harvesters" in log_lines(ada.sent)
    assert not any("Bamboo Harvesters" in line for line in log_lines(kenji.sent))


@pytest.mark.db
def test_a_ready_from_a_view_older_than_a_seat_change_does_not_deal(room):
    ada, kenji = _both_loaded(room)
    stale = room.state.seq
    asyncio.run(room.remove_player(kenji))

    asyncio.run(room.handle_ready(ada, True, seq=stale))
    assert not room.setup_done
    assert room.state.seats[PlayerId.P1].ready

    asyncio.run(room.handle_ready(ada, True, seq=_last_snapshot(ada)["seq"]))
    assert room.setup_done


@pytest.mark.db
def test_reset_needs_every_seated_player_to_agree(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    assert room.setup_done

    asyncio.run(room.handle_reset(ada))  # one vote, table stands
    assert room.setup_done
    assert room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards != []

    asyncio.run(room.handle_reset(kenji))  # both agree, table clears
    assert not room.setup_done
    assert room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards == []
    assert not room.state.seats[PlayerId.P1].ready

    # Decks are kept, so readying again deals a fresh game without reloading.
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    assert room.setup_done
    assert len(room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards) == 6


@pytest.mark.db
def test_the_lobby_lists_a_dealt_room_as_playing_until_a_new_game(room, client):
    def listed_state():
        listed = {entry["id"]: entry["state"] for entry in client.get("/api/rooms").json()["rooms"]}
        return listed["r1"]

    ada = _seat(room, "Ada")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    assert listed_state() == "waiting"

    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    assert listed_state() == "playing"

    asyncio.run(room.handle_reset(ada))
    assert listed_state() == "waiting"


@pytest.mark.db
def test_the_lobby_marks_a_seat_held_for_a_departed_player_until_a_new_game(room, client):
    def ada_seated():
        listed = client.get("/api/rooms").json()["rooms"]
        return next(entry["you_seated"] for entry in listed if entry["id"] == "r1")

    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    asyncio.run(room.remove_player(ada))
    assert ada_seated()

    asyncio.run(room.handle_reset(kenji))
    assert not ada_seated()


@pytest.mark.db
def test_a_solo_goldfisher_resets_on_their_own(room):
    ada = _seat(room, "Ada")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    assert room.setup_done

    asyncio.run(room.handle_reset(ada))  # lone seat, so unanimous
    assert not room.setup_done
    assert room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards == []


@pytest.mark.db
def test_the_seat_going_second_plays_its_strongholds_back_face(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    strongholds = [
        card for card in room.state.battlefield.cards if card.printed.name == "Kyuden Hida"
    ]
    flipped = [card for card in strongholds if card.showing_back]
    assert len(strongholds) == 2 and len(flipped) == 1
    assert (flipped[0].printed_id, flipped[0].province_strength) == ("kyuden_hida__back", 9)


@pytest.mark.db
def test_both_ready_deals_the_table_and_broadcasts(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    assert room.setup_done
    assert len(room.state.decks[DeckKey(PlayerId.P1, Side.DYNASTY)].cards) == 6
    assert len(room.state.decks[DeckKey(PlayerId.P2, Side.FATE)].cards) == 5
    assert ada.sent[-1]["type"] == "SNAPSHOT"


@pytest.mark.db
def test_the_deal_fills_provinces_and_draws_the_starting_hand(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    # The deck-count tests only prove cards left the decks; assert where they landed.
    hand = room.state.zones[ZoneKey(PlayerId.P1, ZoneRole.HAND)]
    assert len(hand.cards) == 5  # Kyuden Hida's default starting_hand_size
    provinces = [
        zone
        for key, zone in room.state.zones.items()
        if key.owner is PlayerId.P1 and key.role is ZoneRole.PROVINCE
    ]
    assert len(provinces) == 4
    assert all(len(province.cards) == 1 for province in provinces)


def test_readying_without_a_deck_is_rejected(room):
    ada = _seat(room, "Ada")
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    assert ada.sent[-1]["type"] == "ERROR"
    assert not room.state.seats[PlayerId.P1].ready


@pytest.mark.db
def test_re_ready_after_setup_does_not_rerun_it(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    log_after_setup = room.intent_log

    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))

    assert room.intent_log is log_after_setup  # rerunning setup would re-seed a new log


@pytest.mark.db
def test_setup_snapshot_holds_redaction_and_honor(room):
    ada, kenji = _both_loaded(room)
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))

    snapshot = ada.sent[-1]["snapshot"]
    assert snapshot["your_seat"] == "P1"
    assert snapshot["seats"]["P1"]["honor"] == 10  # from the stronghold
    # The face-down deck never leaks identities: count only, no top card.
    assert snapshot["decks"]["P1:dynasty"] == {"count": 6, "top": None}
    # The stronghold is a public, face-up loose pre-game card on the battlefield.
    stronghold = next(c for c in snapshot["battlefield"] if c.get("name") == "Kyuden Hida")
    assert stronghold["pregame"] is True
