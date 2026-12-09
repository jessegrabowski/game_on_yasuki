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

from tests.yasuki_web._support import FakeWS, account, as_user


@pytest.fixture
def room():
    rooms["r1"] = new_room(
        room_id="r1", name="Table", max_players=2, host_user_id=account("Ada")["id"]
    )
    try:
        yield GameRoom("r1")
    finally:
        rooms.pop("r1", None)


@pytest.fixture
def immediate_handoff(monkeypatch):
    monkeypatch.setattr(ws_module, "HOST_HANDOFF_S", 0)


def _leave_and_await_the_handoff(room, ws):
    async def leave():
        await room.remove_player(ws)
        await room.host_handoff

    asyncio.run(leave())


def test_seat_name_comes_from_the_account_not_the_join_frame(room):
    asyncio.run(room.add_player(FakeWS(), {"id": 7, "display_name": "Hida Kisada"}))
    assert room.state.seats[PlayerId.P1].name == "Hida Kisada"


def test_second_tab_of_one_user_shares_the_single_seat(room):
    ada = account("Ada")
    first, second = FakeWS(), FakeWS()
    asyncio.run(room.add_player(first, ada))
    asyncio.run(room.add_player(second, ada))
    # Both connections drive seat P1; no second seat was consumed and the roster lists Ada once.
    assert room.seat_of(first) is PlayerId.P1
    assert room.seat_of(second) is PlayerId.P1
    assert room._free_seat() is PlayerId.P2
    assert rooms["r1"]["players"] == ["Ada"]


def test_a_second_tab_is_caught_up_privately_not_announced_as_a_join(room):
    ada = account("Ada")
    asyncio.run(room.add_player(FakeWS(), ada))
    second = FakeWS()
    asyncio.run(room.add_player(second, ada))
    joins = [
        e for e in room.intent_log.entries if isinstance(e, SessionEntry) and e.event == "join"
    ]
    assert len(joins) == 1  # only the first connection announced a join
    assert second.sent[-1]["type"] == "SNAPSHOT"  # the new tab still gets the current view


def test_seat_survives_until_the_players_last_tab_leaves(room):
    ada = account("Ada")
    first, second = FakeWS(), FakeWS()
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
    kenji_ws = FakeWS()
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    asyncio.run(room.add_player(kenji_ws, kenji))
    room.setup_done = True
    asyncio.run(room.remove_player(kenji_ws))

    stranger = FakeWS()
    asyncio.run(room.add_player(stranger, account("Mallory")))
    assert room.observes(stranger)

    returning = FakeWS()
    asyncio.run(room.add_player(returning, kenji))
    assert room.seat_of(returning) is PlayerId.P2
    assert room.state.seats[PlayerId.P2].connected is True
    assert rooms["r1"]["players"] == ["Ada", "Kenji"]
    kenji_joins = [
        e
        for e in room.intent_log.entries
        if isinstance(e, SessionEntry) and e.event == "join" and e.name == "Kenji"
    ]
    assert len(kenji_joins) == 2


def test_a_new_game_releases_the_seat_held_for_an_absent_player(room):
    ada_ws, kenji_ws = FakeWS(), FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))
    asyncio.run(room.add_player(kenji_ws, account("Kenji")))
    room.setup_done = True
    asyncio.run(room.remove_player(kenji_ws))

    asyncio.run(room.handle_reset(ada_ws))
    newcomer = FakeWS()
    asyncio.run(room.add_player(newcomer, account("Mallory")))
    assert room.seat_of(newcomer) is PlayerId.P2
    assert room.seat_of(ada_ws) is PlayerId.P1


def test_a_departing_host_passes_the_room_to_the_player_still_seated(room, immediate_handoff):
    ada_ws, kenji_ws = FakeWS(), FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))
    asyncio.run(room.add_player(kenji_ws, account("Kenji")))
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]

    _leave_and_await_the_handoff(room, ada_ws)
    assert rooms["r1"]["host_user_id"] == account("Kenji")["id"]
    assert kenji_ws.sent[-1]["host"] == room.members[account("Kenji")["id"]].id


def test_a_host_who_returns_before_the_handoff_keeps_the_room(room, monkeypatch):
    monkeypatch.setattr(ws_module, "HOST_HANDOFF_S", 0.05)
    ada_ws = FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))

    async def drop_and_reconnect():
        await room.remove_player(ada_ws)
        await room.add_player(FakeWS(), account("Ada"))
        await room.host_handoff

    asyncio.run(drop_and_reconnect())
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]


def test_a_host_leaving_an_empty_room_keeps_it(room, immediate_handoff):
    ada_ws = FakeWS()
    asyncio.run(room.add_player(ada_ws, account("Ada")))

    _leave_and_await_the_handoff(room, ada_ws)
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]


def test_an_observer_is_refused_every_table_change(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))
    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))
    seq = room.state.seq

    asyncio.run(room.handle_intent(watcher, IntentEnvelope(op=IntentOp.SET_HONOR, value=20)))
    asyncio.run(room.handle_load_deck(watcher, "Fate:\n  - Ambush\n"))
    asyncio.run(room.handle_ready(watcher, True, seq=room.state.seq))
    asyncio.run(room.handle_reset(watcher))
    asyncio.run(room.handle_take_favor(watcher))

    refusals = [m for m in watcher.sent if m.get("message") == "Observers cannot change the table"]
    assert len(refusals) == 5
    assert room.pending_decks == {}
    assert room.reset_votes == set()
    assert room.state.seq == seq


