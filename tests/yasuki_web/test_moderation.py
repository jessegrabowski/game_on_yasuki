import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from yasuki_web.websocket import REMOVED_BY_HOST, GameRoom, Member
from yasuki_web.rooms import new_room, rooms
from yasuki_web.schemas import IntentEnvelope
from yasuki_core.engine.intents import IntentOp
from yasuki_core.engine.players import PlayerId
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.prints import PersonalityPrint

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


def _join(room, name):
    ws = FakeWS()
    asyncio.run(room.add_player(ws, account(name)))
    return ws


def _member_id(room, name):
    return room.members[account(name)["id"]].id


def _moderate(room, ws, action, name):
    asyncio.run(room.handle_moderate(ws, action, _member_id(room, name)))


def _mark_dealt_with_a_card_in_play(room, ws):
    room.state.creatable_tokens["hida"] = PersonalityPrint(
        name="Hida", printed_id="hida", side=Side.DYNASTY
    )
    spawn = IntentEnvelope(op=IntentOp.SPAWN_CARD, token_id="hida", position=[0, 0])
    asyncio.run(room.handle_intent(ws, spawn))
    assert room.state.cards_by_id
    room.setup_done = True


@pytest.mark.parametrize("action", ["KICK", "UNSEAT"])
def test_only_the_host_may_act_on_another_member(room, action):
    _join(room, "Ada")
    kenji = _join(room, "Kenji")
    _moderate(room, kenji, action, "Ada")
    assert kenji.sent[-1]["message"] == "Only the host or an admin can moderate the room"
    assert room.seat_by_user[account("Ada")["id"]] is PlayerId.P1
    assert account("Ada")["id"] not in room.removed


def _join_as_admin(room, name):
    ws = FakeWS()
    asyncio.run(room.add_player(ws, {**account(name), "role": "admin"}))
    return ws


def test_an_admin_who_is_not_the_host_may_moderate(room):
    _join(room, "Ada")
    _join(room, "Kenji")
    shiro = _join_as_admin(room, "Shiro")
    _moderate(room, shiro, "KICK", "Kenji")
    assert account("Kenji")["id"] in room.removed


def test_no_one_may_kick_an_admin_and_the_roster_marks_them(room):
    ada = _join(room, "Ada")
    _join_as_admin(room, "Shiro")
    _moderate(room, ada, "KICK", "Shiro")
    assert ada.sent[-1]["message"] == "An admin cannot be removed from the room"
    assert account("Shiro")["id"] not in room.removed

    roster = next(m for m in reversed(ada.sent) if m["type"] == "MEMBERS")
    assert [(m["name"], m["admin"]) for m in roster["members"]] == [("Ada", False), ("Shiro", True)]


def test_only_an_admin_may_unseat_an_admin(room):
    ada = _join(room, "Ada")
    _join_as_admin(room, "Shiro")
    _moderate(room, ada, "UNSEAT", "Shiro")
    assert ada.sent[-1]["message"] == "Only an admin can unseat an admin"
    assert room.seat_by_user[account("Shiro")["id"]] is PlayerId.P2

    kuro = _join_as_admin(room, "Kuro")
    _moderate(room, kuro, "UNSEAT", "Shiro")
    assert account("Shiro")["id"] not in room.seat_by_user


def test_an_admin_who_kicks_the_host_becomes_the_host(room):
    _join(room, "Ada")
    shiro = _join_as_admin(room, "Shiro")
    _moderate(room, shiro, "KICK", "Ada")
    assert rooms["r1"]["host_user_id"] == account("Shiro")["id"]
    roster = next(m for m in reversed(shiro.sent) if m["type"] == "MEMBERS")
    assert roster["host"] == _member_id(room, "Shiro")


