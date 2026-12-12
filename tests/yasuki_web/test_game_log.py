import pytest

from yasuki_core.engine.intent_handlers import apply_intent
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState, BoardPos, BATTLEFIELD, ZoneKey, ZoneRole, DeckKey
from yasuki_core.engine.intents import (
    Event,
    MoveCard,
    SetCardPos,
    Bow,
    Dishonor,
    SetForceCounter,
    ShowForceCounter,
    HideForceCounter,
    Flip,
    Show,
    Unshow,
    Peek,
    Rehonor,
    Unpeek,
    Draw,
    Shuffle,
    FlipCoin,
    RollDice,
    SetHonor,
    SpawnCard,
    RemoveCard,
    SearchDeck,
    MoveDeckTop,
    ReorderPile,
    SetNote,
    GiveControl,
    AdjustCounter,
)
from yasuki_core.engine.zones import ProvinceZone
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.counters import WEALTH
from yasuki_core.game_pieces.constants import Side
from yasuki_web.counting import Count, CountRow, Tally
from yasuki_web.game_log import describe_count, describe_intent, describe_target
from yasuki_web.schemas import CountedStat
from yasuki_core.game_pieces.prints import CardPrint

P1 = PlayerId.P1


def _board_card(table, card_id="c1", name="Hida Kisada", face_up=True):
    card = L5RCard.of(
        CardPrint,
        id=card_id,
        printed_id=card_id,
        name=name,
        side=Side.DYNASTY,
        owner=PlayerId.P1,
        face_up=face_up,
    )
    table.battlefield.add(card)
    table.cards_by_id[card_id] = card
    return card


def _describe(table, intent, cards=()):
    return describe_intent(table, "Ada", intent, Event(seq=1, seat=P1, intent=intent, cards=cards))


def test_set_card_pos_is_not_logged():
    assert _describe(TableState.empty_two_seat(), SetCardPos("c1", 1.0, 2.0), ("c1",)) == []


def test_setting_a_note_is_not_logged():
    # A note is a private annotation; surfacing it would leak the text and clutter the log.
    assert _describe(TableState.empty_two_seat(), SetNote("c1", "dead"), ("c1",)) == []


def test_bow_links_a_public_battlefield_card():
    table = TableState.empty_two_seat()
    _board_card(table)
    assert _describe(table, Bow(("c1",)), ("c1",)) == [
        {"text": "Ada "},
        {"text": "bowed "},
        {"card_id": "c1", "name": "Hida Kisada"},
    ]


@pytest.mark.parametrize(
    ("intent", "text"),
    [
        (SetForceCounter(P1, delta=3), "raised their Force counter to 10"),
        (SetForceCounter(P1, delta=-1), "lowered their Force counter to 6"),
        (SetForceCounter(P1, value=0), "set their Force counter to 0"),
        (SetForceCounter(PlayerId.P2, delta=2), "raised Kenji's Force counter to 2"),
    ],
)
def test_a_force_counter_change_logs_the_seats_new_count(intent, text):
    table = TableState.empty_two_seat("Ada", "Kenji")
    table.seats[P1].force_counter = 7

    [event] = apply_intent(table, P1, intent)

    assert describe_intent(table, "Ada", intent, event) == [{"text": "Ada "}, {"text": text}]


def test_showing_then_hiding_the_force_counters_logs_each():
    table = TableState.empty_two_seat()
    lines = []
    for intent in (ShowForceCounter(), HideForceCounter()):
        [event] = apply_intent(table, P1, intent)
        lines.append(describe_intent(table, "Ada", intent, event)[-1]["text"])

    assert lines == ["showed the Force counters", "hid the Force counters"]


def test_dishonor_and_rehonor_each_log_their_own_direction():
    table = TableState.empty_two_seat()
    _board_card(table)
    assert {"text": "dishonored "} in _describe(table, Dishonor(("c1",)), ("c1",))
    assert {"text": "rehonored "} in _describe(table, Rehonor(("c1",)), ("c1",))


def test_a_face_down_card_is_never_named():
    table = TableState.empty_two_seat()
    _board_card(table, face_up=False)
    parts = _describe(table, Bow(("c1",)), ("c1",))
    assert {"text": "a card"} in parts
    assert all("name" not in part for part in parts)