def test_an_observer_chats_and_receives_the_public_view_on_every_broadcast(room):
    ada = FakeWS()
    asyncio.run(room.add_player(ada, account("Ada")))
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))
    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))

    asyncio.run(room.handle_chat(watcher, "good luck"))
    assert (ada.sent[-1]["type"], ada.sent[-1]["text"]) == ("CHAT", "good luck")

    watcher.sent.clear()
    asyncio.run(room.handle_ready(ada, False, seq=room.state.seq))
    snapshots = [m for m in watcher.sent if m["type"] == "SNAPSHOT"]
    assert [m["snapshot"]["your_seat"] for m in snapshots] == [None]


def test_a_host_leaving_never_passes_the_room_to_an_observer(room, immediate_handoff):
    ada = FakeWS()
    asyncio.run(room.add_player(ada, account("Ada")))
    room.setup_done = True
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))  # dealt, so Kenji observes

    _leave_and_await_the_handoff(room, ada)
    assert rooms["r1"]["host_user_id"] == account("Ada")["id"]


def test_an_observer_leaving_frees_their_place_and_touches_no_seat(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))
    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))

    asyncio.run(room.remove_player(watcher))
    assert watcher not in room.connections
    assert rooms["r1"]["players"] == ["Ada", "Kenji"]
    assert room.log_history[-1]["parts"] == [{"text": "Mallory stopped watching"}]


def test_a_full_observer_gallery_turns_a_joiner_away(room, monkeypatch):
    monkeypatch.setattr(ws_module, "MAX_OBSERVERS", 1)
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))
    asyncio.run(room.add_player(FakeWS(), account("Mallory")))

    late = FakeWS()
    asyncio.run(room.add_player(late, account("Shiro")))
    assert late not in room.connections
    assert late.sent[-1]["message"] == "Room is full"
    assert late.closed_with == ws_module.ROOM_FULL


def test_an_observers_second_tab_observes_even_when_a_seat_has_freed(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    kenji = FakeWS()
    asyncio.run(room.add_player(kenji, account("Kenji")))
    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))
    asyncio.run(room.remove_player(kenji))

    second_tab = FakeWS()
    asyncio.run(room.add_player(second_tab, account("Mallory")))
    assert room.observes(watcher) and room.observes(second_tab)
    roster = second_tab.sent[-1]
    assert [m["name"] for m in roster["members"]] == ["Ada", "Mallory"]


def test_a_joiner_asking_to_observe_leaves_the_open_seat_free(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory"), observe=True))
    assert room.observes(watcher)
    assert room._free_seat() is PlayerId.P2


def test_a_seated_account_asking_to_observe_keeps_its_seat(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    second_tab = FakeWS()
    asyncio.run(room.add_player(second_tab, account("Ada"), observe=True))
    assert room.seat_of(second_tab) is PlayerId.P1


def test_a_player_returning_to_observe_keeps_their_seat_held(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    kenji = FakeWS()
    asyncio.run(room.add_player(kenji, account("Kenji")))
    room.setup_done = True
    asyncio.run(room.remove_player(kenji))

    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Kenji"), observe=True))
    assert room.observes(watcher)
    assert room.held_seats == {account("Kenji")["id"]: PlayerId.P2}


def test_a_repeated_join_on_one_socket_is_ignored(room):
    asyncio.run(room.add_player(FakeWS(), account("Ada")))
    kenji = FakeWS()
    asyncio.run(room.add_player(kenji, account("Kenji")))
    watcher = FakeWS()
    asyncio.run(room.add_player(watcher, account("Mallory")))
    asyncio.run(room.remove_player(kenji))

    watcher.sent.clear()
    asyncio.run(room.add_player(watcher, account("Mallory")))
    assert watcher.sent == []
    assert room.observes(watcher)
    assert room._free_seat() is PlayerId.P2


def test_an_observing_host_leaving_passes_the_room_to_a_seated_player(room, immediate_handoff):
    asyncio.run(room.add_player(FakeWS(), account("Kenji")))
    asyncio.run(room.add_player(FakeWS(), account("Mallory")))
    ada = FakeWS()
    asyncio.run(room.add_player(ada, account("Ada")))
    assert room.observes(ada)

    _leave_and_await_the_handoff(room, ada)
    assert rooms["r1"]["host_user_id"] == account("Kenji")["id"]


def test_the_lobby_counts_the_seats_no_one_holds(room):
    ada, kenji = FakeWS(), FakeWS()
    asyncio.run(room.add_player(ada, account("Ada")))
    assert rooms["r1"]["open_seats"] == 1
    asyncio.run(room.add_player(kenji, account("Kenji")))
    room.setup_done = True
    asyncio.run(room.remove_player(kenji))
    assert rooms["r1"]["open_seats"] == 0

    asyncio.run(room.handle_reset(ada))
    assert rooms["r1"]["open_seats"] == 1


def test_the_lobby_lists_two_players_who_share_a_name_until_each_leaves(room):
    first, second = FakeWS(), FakeWS()
    asyncio.run(room.add_player(first, {"id": 901, "display_name": "Ada"}))
    asyncio.run(room.add_player(second, {"id": 902, "display_name": "Ada"}))
    assert rooms["r1"]["players"] == ["Ada", "Ada"]

    asyncio.run(room.remove_player(first))
    assert rooms["r1"]["players"] == ["Ada"]


def test_anonymous_handshake_is_closed(client, monkeypatch):
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]

    async def no_user(websocket):
        return None

    monkeypatch.setattr(ws_module, "_authenticate", no_user)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/{room_id}"):
            pass
    assert exc.value.code == ws_module.AUTH_REQUIRED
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


def test_a_join_into_a_room_deleted_during_the_handshake_is_closed(room):
    del rooms["r1"]
    late = FakeWS()
    asyncio.run(room.add_player(late, account("Ada")))
    assert late.closed_with == ws_module.ROOM_CLOSED
    assert late not in room.connections
