import asyncio

import psycopg
import pytest
from starlette.websockets import WebSocketDisconnect

from yasuki_web import websocket as ws_module
from yasuki_web.websocket import GameRoom
from yasuki_core.engine.players import PlayerId

from yasuki_web.judge import FAILED_REPLY, JudgeAllowance
from tests.yasuki_web._support import FakeWS, as_user, attach
from tests.yasuki_web.test_judge import CONTEXT, FakeAnthropic, ruling


def _join(ws, room_id, name):
    ws.send_json({"type": "JOIN", "room": room_id, "join": {"name": name}})
    ws.receive_json()  # HELLO
    ws.receive_json()  # MEMBERS
    ws.receive_json()  # SNAPSHOT
    ws.receive_json()  # LOG "<name> joined"


def test_handle_chat_broadcasts_to_every_joined_player():
    async def scenario():
        room = GameRoom("r1")
        ada, kenji = FakeWS(), FakeWS()
        attach(room, ada, "Ada")
        attach(room, kenji, "Kenji")
        await room.handle_chat(ada, "hello")
        return ada.sent, kenji.sent

    ada_sent, kenji_sent = asyncio.run(scenario())
    expected = {"type": "CHAT", "room": "r1", "from": "Ada", "member": "m1", "text": "hello"}
    assert ada_sent == [expected]
    assert kenji_sent == [expected]


@pytest.fixture
def judge_settings(monkeypatch):
    ws_module.judge_model.cache_clear()
    ws_module.judge_effort.cache_clear()
    monkeypatch.setenv("YASUKI_JUDGE_MODEL", "haiku")
    monkeypatch.setenv("YASUKI_JUDGE_THINKING", "high")
    yield monkeypatch
    ws_module.judge_model.cache_clear()
    ws_module.judge_effort.cache_clear()


@pytest.fixture
def judge_records(judge_settings):
    client = FakeAnthropic(ruling(answer="Yes, [Bansho](bansho) can."))
    recorded = []
    judge_settings.setattr(ws_module, "judge_client", lambda: client)
    judge_settings.setattr(ws_module, "judge_context", lambda: CONTEXT)
    judge_settings.setattr(
        ws_module,
        "judge_allowance",
        JudgeAllowance(cooldown_seconds=30, hourly_limit=20, server_hourly_limit=100),
    )
    judge_settings.setattr(ws_module, "_record_judge_question", lambda **row: recorded.append(row))
    return recorded


def test_the_judge_shows_it_is_working_then_posts_its_ruling_and_records_both(judge_records):
    async def scenario():
        room = GameRoom("r1")
        ada, kenji = FakeWS(), FakeWS()
        attach(room, ada, "Ada")
        attach(room, kenji, "Kenji")
        await room.handle_chat(ada, "@judge can bansho bow?")
        await asyncio.gather(*room._judging)
        return kenji.sent, room.chat_history

    kenji_sent, history = asyncio.run(scenario())
    question, working, answer, done = kenji_sent
    assert question["text"] == "@judge can bansho bow?"
    assert working == {
        "type": "JUDGING",
        "room": "r1",
        "working": True,
        "model": "Claude Haiku 5.5",
    }
    assert done == {"type": "JUDGING", "room": "r1", "working": False}
    assert answer == {
        "type": "CHAT",
        "room": "r1",
        "from": "Judge",
        "member": "judge",
        "text": "Yes, Bansho can.",
        "parts": [
            {"text": "Yes, "},
            {"text": "Bansho", "url": "/card/bansho/three_dynasties"},
            {"text": " can."},
        ],
    }
    assert history == [question, answer]
    [row] = judge_records
    assert (row["room_id"], row["reply"].question) == ("r1", "can bansho bow?")


def test_a_second_question_inside_the_cooldown_is_refused_to_the_asker_alone(judge_records):
    async def scenario():
        room = GameRoom("r1")
        ada, kenji = FakeWS(), FakeWS()
        attach(room, ada, "Ada")
        attach(room, kenji, "Kenji")
        await room.handle_chat(ada, "@judge can bansho bow?")
        await asyncio.gather(*room._judging)
        await room.handle_chat(ada, "@judge and again?")
        return ada.sent, kenji.sent, room._judging

    ada_sent, kenji_sent, judging = asyncio.run(scenario())
    assert ada_sent[-1]["parts"] == [{"text": "You can ask the judge again in 30 seconds."}]
    assert [line["text"] for line in kenji_sent if line["type"] == "CHAT"] == [
        "@judge can bansho bow?",
        "Yes, Bansho can.",
        "@judge and again?",
    ]
    assert not judging and len(judge_records) == 1


