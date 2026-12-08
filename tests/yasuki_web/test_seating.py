import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from yasuki_web import websocket as ws_module
from yasuki_web.websocket import GameRoom
from yasuki_web.rooms import new_room, rooms
from yasuki_web.schemas import IntentEnvelope
from yasuki_core.engine.intents import IntentOp
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.intent_log import SessionEntry

from tests.yasuki_web._support import account, as_user


class _FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, payload):
        self.sent.append(payload)


@pytest.fixture
def room():
    rooms["r1"] = new_room(
        room_id="r1", name="Table", max_players=2, host_user_id=account("Ada")["id"]
    )
    try:
        yield GameRoom("r1")
    finally:
        rooms.pop("r1", None)


def test_seat_name_comes_from_the_account_not_the_join_frame(room):
    asyncio.run(room.add_player(_FakeWS(), {"id": 7, "display_name": "Hida Kisada"}))
    assert room.state.seats[PlayerId.P1].name == "Hida Kisada"


def test_second_tab_of_one_user_shares_the_single_seat(room):
    ada = account("Ada")
    first, second = _FakeWS(), _FakeWS()
    asyncio.run(room.add_player(first, ada))
    asyncio.run(room.add_player(second, ada))
    # Both connections drive seat P1; no second seat was consumed and the roster lists Ada once.
    assert room.seats[first] is PlayerId.P1
    assert room.seats[second] is PlayerId.P1
    assert room._free_seat() is PlayerId.P2
    assert rooms["r1"]["players"] == ["Ada"]


def test_a_second_tab_is_caught_up_privately_not_announced_as_a_join(room):
    ada = account("Ada")
    asyncio.run(room.add_player(_FakeWS(), ada))
    second = _FakeWS()
    asyncio.run(room.add_player(second, ada))
    joins = [
        e for e in room.intent_log.entries if isinstance(e, SessionEntry) and e.event == "join"
    ]
    assert len(joins) == 1  # only the first connection announced a join
    assert second.sent[-1]["type"] == "SNAPSHOT"  # the new tab still gets the current view


def test_seat_survives_until_the_players_last_tab_leaves(room):
    ada = account("Ada")
    first, second = _FakeWS(), _FakeWS()
    asyncio.run(room.add_player(first, ada))
    asyncio.run(room.add_player(second, ada))

    asyncio.run(room.remove_player(first))
    # One tab closed, but the player still holds the seat: not marked disconnected, still rostered.
    assert room.seat_by_user[ada["id"]] is PlayerId.P1
    assert room.state.seats[PlayerId.P1].connected is True
    assert rooms["r1"]["players"] == ["Ada"]

    asyncio.run(room.remove_player(second))
    # Last tab gone: the seat frees, the player is unrostered, and the departure is recorded once.
    assert ada["id"] not in room.seat_by_user
    assert room.state.seats[PlayerId.P1].connected is False
    assert rooms["r1"]["players"] == []
    leaves = [
        e for e in room.intent_log.entries if isinstance(e, SessionEntry) and e.event == "leave"
    ]
    assert len(leaves) == 1


def test_a_seat_left_mid_game_is_held_for_its_player(room):
    kenji = account("Kenji")
    kenji_ws = _FakeWS()
    asyncio.run(room.add_player(_FakeWS(), account("Ada")))
    asyncio.run(room.add_player(kenji_ws, kenji))
    room.setup_done = True
    asyncio.run(room.remove_player(kenji_ws))

    stranger = _FakeWS()
    asyncio.run(room.add_player(stranger, account("Mallory")))
    assert stranger not in room.seats
    assert stranger in room.observers

    returning = _FakeWS()
    asyncio.run(room.add_player(returning, kenji))
    assert room.seats[returning] is PlayerId.P2
    assert room.state.seats[PlayerId.P2].connected is True
    assert rooms["r1"]["players"] == ["Ada", "Kenji"]
    kenji_joins = [
        e
        for e in room.intent_log.entries
        if isinstance(e, SessionEntry) and e.event == "join" and e.name == "Kenji"
    ]
    assert len(kenji_joins) == 2


def test_a_new_game_releases_the_seat_held_for_an_absent_player(room):
    ada_ws, kenji_ws = _FakeWS(), _FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))
    asyncio.run(room.add_player(kenji_ws, account("Kenji")))
    room.setup_done = True
    asyncio.run(room.remove_player(kenji_ws))

    asyncio.run(room.handle_reset(ada_ws))
    newcomer = _FakeWS()
    asyncio.run(room.add_player(newcomer, account("Mallory")))
    assert room.seats[newcomer] is PlayerId.P2
    assert room.seats[ada_ws] is PlayerId.P1


