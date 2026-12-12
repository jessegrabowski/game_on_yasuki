import time
from datetime import datetime, timezone

import psycopg
import pytest
from starlette.websockets import WebSocketDisconnect

from yasuki_core.engine.players import PlayerId

from yasuki_web import websocket as ws_module
from yasuki_web.rooms import new_room, rooms
from yasuki_web.websocket import (
    ROOM_TTL,
    WS_MSG_BURST,
    MAX_WS_MESSAGE_SIZE,
    GameRoom,
    _origin_allowed,
    active_game_rooms,
    evict_stale_rooms_now,
)

from tests.yasuki_web._support import FakeWS, account, as_user, attach


def _make_room(client) -> str:
    return client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]


def test_ping_pong(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_json({"type": "PING", "room": room_id})
        assert ws.receive_json() == {"type": "PONG"}


def test_join_returns_hello_with_name(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        hello = ws.receive_json()
        assert hello["type"] == "HELLO"
        assert hello["you"] == "Ada"


def test_a_join_asking_to_observe_takes_no_seat(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada", "observe": True}})
        assert ws.receive_json()["your_seat"] is None


def test_malformed_frame_closes_connection(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_text("not json at all")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1003


def test_overlong_player_name_rejected(client):
    # REST caps names at 50; the WS path must enforce the same bound via the schema.
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_json({"type": "JOIN", "room": room_id, "join": {"name": "N" * 51}})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1003


def test_unknown_action_kind_rejected(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        ws.receive_json()  # HELLO
        ws.receive_json()  # MEMBERS
        ws.receive_json()  # STATE broadcast
        ws.receive_json()  # LOG "Ada joined"
        ws.send_json({"type": "ACTION", "room": room_id, "action": {"kind": "HACK"}})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1003


def test_a_target_frame_reaches_the_room(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        for _ in range(4):  # HELLO, MEMBERS, STATE broadcast, LOG "Ada joined"
            ws.receive_json()
        target = {"sources": ["gone"], "target": "missing"}
        ws.send_json({"type": "TARGET", "room": room_id, "target": target})
        error = ws.receive_json()
        assert (error["type"], error["message"]) == ("ERROR", "Invalid target")


def test_message_flood_is_throttled(client):
    # The token bucket holds WS_MSG_BURST messages; a faster-than-refill flood drains it and closes.
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            for _ in range(WS_MSG_BURST + 5):
                ws.send_json({"type": "PING", "room": room_id})
                ws.receive_json()
        assert exc.value.code == 1008


def test_cross_origin_handshake_rejected(client):
    room_id = _make_room(client)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/{room_id}", headers={"origin": "https://evil.example"}):
            pass
    assert exc.value.code == 4403


class _OriginWS:
    def __init__(self, **headers):
        self.headers = headers


def test_origin_allowed_accepts_configured_origin(monkeypatch):
    monkeypatch.setattr(ws_module, "ALLOWED_WS_ORIGINS", frozenset({"https://play.example"}))
    assert _origin_allowed(_OriginWS(origin="https://play.example", host="play.example")) is True


def test_origin_allowed_rejects_unlisted_origin(monkeypatch):
    monkeypatch.setattr(ws_module, "ALLOWED_WS_ORIGINS", frozenset({"https://play.example"}))
    assert _origin_allowed(_OriginWS(origin="https://evil.example", host="play.example")) is False


def test_origin_allowed_permits_same_origin(monkeypatch):
    # The page that opened the socket is served by this app, so its Origin matches the Host even
    # when it isn't on the explicit allowlist.
    monkeypatch.setattr(ws_module, "ALLOWED_WS_ORIGINS", frozenset())
    assert _origin_allowed(_OriginWS(origin="https://play.example", host="play.example")) is True


def test_origin_allowed_permits_missing_origin():
    # Native (non-browser) clients send no Origin header.
    assert _origin_allowed(_OriginWS(host="play.example")) is True


def test_a_joiner_with_no_seat_and_no_observer_place_is_closed(client, monkeypatch):
    monkeypatch.setattr(ws_module, "MAX_OBSERVERS", 0)
    room_id = _make_room(client)  # max_players=2
    with (
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as ada,
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Kenji")) as kenji,
    ):
        ada.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        ada.receive_json()  # HELLO
        ada.receive_json()  # STATE
        kenji.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Kenji"}})
        kenji.receive_json()  # HELLO
        kenji.receive_json()  # STATE
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(f"/ws/{room_id}", headers=as_user("Shiro")):
                pass
        assert exc.value.code == ws_module.ROOM_FULL


def test_oversized_frame_closes_the_connection(client):
    room_id = _make_room(client)
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        ws.send_text("x" * (MAX_WS_MESSAGE_SIZE + 1))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1009


async def _revoked(websocket):
    return None


async def _accounts_database_down(websocket):
    raise psycopg.OperationalError("connection refused")


@pytest.mark.parametrize("recheck", [_revoked, _accounts_database_down])
def test_a_connection_whose_session_lapses_is_dropped_and_closed(client, monkeypatch, recheck):
    monkeypatch.setattr(ws_module, "SESSION_RECHECK_S", 0.01)
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    with client, client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as ada:
        ada.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        ada.receive_json()  # HELLO

        monkeypatch.setattr(ws_module, "_authenticate", recheck)
        deadline = time.monotonic() + 2
        while active_game_rooms[room_id].connections and time.monotonic() < deadline:
            time.sleep(0.01)
        assert active_game_rooms[room_id].connections == {}
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ada.receive_json()
        assert exc.value.code == ws_module.AUTH_REQUIRED


@pytest.fixture
def old_room():
    rooms["old"] = new_room(room_id="old", name="Old", max_players=2, host_user_id=1)
    rooms["old"]["created_at"] = (datetime.now(timezone.utc) - 2 * ROOM_TTL).isoformat()
    active_game_rooms["old"] = GameRoom("old")
    try:
        yield active_game_rooms["old"]
    finally:
        rooms.pop("old", None)
        active_game_rooms.pop("old", None)


def test_a_lobby_room_no_one_opened_is_evicted_once_older_than_its_ttl(old_room):
    rooms["fresh"] = new_room(room_id="fresh", name="Fresh", max_players=2, host_user_id=1)
    del active_game_rooms["old"]
    try:
        evict_stale_rooms_now()
        assert "old" not in rooms
        assert "fresh" in rooms
    finally:
        rooms.pop("fresh", None)


def test_an_old_room_with_only_an_observer_is_not_evicted(old_room):
    attach(old_room, FakeWS(), "Mallory")
    old_room.vacated_at -= 2 * ROOM_TTL.total_seconds()

    evict_stale_rooms_now()
    assert "old" in rooms


def test_a_dealt_room_both_players_left_is_kept_until_it_stands_empty_for_its_ttl(old_room):
    old_room.setup_done = True
    old_room.held_seats = {account("Ada")["id"]: PlayerId.P1, account("Kenji")["id"]: PlayerId.P2}
    evict_stale_rooms_now()
    assert "old" in rooms

    old_room.vacated_at -= 2 * ROOM_TTL.total_seconds()
    evict_stale_rooms_now()
    assert "old" not in rooms
    assert "old" not in active_game_rooms