def test_an_admin_whose_role_is_revoked_loses_the_host_tools(room):
    _join(room, "Ada")
    _join(room, "Kenji")
    shiro = _join_as_admin(room, "Shiro")

    asyncio.run(room.refresh_role(account("Shiro")))
    _moderate(room, shiro, "KICK", "Kenji")
    assert shiro.sent[-1]["message"] == "Only the host or an admin can moderate the room"
    roster = next(m for m in reversed(shiro.sent) if m["type"] == "MEMBERS")
    assert [m["admin"] for m in roster["members"]] == [False, False, False]


def test_the_host_cannot_kick_themself(room):
    ada = _join(room, "Ada")
    _moderate(room, ada, "KICK", "Ada")
    assert ada.sent[-1]["message"] == "You cannot moderate yourself"
    assert account("Ada")["id"] not in room.removed


def test_any_member_may_leave_their_own_seat_and_observe(room):
    _join(room, "Ada")
    kenji = _join(room, "Kenji")
    _moderate(room, kenji, "UNSEAT", "Kenji")
    assert room.observes(kenji)
    assert room._free_seat() is PlayerId.P2
    assert kenji.sent[-1]["parts"] == [{"text": "Kenji left their seat"}]


def test_unseating_mid_game_clears_the_table_and_the_player_observes(room):
    ada = _join(room, "Ada")
    kenji = _join(room, "Kenji")
    _mark_dealt_with_a_card_in_play(room, kenji)
    room.state.seats[PlayerId.P1].ready = True

    _moderate(room, ada, "UNSEAT", "Kenji")
    assert not room.setup_done
    assert room.state.cards_by_id == {}
    assert not room.state.seats[PlayerId.P1].ready
    assert room.state.seats[PlayerId.P2].name == "P2"
    assert room.observes(kenji)
    assert room._free_seat() is PlayerId.P2
    last_snapshot = next(m for m in reversed(kenji.sent) if m["type"] == "SNAPSHOT")
    assert last_snapshot["snapshot"]["your_seat"] is None


def test_unseating_frees_a_seat_held_for_an_absent_player(room):
    ada = _join(room, "Ada")
    kenji = _join(room, "Kenji")
    room.setup_done = True
    asyncio.run(room.remove_player(kenji))

    _moderate(room, ada, "UNSEAT", "Kenji")
    assert room._free_seat() is PlayerId.P2
    assert not room.setup_done


def test_the_roster_marks_the_seat_of_a_player_who_left_mid_game_as_held(room):
    ada = _join(room, "Ada")
    kenji = _join(room, "Kenji")
    room.setup_done = True
    asyncio.run(room.remove_player(kenji))

    roster = next(m for m in reversed(ada.sent) if m["type"] == "MEMBERS")
    assert [(m["name"], m["seated"], m["held"]) for m in roster["members"]] == [
        ("Ada", True, False),
        ("Kenji", False, True),
    ]
    assert roster["open_seats"] == 0


def test_stepping_away_mid_game_holds_the_seat_and_keeps_the_table(room):
    _join(room, "Ada")
    kenji = _join(room, "Kenji")
    _mark_dealt_with_a_card_in_play(room, kenji)

    _moderate(room, kenji, "UNSEAT", "Kenji")
    assert room.setup_done and room.state.cards_by_id
    assert room.observes(kenji)
    assert room._free_seat() is None

    _moderate(room, kenji, "SEAT", "Kenji")
    assert room.seat_of(kenji) is PlayerId.P2
    assert room.setup_done and room.state.cards_by_id


def test_a_lone_player_starts_a_new_game_and_releases_a_seat_held_for_a_watcher(room):
    ada = _join(room, "Ada")
    kenji = _join(room, "Kenji")
    _mark_dealt_with_a_card_in_play(room, kenji)
    _moderate(room, kenji, "UNSEAT", "Kenji")

    asyncio.run(room.handle_reset(ada))
    assert not room.setup_done
    assert room._free_seat() is PlayerId.P2
    _moderate(room, kenji, "SEAT", "Kenji")
    assert kenji.sent[-1]["message"] == "No seat is held for you"


