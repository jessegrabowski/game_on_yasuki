import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from yasuki_web.main import app
from yasuki_web.rooms import rooms
from yasuki_web.websocket import ROOM_CLOSED

from tests.yasuki_web._support import account, as_user


def test_rooms_api_requires_login():
    # A bare client (no current_user override) hits the real login gate; play is login-required, so
    # an anonymous request to the rooms API is refused rather than allowed to create or list games.
    anon = TestClient(app)
    assert anon.post("/api/rooms", json={"max_players": 2}).status_code == 401
    assert anon.get("/api/rooms").status_code == 401


def test_the_host_deletes_the_room(client):
    rid = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    assert client.delete(f"/api/rooms/{rid}").status_code == 200
    assert client.get(f"/api/rooms/{rid}").status_code == 404


def test_only_the_current_host_may_delete_the_room(client):
    rid = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    rooms[rid]["host_user_id"] = account("Kenji")["id"]
    assert client.delete(f"/api/rooms/{rid}").status_code == 403
    assert rid in rooms


def test_deleting_a_room_closes_its_connections(client):
    rid = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    with client, client.websocket_connect(f"/ws/{rid}", headers=as_user("Kenji")) as kenji:
        kenji.send_json({"type": "JOIN", "room": rid, "join": {"name": "Kenji"}})
        kenji.receive_json()  # HELLO
        assert client.delete(f"/api/rooms/{rid}").status_code == 200
        # A socket left open answers the PING, which ends the loop without the close it expects.
        kenji.send_json({"type": "PING", "room": rid})
        with pytest.raises(WebSocketDisconnect) as exc:
            while kenji.receive_json()["type"] != "PONG":
                pass
    assert exc.value.code == ROOM_CLOSED


def test_the_lobby_marks_the_rooms_you_host(client):
    mine = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    theirs = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    rooms[theirs]["host_user_id"] = account("Kenji")["id"]

    listed = {room["id"]: room["you_host"] for room in client.get("/api/rooms").json()["rooms"]}
    assert (listed[mine], listed[theirs]) == (True, False)


def test_room_name_length_is_bounded(client):
    assert client.post("/api/rooms", json={"room_name": "N" * 100}).status_code == 422
    assert client.post("/api/rooms", json={"room_name": "N" * 60}).status_code == 201


def test_room_payload_exposes_expected_keys(client):
    # The lobby JS (and its fixtures.js) consume these exact keys; pin the shape here so a
    # regression fails a test instead of only surfacing in the browser after a deploy.
    created = client.post("/api/rooms", json={"room_name": "Table", "max_players": 2}).json()
    assert created.keys() >= {"room_id", "room", "websocket_url"}
    room = created["room"]
    assert room.keys() >= {
        "id",
        "name",
        "max_players",
        "players",
        "open_seats",
        "state",
        "created_at",
    }
    assert client.get("/api/rooms").json().keys() >= {"rooms", "count", "total_rooms"}


def test_unknown_deck_returns_422(client):
    # Rejected by the enum allowlist before any DB query, so this runs without a database.
    assert client.get("/api/card-types-by-deck?deck=bogus").status_code == 422


def test_the_creator_hosts_the_room_and_the_host_stays_private(client):
    created = client.post("/api/rooms", json={"max_players": 2}).json()
    assert rooms[created["room_id"]]["host_user_id"] == account("Ada")["id"]
    assert "host_user_id" not in created["room"]
