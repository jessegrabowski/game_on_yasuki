import asyncio

import pytest
from pydantic import ValidationError

from yasuki_web.websocket import GameRoom, PendingDeck, _entry_names, _with_bamboo_harvesters
from yasuki_web.schemas import ClientMessage, LoadDeckRequest
from yasuki_web.rooms import new_room, rooms
from yasuki_core.decklist import parse_deck_yaml
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.setup import BAMBOO_HARVESTERS_ID

from tests.yasuki_web._support import FakeWS, account

DECK_YAML = """\
name: Crab Beats

Pre-Game:
  - Kyuden Hida [Imperial Edition]

Dynasty:
  - 2x Kuni Yori [Pearl Edition]

Fate:
  - 2x Ambush [Lotus Edition]
"""


@pytest.fixture
def room():
    rooms["r1"] = new_room(
        room_id="r1", name="Table", max_players=2, host_user_id=account("Ada")["id"]
    )
    try:
        yield GameRoom("r1")
    finally:
        rooms.pop("r1", None)


def _seat(room, name="Ada"):
    ws = FakeWS()
    asyncio.run(room.add_player(ws, account(name)))
    return ws


def test_load_deck_is_accepted_as_a_client_message_type():
    msg = ClientMessage(type="LOAD_DECK", room="r1", load_deck=LoadDeckRequest(yaml=DECK_YAML))
    assert msg.load_deck.yaml == DECK_YAML


def test_empty_deck_yaml_is_rejected_by_the_schema():
    with pytest.raises(ValidationError):
        LoadDeckRequest(yaml="")


def test_loading_a_deck_stashes_parsed_lists_for_the_player(room):
    ws = _seat(room)
    asyncio.run(room.handle_load_deck(ws, DECK_YAML))

    stashed = room.pending_decks[account("Ada")["id"]].parsed
    assert [e["name"] for e in stashed["pre_game"]] == ["Kyuden Hida"]
    assert stashed["dynasty"][0] == {
        "name": "Kuni Yori",
        "count": 2,
        "set_name": "Pearl Edition",
        "art": None,
    }
    assert [e["name"] for e in stashed["fate"]] == ["Ambush"]


def test_a_deck_with_no_recognizable_cards_is_rejected_and_not_stashed(room):
    ws = _seat(room)
    asyncio.run(room.handle_load_deck(ws, "not a decklist at all"))

    assert room.pending_decks == {}
    assert ws.sent[-1]["type"] == "ERROR"


def test_load_deck_from_an_unseated_socket_is_a_noop(room):
    ws = FakeWS()  # never joined, so it holds no seat
    asyncio.run(room.handle_load_deck(ws, DECK_YAML))
    assert room.pending_decks == {}


def test_loading_a_deck_announces_it_with_its_name(room):
    ws = _seat(room)
    asyncio.run(room.handle_load_deck(ws, DECK_YAML))

    log = ws.sent[-1]
    assert log["type"] == "LOG"
    assert log["parts"] == [{"text": "Ada loaded "}, {"text": "Crab Beats"}]


def test_a_nameless_deck_announces_the_client_filename(room):
    ws = _seat(room)
    asyncio.run(room.handle_load_deck(ws, "Fate:\n  - Ambush\n", filename="crab-beats.yaml"))

    assert ws.sent[-1]["parts"] == [{"text": "Ada loaded "}, {"text": "crab-beats.yaml"}]


def test_a_nameless_deck_with_no_filename_falls_back_to_a_generic_label(room):
    ws = _seat(room)
    asyncio.run(room.handle_load_deck(ws, "Fate:\n  - Ambush\n"))

    assert ws.sent[-1]["parts"] == [{"text": "Ada loaded "}, {"text": "a deck"}]


def test_a_rejected_deck_is_not_announced(room):
    ws = _seat(room)
    asyncio.run(room.handle_load_deck(ws, "not a decklist at all"))

    assert all(m["type"] != "LOG" or "loaded" not in m["parts"][0].get("text", "") for m in ws.sent)


def test_each_player_stashes_their_own_deck(room):
    ada = _seat(room, "Ada")
    kenji = _seat(room, "Kenji")
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    asyncio.run(room.handle_load_deck(kenji, "name: Crane\nDynasty:\n  - Doji Hoturi"))

    assert room.pending_decks[account("Ada")["id"]].parsed["name"] == "Crab Beats"
    assert room.pending_decks[account("Kenji")["id"]].parsed["name"] == "Crane"