def test_moderating_a_member_who_has_left_is_refused(room):
    ada = _join(room, "Ada")
    mallory = _join(room, "Mallory")
    asyncio.run(room.remove_player(mallory))

    _moderate(room, ada, "KICK", "Mallory")
    assert ada.sent[-1]["message"] == "That member has left the room"
    assert account("Mallory")["id"] not in room.removed


def test_seating_an_observer_needs_a_free_seat(room):
    ada = _join(room, "Ada")
    _join(room, "Kenji")
    mallory = _join(room, "Mallory")

    _moderate(room, ada, "SEAT", "Mallory")
    assert ada.sent[-1]["message"] == "There is no seat for Mallory"

    _moderate(room, ada, "UNSEAT", "Kenji")
    _moderate(room, ada, "SEAT", "Mallory")
    assert room.seat_of(mallory) is PlayerId.P2
    assert room.state.seats[PlayerId.P2].name == "Mallory"
    assert rooms["r1"]["players"] == ["Ada", "Mallory"]


def test_a_kicked_member_is_disconnected_and_cannot_return(room):
    ada = _join(room, "Ada")
    kenji_tabs = [_join(room, "Kenji"), _join(room, "Kenji")]

    _moderate(room, ada, "KICK", "Kenji")
    assert [tab.closed_with for tab in kenji_tabs] == [REMOVED_BY_HOST, REMOVED_BY_HOST]
    assert room._free_seat() is PlayerId.P2
    assert set(room.connections) == {ada}

    returning = FakeWS()
    assert asyncio.run(room.add_player(returning, account("Kenji"))) is False
    assert returning.closed_with == REMOVED_BY_HOST
    assert returning not in room.connections


def test_kicking_a_member_away_from_their_held_seat_frees_it_and_bars_them(room):
    ada = _join(room, "Ada")
    kenji = _join(room, "Kenji")
    room.setup_done = True
    asyncio.run(room.remove_player(kenji))

    _moderate(room, ada, "KICK", "Kenji")
    assert room._free_seat() is PlayerId.P2
    assert account("Kenji")["id"] in room.removed


def test_a_kicked_socket_disconnecting_late_leaves_an_empty_rooms_clock_alone(room):
    ada, kenji = _join(room, "Ada"), _join(room, "Kenji")
    _moderate(room, ada, "KICK", "Kenji")
    asyncio.run(room.remove_player(ada))
    room.vacated_at -= 3600

    asyncio.run(room.remove_player(kenji))
    assert room.vacant_for() >= 3600


def test_the_roster_lists_seats_then_observers_with_the_host_and_open_seats(room):
    ada = _join(room, "Ada")
    _join(room, "Kenji")
    _join(room, "Mallory")

    roster = next(m for m in reversed(ada.sent) if m["type"] == "MEMBERS")
    assert roster["host"] == _member_id(room, "Ada")
    assert roster["open_seats"] == 0
    assert [(m["name"], m["seated"]) for m in roster["members"]] == [
        ("Ada", True),
        ("Kenji", True),
        ("Mallory", False),
    ]
    ids = [m["id"] for m in roster["members"]]
    account_ids = {str(account(name)["id"]) for name in ("Ada", "Kenji", "Mallory")}
    assert len(set(ids)) == 3 and account_ids.isdisjoint(ids)


def test_a_kick_closes_the_socket_with_its_own_code(client):
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    # Entering the client runs both sockets on one event loop, as the server does, so the close
    # Ada's handler sends reaches the loop Kenji's receive waits on.
    with (
        client,
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as ada,
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Kenji")) as kenji,
    ):
        ada.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        ada.receive_json()  # HELLO
        kenji.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Kenji"}})
        kenji_member = kenji.receive_json()["your_member"]

        moderate = {"action": "KICK", "member": kenji_member}
        ada.send_json({"type": "MODERATE", "room": room_id, "moderate": moderate})
        ada.send_json({"type": "PING", "room": room_id})
        while ada.receive_json()["type"] != "PONG":
            pass
        # A socket the kick left open answers the PING, which ends the loop without the close.
        kenji.send_json({"type": "PING", "room": room_id})
        with pytest.raises(WebSocketDisconnect) as exc:
            while kenji.receive_json()["type"] != "PONG":
                pass
        assert exc.value.code == REMOVED_BY_HOST