def test_the_judge_stays_working_until_the_last_of_two_overlapping_questions_is_answered(
    judge_records,
):
    async def scenario():
        room = GameRoom("r1")
        ada, kenji = FakeWS(), FakeWS()
        attach(room, ada, "Ada")
        attach(room, kenji, "Kenji")
        await room.handle_chat(ada, "@judge can bansho bow?")
        await room.handle_chat(kenji, "@judge can bansho attack?")
        await asyncio.gather(*room._judging)
        return kenji.sent

    statuses = [line for line in asyncio.run(scenario()) if line["type"] == "JUDGING"]
    assert [status["working"] for status in statuses] == [True, True, True, False]
    assert statuses[2]["model"] == "Claude Haiku 5.5"
    assert len(judge_records) == 2


@pytest.mark.parametrize(
    "failure",
    [
        psycopg.OperationalError("card database unreachable"),
        LookupError("No card is legal in Three Dynasties: reseed the card database"),
    ],
    ids=["unreachable", "unseeded"],
)
def test_a_judge_that_cannot_read_the_card_pool_posts_the_failure_line_and_stops_working(
    judge_settings, judge_records, failure
):
    def unreachable():
        raise failure

    judge_settings.setattr(ws_module, "judge_context", unreachable)

    async def scenario():
        room = GameRoom("r1")
        ada = FakeWS()
        attach(room, ada, "Ada")
        await room.handle_chat(ada, "@judge can bansho bow?")
        await asyncio.gather(*room._judging)
        return ada.sent

    *_, failure, done = asyncio.run(scenario())
    assert failure["text"] == FAILED_REPLY
    assert done == {"type": "JUDGING", "room": "r1", "working": False}
    assert judge_records == []


def test_a_disabled_judge_answers_the_room_with_a_link_to_the_rules(judge_settings):
    judge_settings.setenv("YASUKI_JUDGE_MODEL", "disabled")
    judge_settings.setattr(ws_module, "judge_client", lambda: FakeAnthropic(None))

    async def scenario():
        room = GameRoom("r1")
        ada, kenji = FakeWS(), FakeWS()
        attach(room, ada, "Ada")
        attach(room, kenji, "Kenji")
        await room.handle_chat(ada, "@judge can bansho bow?")
        return kenji.sent, room._judging

    kenji_sent, judging = asyncio.run(scenario())
    assert kenji_sent[-1]["text"] == "Judge model is disabled, you can check the rules here."
    assert kenji_sent[-1]["parts"][1] == {
        "text": "here",
        "url": "/rules/three_dynasties",
    }
    assert not judging


@pytest.mark.parametrize(
    "client, variable, value",
    [
        (None, "YASUKI_JUDGE_MODEL", ""),
        (FakeAnthropic(None), "YASUKI_JUDGE_MODEL", "gpt"),
        (FakeAnthropic(None), "YASUKI_JUDGE_THINKING", "extreme"),
    ],
    ids=["no key", "invalid model", "invalid effort"],
)
def test_a_judge_without_a_key_or_with_an_invalid_setting_tells_the_asker_it_is_unavailable(
    judge_settings, client, variable, value
):
    judge_settings.setenv(variable, value)
    judge_settings.setattr(ws_module, "judge_client", lambda: client)

    async def scenario():
        room = GameRoom("r1")
        ada = FakeWS()
        attach(room, ada, "Ada")
        await room.handle_chat(ada, "@judge can bansho bow?")
        return ada.sent

    assert asyncio.run(scenario())[-1]["parts"] == [
        {"text": "The judge is not available on this server."}
    ]


def test_handle_chat_ignores_a_socket_that_never_joined():
    async def scenario():
        room = GameRoom("r1")
        joined = FakeWS()
        attach(room, joined, "Ada")
        await room.handle_chat(FakeWS(), "spam")
        return joined.sent

    assert asyncio.run(scenario()) == []


def test_broadcast_evicts_a_socket_that_fails_to_send():
    class _FailingWS:
        async def send_json(self, payload):
            raise RuntimeError("send failed")

    async def scenario():
        room = GameRoom("r1")
        good, bad = FakeWS(), _FailingWS()
        attach(room, good, "Good")
        attach(room, bad, "Bad")
        await room.handle_chat(good, "hi")
        return good.sent, bad in room.connections

    good_sent, bad_still_connected = asyncio.run(scenario())
    assert good_sent[0]["text"] == "hi"
    assert bad_still_connected is False