def test_showing_a_fate_card_in_hand_names_it():
    # A hand card the owner already reads, shown to the opponent, is public to all and so it is
    # named.
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint,
        id="f1",
        printed_id="f1",
        name="Secret",
        side=Side.FATE,
        owner=P1,
        face_up=True,
        shown=True,
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].cards.append(card)
    table.cards_by_id["f1"] = card

    assert _describe(table, Show("f1"), ("f1",)) == [
        {"text": "Ada "},
        {"text": "shows "},
        {"card_id": "f1", "name": "Secret"},
    ]


def test_showing_a_face_down_dynasty_card_stays_generic():
    # The owner still sees a back, so the card is not public to all; naming it would leak it.
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint,
        id="d1",
        printed_id="d1",
        name="Gold Mine",
        side=Side.DYNASTY,
        owner=P1,
        face_up=False,
        shown=True,
    )
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(owner=P1, cards=[card])
    table.cards_by_id["d1"] = card

    parts = _describe(table, Show("d1"), ("d1",))
    assert parts == [{"text": "Ada "}, {"text": "shows a dynasty card"}]
    assert all("name" not in part for part in parts)


def test_unshow_is_generic():
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint,
        id="d1",
        printed_id="d1",
        name="Gold Mine",
        side=Side.DYNASTY,
        owner=P1,
        face_up=False,
    )
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(owner=P1, cards=[card])
    table.cards_by_id["d1"] = card

    assert _describe(table, Unshow("d1"), ("d1",)) == [
        {"text": "Ada "},
        {"text": "stops showing a dynasty card"},
    ]


def test_peek_is_always_generic():
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint, id="f1", printed_id="f1", name="Secret", side=Side.FATE, owner=P1, face_up=False
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].cards.append(card)
    table.cards_by_id["f1"] = card

    parts = _describe(table, Peek("f1"), ("f1",))
    assert parts == [{"text": "Ada "}, {"text": "peeks at a fate card"}]
    assert all("name" not in part for part in parts)


def test_unpeek_is_generic():
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint,
        id="d1",
        printed_id="d1",
        name="Gold Mine",
        side=Side.DYNASTY,
        owner=P1,
        face_up=False,
    )
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(owner=P1, cards=[card])
    table.cards_by_id["d1"] = card

    assert _describe(table, Unpeek("d1"), ("d1",)) == [
        {"text": "Ada "},
        {"text": "stops peeking at a dynasty card"},
    ]


def test_a_face_up_card_off_the_battlefield_is_not_named():
    # Public by its face flag, but in a private/off-board zone and must still read as "a card".
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint, id="f1", printed_id="f1", name="Secret", side=Side.FATE, owner=P1, face_up=True
    )
    table.zones[ZoneKey(P1, ZoneRole.HAND)].cards.append(card)
    table.cards_by_id["f1"] = card

    parts = _describe(table, Bow(("f1",)), ("f1",))
    assert {"text": "a card"} in parts
    assert all("name" not in part for part in parts)


def test_a_face_up_card_in_a_province_is_named():
    # Flipping a province card face up makes its identity public, so the log names it.
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint,
        id="d1",
        printed_id="d1",
        name="Gold Mine",
        side=Side.DYNASTY,
        owner=P1,
        face_up=True,
    )
    table.zones[ZoneKey(P1, ZoneRole.PROVINCE, 0)] = ProvinceZone(owner=P1, cards=[card])
    table.cards_by_id["d1"] = card

    assert {"card_id": "d1", "name": "Gold Mine"} in _describe(table, Flip(("d1",)), ("d1",))


def test_move_to_a_public_discard_names_the_card():
    table = TableState.empty_two_seat()
    card = L5RCard.of(
        CardPrint,
        id="f1",
        printed_id="f1",
        name="Ancestral Armor",
        side=Side.FATE,
        owner=P1,
        face_up=True,
    )
    table.zones[ZoneKey(P1, ZoneRole.FATE_DISCARD)].cards.append(card)
    table.cards_by_id["f1"] = card

    intent = MoveCard("f1", ZoneKey(P1, ZoneRole.FATE_DISCARD))
    assert _describe(table, intent, ("f1",)) == [
        {"text": "Ada "},
        {"text": "moved "},
        {"card_id": "f1", "name": "Ancestral Armor"},
        {"text": " to the fate discard"},
    ]


def test_batch_flag_links_each_card():
    table = TableState.empty_two_seat()
    _board_card(table, "c1", "Kisada")
    _board_card(table, "c2", "Sun Tao")
    assert _describe(table, Bow(("c1", "c2")), ("c1", "c2")) == [
        {"text": "Ada "},
        {"text": "bowed "},
        {"card_id": "c1", "name": "Kisada"},
        {"text": ", "},
        {"card_id": "c2", "name": "Sun Tao"},
    ]