def test_a_player_taking_a_vacated_seat_inherits_neither_deck_nor_ready(room):
    ada = _seat(room, "Ada")
    _seat(room, "Mei")  # an unready opponent, so Ada's ready does not deal
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    asyncio.run(room.handle_ready(ada, True, seq=room.state.seq))
    asyncio.run(room.remove_player(ada))

    kenji = _seat(room, "Kenji")
    assert room.seat_of(kenji) is PlayerId.P1
    assert not room.state.seats[PlayerId.P1].ready
    asyncio.run(room.handle_ready(kenji, True, seq=room.state.seq))
    assert kenji.sent[-1]["message"] == "Load a deck before readying"


def test_a_deck_survives_its_player_reconnecting_before_the_deal(room):
    ada = _seat(room, "Ada")
    _seat(room, "Mei")  # an unready opponent, so Ada's ready does not deal
    asyncio.run(room.handle_load_deck(ada, DECK_YAML))
    asyncio.run(room.remove_player(ada))

    returning = _seat(room, "Ada")
    asyncio.run(room.handle_ready(returning, True, seq=room.state.seq))
    assert room.state.seats[room.seat_of(returning)].ready


def test_entry_names_includes_the_art_swap_donor():
    # The donor's card must be fetched alongside the recipient, or its borrowed art can't resolve.
    assert list(_entry_names({"name": "Ambush", "art": {"name": "Doji Hoturi"}})) == [
        "Ambush",
        "Doji Hoturi",
    ]


def test_entry_names_is_just_the_card_without_an_art_swap():
    assert list(_entry_names({"name": "Ambush"})) == ["Ambush"]
    assert list(_entry_names({"name": "Ambush", "art": None})) == ["Ambush"]


def test_a_deck_without_bamboo_harvesters_is_dealt_one_before_the_game():
    parsed = parse_deck_yaml(DECK_YAML)

    dealt = _with_bamboo_harvesters(parsed)

    assert [entry["name"] for entry in dealt["pre_game"]] == ["Kyuden Hida", "Bamboo Harvesters"]
    assert [entry["name"] for entry in parsed["pre_game"]] == ["Kyuden Hida"]


@pytest.mark.parametrize("listed", ["Bamboo Harvesters", "bamboo harvesters"])
def test_a_bamboo_harvesters_filed_under_dynasty_is_dealt_from_pre_game(listed):
    parsed = parse_deck_yaml(DECK_YAML.replace("Fate:", f"  - {listed} [Emperor Edition]\n\nFate:"))

    dealt = _with_bamboo_harvesters(parsed)

    assert [entry["name"] for entry in dealt["dynasty"]] == ["Kuni Yori"]
    assert dealt["pre_game"][-1] == {
        "name": listed,
        "count": 1,
        "set_name": "Emperor Edition",
        "art": None,
    }


@pytest.mark.db
def test_the_deal_leaves_a_bowed_harvesters_only_with_the_player_going_second(room):
    for name, stronghold in (("Ada", "Kyuden Hida"), ("Kenji", "Shiro Mirumoto")):
        _seat(room, name)
        room.pending_decks[account(name)["id"]] = PendingDeck(
            parsed=parse_deck_yaml(DECK_YAML.replace("Kyuden Hida", stronghold)), name="D"
        )

    asyncio.run(room._run_setup())

    harvesters = [
        card for card in room.state.battlefield.cards if card.printed_id == BAMBOO_HARVESTERS_ID
    ]
    assert room.state.seats[PlayerId.P1].honor < room.state.seats[PlayerId.P2].honor
    assert [(card.owner, card.bowed) for card in harvesters] == [(PlayerId.P1, True)]


@pytest.mark.db
def test_setup_leaves_rulebook_proxies_on_the_table(room):
    """The per-deck token pull assigns ``creatable_tokens`` wholesale, so the rulebook proxies are
    merged after it. Swapping the two would drop the Favor from every room.
    """
    for name in ("Ada", "Kenji"):
        _seat(room, name)
        room.pending_decks[account(name)["id"]] = PendingDeck(
            parsed=parse_deck_yaml(DECK_YAML), name="D"
        )

    asyncio.run(room._run_setup())

    assert "imperial_favor" in room.state.creatable_tokens