def test_a_socket_that_stops_reading_is_dropped_and_the_room_carries_on(monkeypatch):
    monkeypatch.setattr(ws_module, "SEND_TIMEOUT_S", 0.01)

    class _StalledWS(FakeWS):
        async def send_json(self, payload):
            await asyncio.Event().wait()

    async def scenario():
        room = GameRoom("r1")
        good, stalled = FakeWS(), _StalledWS()
        attach(room, good, "Good")
        attach(room, stalled, "Stalled")
        await room.handle_chat(good, "hi")
        await asyncio.sleep(0)  # the close runs in the background
        return good.sent, stalled, stalled in room.connections

    good_sent, stalled, stalled_still_connected = asyncio.run(scenario())
    assert good_sent[0]["text"] == "hi"
    assert stalled_still_connected is False
    assert stalled.closed_with == ws_module.SLOW_CONSUMER


def test_chat_round_trips_over_the_socket(client):
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        _join(ws, room_id, "Ada")
        ws.send_json({"type": "CHAT", "room": room_id, "chat": {"text": "hi all"}})
        assert ws.receive_json() == {
            "type": "CHAT",
            "room": room_id,
            "from": "Ada",
            "member": "m1",
            "text": "hi all",
        }


def test_oversize_chat_closes_the_connection(client):
    room_id = client.post("/api/rooms", json={"max_players": 2}).json()["room_id"]
    with client.websocket_connect(f"/ws/{room_id}") as ws:
        _join(ws, room_id, "Ada")
        ws.send_json({"type": "CHAT", "room": room_id, "chat": {"text": "N" * 501}})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1003


def test_handle_chat_appends_to_history():
    async def scenario():
        room = GameRoom("r1")
        ws = FakeWS()
        attach(room, ws, "Ada")
        await room.handle_chat(ws, "hello")
        return room.chat_history

    assert asyncio.run(scenario()) == [
        {"type": "CHAT", "room": "r1", "from": "Ada", "member": "m1", "text": "hello"}
    ]


def test_log_stores_and_broadcasts():
    async def scenario():
        room = GameRoom("r1")
        ws = FakeWS()
        attach(room, ws, "Ada")
        await room.log([{"text": "the daimyo arrives"}])
        return room.log_history, ws.sent

    history, sent = asyncio.run(scenario())
    expected = {"type": "LOG", "room": "r1", "parts": [{"text": "the daimyo arrives"}]}
    assert history == [expected]
    assert sent == [expected]


def test_leaving_logs_to_the_remaining_players():
    async def scenario():
        room = GameRoom("r1")
        ada, kenji = FakeWS(), FakeWS()
        attach(room, ada, "Ada", PlayerId.P1)
        attach(room, kenji, "Kenji", PlayerId.P2)
        await room.remove_player(ada)
        return kenji.sent

    sent = asyncio.run(scenario())
    assert any(m.get("type") == "LOG" and m["parts"] == [{"text": "Ada left"}] for m in sent)


def test_chat_and_join_logs_replay_to_a_new_player(client):
    room_id = client.post("/api/rooms", json={"max_players": 4}).json()["room_id"]
    with client.websocket_connect(f"/ws/{room_id}", headers=as_user("Ada")) as ada:
        ada.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Ada"}})
        ada.receive_json()  # HELLO
        ada.receive_json()  # MEMBERS
        ada.receive_json()  # STATE
        ada.receive_json()  # LOG "Ada joined"
        ada.send_json({"type": "CHAT", "room": room_id, "chat": {"text": "hello"}})
        ada.receive_json()  # own CHAT echo

        with client.websocket_connect(f"/ws/{room_id}", headers=as_user("Kenji")) as kenji:
            kenji.send_json({"type": "JOIN", "room": room_id, "join": {"name": "Kenji"}})
            # HELLO, replayed LOG (Ada joined), replayed CHAT (hello), MEMBERS, STATE, LOG (Kenji
            # joined).
            received = [kenji.receive_json() for _ in range(6)]

    assert any(
        m["type"] == "CHAT" and m["from"] == "Ada" and m["text"] == "hello" for m in received
    )
    assert any(m["type"] == "LOG" and m["parts"] == [{"text": "Ada joined"}] for m in received)
    assert any(m["type"] == "LOG" and m["parts"] == [{"text": "Kenji joined"}] for m in received)