def test_give_control_names_the_battlefield_card():
    table = TableState.empty_two_seat()
    _board_card(table, "c1", "Hida Kisada")
    segments = _describe(table, GiveControl("c1"), ("c1",))
    assert segments[1] == {"text": "gave control of "}
    assert segments[-1] == {"card_id": "c1", "name": "Hida Kisada"}


def test_adjusting_a_counter_names_the_token_and_the_card():
    table = TableState.empty_two_seat()
    _board_card(table, "c1", "Hida Kisada")
    added = _describe(table, AdjustCounter("c1", WEALTH, 1), ("c1",))
    removed = _describe(table, AdjustCounter("c1", WEALTH, -1), ("c1",))
    assert added[1:] == [
        {"text": "put a Wealth token on "},
        {"card_id": "c1", "name": "Hida Kisada"},
    ]
    assert removed[1] == {"text": "took a Wealth token off "}


def test_spawn_links_the_new_card():
    table = TableState.empty_two_seat()
    _board_card(table, "tok1", "Token")
    intent = SpawnCard(
        card_id="tok1",
        printed=L5RCard.of(
            CardPrint,
            id="src",
            printed_id="src",
            name="Token",
            side=Side.DYNASTY,
            owner=PlayerId.P1,
        ),
        position=BoardPos(0.0, 0.0),
    )
    assert _describe(table, intent, ("tok1",))[-1] == {"card_id": "tok1", "name": "Token"}


def test_duplicate_links_the_new_card():
    table = TableState.empty_two_seat()
    _board_card(table, "tok1", "Hida Kisada")
    intent = SpawnCard(card_id="tok1", source_card_id="orig", position=BoardPos(0.0, 0.0))
    segments = _describe(table, intent, ("tok1",))
    assert {"text": "duplicated "} in segments
    assert segments[-1] == {"card_id": "tok1", "name": "Hida Kisada"}


def test_create_token_links_the_new_card():
    table = TableState.empty_two_seat()
    _board_card(table, "tok1", "Jackal Pack")
    intent = SpawnCard(card_id="tok1", token_id="jackal_pack", position=BoardPos(0.0, 0.0))
    segments = _describe(table, intent, ("tok1",))
    assert {"text": "created "} in segments
    assert segments[-1] == {"card_id": "tok1", "name": "Jackal Pack"}


def test_move_to_battlefield_links_card_and_names_destination():
    table = TableState.empty_two_seat()
    _board_card(table)
    intent = MoveCard("c1", BATTLEFIELD, BoardPos(1.0, 1.0))
    assert _describe(table, intent, ("c1",)) == [
        {"text": "Ada "},
        {"text": "moved "},
        {"card_id": "c1", "name": "Hida Kisada"},
        {"text": " to the battlefield"},
    ]


def test_move_to_a_deck_top_describes_the_destination():
    # A card moved onto a deck reads as "put ... on the top of their <side> deck"; off the
    # battlefield it is no longer nameable, so it reads as "a card".
    table = TableState.empty_two_seat()
    intent = MoveCard("f1", DeckKey(P1, Side.FATE))
    assert _describe(table, intent, ("f1",)) == [
        {"text": "Ada "},
        {"text": "put "},
        {"text": "a card"},
        {"text": " on the top of their fate deck"},
    ]


def test_move_to_a_deck_bottom_says_bottom():
    table = TableState.empty_two_seat()
    intent = MoveCard("f1", DeckKey(P1, Side.DYNASTY), to_bottom=True)
    assert _describe(table, intent, ("f1",))[-1] == {"text": " on the bottom of their dynasty deck"}


def test_draw_and_shuffle_phrasing():
    table = TableState.empty_two_seat()
    assert _describe(table, Draw(DeckKey(P1, Side.FATE))) == [
        {"text": "Ada "},
        {"text": "drew a card"},
    ]
    assert _describe(table, Shuffle(DeckKey(P1, Side.DYNASTY), seed=1)) == [
        {"text": "Ada "},
        {"text": "shuffled their dynasty deck"},
    ]


def test_set_honor_phrasing():
    table = TableState.empty_two_seat()
    assert _describe(table, SetHonor(value=20))[-1] == {"text": "set their honor to 20"}
    assert _describe(table, SetHonor(delta=3))[-1] == {"text": "gained 3 honor"}
    assert _describe(table, SetHonor(delta=-2))[-1] == {"text": "lost 2 honor"}