def test_a_departing_host_passes_the_room_to_the_player_still_seated(room):
    ada_ws = _FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))
    asyncio.run(room.add_player(_FakeWS(), account("Kenji")))
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]

    asyncio.run(room.remove_player(ada_ws))
    assert rooms["r1"]["host_user_id"] == account("Kenji")["id"]


def test_a_host_leaving_an_empty_room_keeps_it(room):
    ada_ws = _FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))

    asyncio.run(room.remove_player(ada_ws))
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]


def test_an_observer_is_refused_every_table_change(room):
    asyncio.run(room.add_player(_FakeWS(), account("Ada")))
    asyncio.run(room.add_player(_FakeWS(), account("Kenji")))
    watcher = _FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))
    seq = room.state.seq

    asyncio.run(room.handle_intent(watcher, IntentEnvelope(op=IntentOp.SET_HONOR, value=20)))
    asyncio.run(room.handle_load_deck(watcher, "Fate:\n  - Ambush\n"))
    asyncio.run(room.handle_ready(watcher, True))
    asyncio.run(room.handle_reset(watcher))
    asyncio.run(room.handle_take_favor(watcher))

    refusals = [m for m in watcher.sent if m.get("message") == "Observers cannot change the table"]
    assert len(refusals) == 5
    assert room.pending_decks == {}
    assert room.reset_votes == set()
    assert room.state.seq == seq


def test_an_observer_chats_and_receives_the_public_view_on_every_broadcast(room):
    ada = _FakeWS()
    asyncio.run(room.add_player(ada, account("Ada")))
    asyncio.run(room.add_player(_FakeWS(), account("Kenji")))
    watcher = _FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))

    asyncio.run(room.handle_chat(watcher, "good luck"))
    assert (ada.sent[-1]["type"], ada.sent[-1]["text"]) == ("CHAT", "good luck")

    watcher.sent.clear()
    asyncio.run(room.handle_ready(ada, False))
    snapshots = [m for m in watcher.sent if m["type"] == "SNAPSHOT"]
    assert [m["snapshot"]["your_seat"] for m in snapshots] == [None]


def test_a_host_leaving_never_passes_the_room_to_an_observer(room):
    ada = _FakeWS()
    asyncio.run(room.add_player(ada, account("Ada")))
    room.setup_done = True
    asyncio.run(room.add_player(_FakeWS(), account("Kenji")))  # dealt, so Kenji observes

    asyncio.run(room.remove_player(ada))
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]


def test_an_observer_leaving_frees_their_place_and_touches_no_seat(room):
    asyncio.run(room.add_player(_FakeWS(), account("Ada")))
    asyncio.run(room.add_player(_FakeWS(), account("Kenji")))
    watcher = _FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))

    asyncio.run(room.remove_player(watcher))
    assert room.observers == set()
    assert rooms["r1"]["players"] == ["Ada", "Kenji"]
    assert room.log_history[-1]["parts"] == [{"text": "Mallory stopped watching"}]


def test_a_full_observer_gallery_turns_a_joiner_away(room, monkeypatch):
    monkeypatch.setattr(ws_module, "MAX_OBSERVERS", 1)
    asyncio.run(room.add_player(_FakeWS(), account("Ada")))
    asyncio.run(room.add_player(_FakeWS(), account("Kenji")))
    asyncio.run(room.add_player(_FakeWS(), account("Mallory")))

    late = _FakeWS()
    asyncio.run(room.add_player(late, account("Shiro")))
    assert late not in room.observers
    assert late.sent[-1]["message"] == "Room is full"


def test_anonymous_handshake_is_closed(client, monkeypatch):
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]

    async def no_user(websocket):
        return None

    monkeypatch.setattr(ws_module, "_authenticate", no_user)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/{room_id}"):
            pass
    assert exc.value.code == 4401
    assert exc.value.reason == "Authentication required"


def test_a_users_second_tab_leaves_the_opponent_seat_open(client):
    # The point of binding seats to user_id: one player on two tabs must not occupy both seats, so a
    # real opponent can still sit down.
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    with (
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as tab1,
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as tab2,
    ):
        tab1.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        assert tab1.receive_json()["your_seat"] == "P1"

        tab2.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        assert tab2.receive_json()["your_seat"] == "P1"  # the same seat, not P2

        with client.websocket_connect(f"/ws/{room_id}", headers=as_user("Kenji")) as kenji:
            kenji.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Kenji"}})
            assert kenji.receive_json()["your_seat"] == "P2"  # P2 was free for the opponent