def test_a_kicked_member_reconnecting_is_closed_without_an_error_logged(client, caplog):
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    with (
        client,
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as ada,
        client.websocket_connect(f"/ws/{room_id}", headers=as_user("Kenji")) as kenji,
    ):
        ada.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        ada.receive_json()  # HELLO
        kenji.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Kenji"}})
        kenji_member = kenji.receive_json()["your_member"]
        moderate = {"action": "KICK", "member": kenji_member}
        ada.send_json({"type": "MODERATE", "room": room_id, "moderate": moderate})
        ada.send_json({"type": "PING", "room": room_id})
        while ada.receive_json()["type"] != "PONG":
            pass

        with client.websocket_connect(f"/ws/{room_id}", headers=as_user("Kenji")) as returning:
            returning.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Kenji"}})
            with pytest.raises(WebSocketDisconnect) as exc:
                while True:
                    returning.receive_json()
        assert exc.value.code == REMOVED_BY_HOST
    assert not [
        r for r in caplog.records if r.name == "yasuki_web.websocket" and r.levelname == "ERROR"
    ]


def test_a_moderation_clear_drops_a_vote_cast_in_the_cleared_game(room):
    ada = _join(room, "Ada")
    _join(room, "Kenji")
    mallory = _join(room, "Mallory")
    room.setup_done = True
    asyncio.run(room.handle_reset(ada))

    _moderate(room, ada, "UNSEAT", "Kenji")
    _moderate(room, ada, "SEAT", "Mallory")
    room.setup_done = True
    asyncio.run(room.handle_reset(mallory))
    assert room.setup_done


def test_a_returning_member_keeps_their_id_under_their_current_name(room):
    _join(room, "Ada")
    kenji = _join(room, "Kenji")
    member_id = _member_id(room, "Kenji")
    asyncio.run(room.remove_player(kenji))

    renamed = {**account("Kenji"), "display_name": "Kenji the Bold"}
    asyncio.run(room.add_player(FakeWS(), renamed))
    assert room.members[renamed["id"]] == Member(
        id=member_id, name="Kenji the Bold", avatar=None, admin=False
    )


def test_kicking_a_seated_player_mid_game_clears_the_table(room):
    ada = _join(room, "Ada")
    kenji = _join(room, "Kenji")
    _mark_dealt_with_a_card_in_play(room, kenji)

    _moderate(room, ada, "KICK", "Kenji")
    assert room.state.cards_by_id == {}
    assert not room.setup_done
    assert room._free_seat() is PlayerId.P2


def test_seating_an_observer_at_a_dealt_solo_table_clears_it(room):
    ada = _join(room, "Ada")
    _mark_dealt_with_a_card_in_play(room, ada)
    mallory = _join(room, "Mallory")
    assert room.observes(mallory)

    _moderate(room, ada, "SEAT", "Mallory")
    assert room.state.cards_by_id == {}
    assert not room.setup_done
    assert room.seat_of(mallory) is PlayerId.P2


def test_a_socket_that_never_joined_cannot_moderate_a_deleted_room(room):
    _join(room, "Ada")
    _join(room, "Kenji")
    del rooms["r1"]

    stranger = FakeWS()
    _moderate(room, stranger, "KICK", "Kenji")
    assert stranger.sent[-1]["message"] == "Only the host or an admin can moderate the room"
    assert account("Kenji")["id"] not in room.removed