def test_remove_is_unlinked():
    table = TableState.empty_two_seat()
    assert _describe(table, RemoveCard("gone"), ("gone",)) == [
        {"text": "Ada "},
        {"text": "removed a card"},
    ]


def test_search_whole_deck_phrasing():
    table = TableState.empty_two_seat()
    assert _describe(table, SearchDeck(DeckKey(P1, Side.FATE))) == [
        {"text": "Ada "},
        {"text": "searched their fate deck"},
    ]


def test_search_top_n_phrasing():
    table = TableState.empty_two_seat()
    assert _describe(table, SearchDeck(DeckKey(P1, Side.DYNASTY), limit=3)) == [
        {"text": "Ada "},
        {"text": "searched the top 3 cards of their dynasty deck"},
    ]


def test_reorder_pile_is_logged_without_revealing_the_card_or_order():
    table = TableState.empty_two_seat()
    assert _describe(table, ReorderPile(DeckKey(P1, Side.FATE), "c1", 0)) == [
        {"text": "Ada "},
        {"text": "reordered their fate deck"},
    ]
    assert _describe(table, ReorderPile(ZoneKey(P1, ZoneRole.DYNASTY_DISCARD), "c1", 2)) == [
        {"text": "Ada "},
        {"text": "reordered their dynasty discard"},
    ]


def test_move_deck_top_to_battlefield_is_described_as_a_move():
    table = TableState.empty_two_seat()
    _board_card(table, "c1", "Token", face_up=True)
    intent = MoveDeckTop(DeckKey(P1, Side.DYNASTY), BATTLEFIELD, BoardPos(0.0, 0.0))
    assert _describe(table, intent, ("c1",)) == [
        {"text": "Ada "},
        {"text": "moved "},
        {"card_id": "c1", "name": "Token"},
        {"text": " to the battlefield"},
    ]


def test_flip_coin_announces_the_flipped_face():
    table = TableState.empty_two_seat()
    assert _describe(table, FlipCoin("Tails")) == [
        {"text": "Ada "},
        {"text": "flipped a coin: Tails"},
    ]


def test_roll_dice_announces_the_face_and_die_size():
    table = TableState.empty_two_seat()
    assert _describe(table, RollDice(13, sides=20)) == [
        {"text": "Ada "},
        {"text": "rolled a 13 on a d20"},
    ]


def test_target_links_the_target_and_each_source_but_never_names_a_face_down_card():
    table = TableState.empty_two_seat()
    _board_card(table, card_id="kisada", name="Hida Kisada")
    _board_card(table, card_id="sword", name="Sword")
    _board_card(table, card_id="hidden", face_up=False)

    assert describe_target(table, "Ada", ["sword", "hidden"], "kisada") == [
        {"text": "Ada targets "},
        {"card_id": "kisada", "name": "Hida Kisada"},
        {"text": " with "},
        {"card_id": "sword", "name": "Sword"},
        {"text": ", "},
        {"text": "a card"},
    ]


def test_count_draws_a_tree_of_seat_totals_units_and_their_cards():
    table = TableState.empty_two_seat("Ada", "Bo")
    kisada = _board_card(table, card_id="kisada", name="Hida Kisada")
    sword = _board_card(table, card_id="sword", name="Sword")
    toku = _board_card(table, card_id="toku", name="Toku")
    unit = CountRow(kisada, 5, True, (CountRow(kisada, 3, True), CountRow(sword, 2, True)))
    count = Count(
        CountedStat.FORCE,
        (Tally(P1, (unit,)), Tally(PlayerId.P2, (CountRow(toku, 2, False),))),
        face_down=2,
    )

    parts, rows = describe_count(table, "Ada", count)

    assert parts == [{"text": "Ada counts printed Force (2 face-down cards left out)"}]
    assert [(row["depth"], row["parts"], row["value"], row["counts"]) for row in rows] == [
        (0, [{"text": "Ada"}], 5, True),
        (1, [{"card_id": "kisada", "name": "Hida Kisada"}], 5, True),
        (2, [{"text": "Force"}], 3, True),
        (2, [{"card_id": "sword", "name": "Sword"}], 2, True),
        (0, [{"text": "Bo"}], 0, True),
        (1, [{"card_id": "toku", "name": "Toku"}], 2, False),
    ]


def test_count_over_nothing_says_so():
    count = Count(CountedStat.GOLD, (), face_down=0)

    assert describe_count(TableState.empty_two_seat(), "Ada", count) == (
        [{"text": "Ada counts printed Gold: nothing to count"}],
        [],
    )
